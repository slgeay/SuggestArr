"""Tests for resetting generated suggestions and results without touching config."""

import logging
import re
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest
from flask import Flask, g

from api_service.auth.limiter import limiter
from api_service.blueprints.automation import routes as automation_routes
from api_service.db.components.reset_mixin import KEEP_TABLES, RESET_TABLES, ResetMixin
from api_service.exceptions.database_exceptions import DatabaseError

# Minimal stand-ins for the reset tables, with the columns the reset relies on
# (submission_locks.locked_at) and realistic primary keys.
GENERATED_TABLES_SCHEMA = """
    CREATE TABLE request_replacements (delivery_id INTEGER PRIMARY KEY, remote_status INTEGER, status TEXT, reason TEXT);
    CREATE TABLE season_followups (server_key TEXT, tmdb_id INTEGER, season INTEGER, episode INTEGER, PRIMARY KEY (server_key, tmdb_id));
    CREATE TABLE season_followup_scans (server_key TEXT PRIMARY KEY, scanned_through TIMESTAMP);
    CREATE TABLE rating_prompts (id INTEGER PRIMARY KEY, user_id INTEGER, tmdb_id TEXT, media_type TEXT, status TEXT);
    CREATE TABLE suggestion_feedback (user_id INTEGER, media_user_id TEXT, tmdb_id TEXT, media_type TEXT, feedback TEXT);
    CREATE TABLE pending_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, tmdb_id TEXT, media_type TEXT, payload TEXT, status TEXT);
    CREATE TABLE job_execution_history (id INTEGER PRIMARY KEY, job_id INTEGER, status TEXT);
    CREATE TABLE unwatched_suggestion_cycles (job_id INTEGER, user_id TEXT, media_type TEXT);
    CREATE TABLE requests (tmdb_request_id TEXT, media_type TEXT, PRIMARY KEY (media_type, tmdb_request_id));
    CREATE TABLE ai_search_seen (tmdb_id TEXT, media_type TEXT, last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE ai_search_feedback (tmdb_id TEXT, media_type TEXT, feedback TEXT);
    CREATE TABLE submission_locks (tmdb_id TEXT, media_type TEXT, locked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (tmdb_id, media_type));

    INSERT INTO request_replacements (delivery_id, remote_status, status, reason) VALUES (1, 1, 'pending', 'gone'), (2, 0, 'done', 'ok');
    INSERT INTO season_followups (server_key, tmdb_id, season, episode) VALUES ('abc', 10, 1, 8);
    INSERT INTO season_followup_scans (server_key) VALUES ('abc');
    INSERT INTO rating_prompts (user_id, tmdb_id, media_type, status) VALUES (1, '10', 'movie', 'pending');
    INSERT INTO suggestion_feedback (user_id, media_user_id, tmdb_id, media_type, feedback) VALUES (1, 'u1', '10', 'movie', 'like');
    INSERT INTO pending_requests (tmdb_id, media_type, payload, status) VALUES ('10', 'movie', '{}', 'awaiting_approval'), ('20', 'tv', '{}', 'queued'), ('30', 'movie', '{}', 'queued');
    INSERT INTO job_execution_history (job_id, status) VALUES (1, 'success');
    INSERT INTO unwatched_suggestion_cycles (job_id, user_id, media_type) VALUES (1, 'u1', 'movie');
    INSERT INTO requests (tmdb_request_id, media_type) VALUES ('10', 'movie'), ('20', 'tv');
    INSERT INTO ai_search_seen (tmdb_id, media_type) VALUES ('10', 'movie');
    INSERT INTO ai_search_feedback (tmdb_id, media_type, feedback) VALUES ('10', 'movie', 'like');
    INSERT INTO submission_locks (tmdb_id, media_type, locked_at) VALUES ('10', 'movie', '2000-01-01 00:00:00'), ('20', 'tv', datetime('now'));
"""

# One fresh lock (in-flight submit) and one stale lock (crash leftover).
FRESH_LOCK = ('20', 'tv')
STALE_LOCK = ('10', 'movie')

EXPECTED_DELETED = {
    'request_replacements': 2,
    'season_followups': 1,
    'season_followup_scans': 1,
    'rating_prompts': 1,
    'suggestion_feedback': 1,
    'pending_requests': 3,
    'job_execution_history': 1,
    'unwatched_suggestion_cycles': 1,
    'requests': 2,
    'ai_search_seen': 1,
    'ai_search_feedback': 1,
    'submission_locks': 1,
}


class ResetStore(ResetMixin):
    """Minimal DatabaseManager stand-in wired to an in-memory SQLite connection."""

    db_type = "sqlite"

    def __init__(self, connection):
        self.connection = connection
        self.logger = logging.getLogger("test-reset")

    def get_connection(self):
        # sqlite3.Connection is itself a context manager (commit/rollback).
        return self.connection


def _connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.executescript(GENERATED_TABLES_SCHEMA)
    # Every kept table gets a marker row so the reset can be proven to spare it.
    for table in sorted(KEEP_TABLES):
        connection.execute(f"CREATE TABLE {table} (id INTEGER)")
        connection.execute(f"INSERT INTO {table} (id) VALUES (1)")
    connection.commit()
    return connection


def _count(connection: sqlite3.Connection, table: str) -> int:
    return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_reset_clears_generated_data_and_reports_counts():
    connection = _connection()

    deleted = ResetStore(connection).reset_suggestions_and_results()

    assert deleted == EXPECTED_DELETED
    for table in RESET_TABLES:
        if table == 'submission_locks':
            continue
        assert _count(connection, table) == 0, table


def test_reset_only_removes_stale_submission_locks():
    connection = _connection()

    ResetStore(connection).reset_suggestions_and_results()

    remaining = connection.execute("SELECT tmdb_id, media_type FROM submission_locks").fetchall()
    assert remaining == [FRESH_LOCK]


def test_reset_keeps_every_kept_table():
    connection = _connection()

    ResetStore(connection).reset_suggestions_and_results()

    for table in KEEP_TABLES:
        assert _count(connection, table) == 1, table


def test_reset_failure_raises_database_error_and_rolls_back():
    connection = _connection()
    # 'requests' is deleted mid-order: the earlier deletes must be rolled back.
    connection.execute("DROP TABLE requests")
    connection.commit()

    with pytest.raises(DatabaseError):
        ResetStore(connection).reset_suggestions_and_results()

    assert _count(connection, "request_replacements") == 2
    assert _count(connection, "pending_requests") == 3
    assert _count(connection, "job_execution_history") == 1


def _schema_tables() -> set:
    """Names of every table created by SchemaManager and the recap repository."""
    db_dir = Path(__file__).resolve().parent.parent / "db"
    sources = [
        db_dir / "components" / "schema_manager.py",
        db_dir / "recap_repository.py",
    ]
    names = set()
    for source in sources:
        names.update(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", source.read_text(encoding="utf-8")))
    return names


def test_every_schema_table_is_classified_reset_or_keep():
    """Guard: a schema change adding an unclassified table fails loudly."""
    schema_tables = _schema_tables()

    assert schema_tables, "no tables found: the guard must scan the real schema sources"
    assert not (set(RESET_TABLES) & KEEP_TABLES), "a table cannot be both reset and kept"
    assert set(RESET_TABLES) | KEEP_TABLES == schema_tables, (
        "unclassified tables: " + str(schema_tables - set(RESET_TABLES) - KEEP_TABLES)
        + "; stale classification: " + str((set(RESET_TABLES) | KEEP_TABLES) - schema_tables)
    )


class TestResetResultsRoute(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.config["RATELIMIT_ENABLED"] = False

        self._caller = {"id": "2", "username": "viewer", "role": "user"}

        @app.before_request
        def inject_caller():
            g.current_user = self._caller

        limiter.init_app(app)
        app.register_blueprint(automation_routes.automation_bp, url_prefix="/api/automation")
        self.client = app.test_client()

    def test_non_admin_cannot_reset_results(self):
        resp = self.client.post("/api/automation/results/reset")

        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.get_json(), {"error": "Insufficient permissions"})

    def test_admin_reset_results_returns_deleted_counts(self):
        self._caller = {"id": "1", "username": "admin", "role": "admin"}
        deleted = {"pending_requests": 3, "requests": 2}

        with patch.object(automation_routes, "DatabaseManager") as database_manager:
            database_manager.return_value.reset_suggestions_and_results.return_value = deleted
            resp = self.client.post("/api/automation/results/reset")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {"status": "success", "deleted": deleted})
        database_manager.return_value.reset_suggestions_and_results.assert_called_once_with()

    def test_admin_reset_results_reports_failure(self):
        self._caller = {"id": "1", "username": "admin", "role": "admin"}

        with patch.object(automation_routes, "DatabaseManager") as database_manager:
            database_manager.return_value.reset_suggestions_and_results.side_effect = DatabaseError("boom")
            resp = self.client.post("/api/automation/results/reset")

        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.get_json(), {"status": "error", "message": "An internal error occurred"})


if __name__ == "__main__":
    unittest.main()
