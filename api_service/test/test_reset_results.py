"""Tests for resetting generated suggestions and results without touching config."""

import logging
import sqlite3
import unittest
from unittest.mock import patch

import pytest
from flask import Flask, g

from api_service.auth.limiter import limiter
from api_service.blueprints.automation import routes as automation_routes
from api_service.db.components.reset_mixin import RESULT_TABLES, ResetMixin
from api_service.exceptions.database_exceptions import DatabaseError

GENERATED_TABLES_SCHEMA = """
    CREATE TABLE pending_requests (id INTEGER PRIMARY KEY, status TEXT);
    CREATE TABLE requests (tmdb_request_id TEXT PRIMARY KEY, media_type TEXT);
    CREATE TABLE job_execution_history (id INTEGER PRIMARY KEY, job_id INTEGER);
    CREATE TABLE unwatched_suggestion_cycles (job_id INTEGER, user_id TEXT, media_type TEXT);
    CREATE TABLE ai_search_seen (tmdb_id TEXT, media_type TEXT);
    CREATE TABLE ai_search_feedback (tmdb_id TEXT, media_type TEXT, feedback TEXT);
    CREATE TABLE submission_locks (tmdb_id TEXT, media_type TEXT);

    INSERT INTO pending_requests (status) VALUES ('awaiting_approval'), ('awaiting_approval'), ('queued');
    INSERT INTO requests (tmdb_request_id, media_type) VALUES ('10', 'movie'), ('20', 'tv');
    INSERT INTO job_execution_history (job_id) VALUES (1);
    INSERT INTO unwatched_suggestion_cycles (job_id, user_id, media_type) VALUES (1, 'u1', 'movie');
    INSERT INTO ai_search_seen (tmdb_id, media_type) VALUES ('10', 'movie');
    INSERT INTO ai_search_feedback (tmdb_id, media_type, feedback) VALUES ('10', 'movie', 'like');
    INSERT INTO submission_locks (tmdb_id, media_type) VALUES ('10', 'movie');
"""

CONFIG_SCHEMA = """
    CREATE TABLE discover_jobs (id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE suggestion_blacklist (tmdb_id TEXT, media_type TEXT);
    CREATE TABLE auth_users (id INTEGER PRIMARY KEY, username TEXT);
    CREATE TABLE api_keys (id INTEGER PRIMARY KEY, key_id TEXT);
    CREATE TABLE cleanup_settings (id INTEGER PRIMARY KEY, grace_days INTEGER);
    CREATE TABLE cleanup_log (id INTEGER PRIMARY KEY, action TEXT);
    CREATE TABLE integrations (id INTEGER PRIMARY KEY, service TEXT);

    INSERT INTO discover_jobs (id, name) VALUES (1, 'Daily recommendations');
    INSERT INTO suggestion_blacklist (tmdb_id, media_type) VALUES ('99', 'movie');
    INSERT INTO auth_users (id, username) VALUES (1, 'admin');
    INSERT INTO api_keys (id, key_id) VALUES (1, 'abc123');
    INSERT INTO cleanup_settings (id, grace_days) VALUES (1, 30);
    INSERT INTO cleanup_log (action) VALUES ('skipped');
    INSERT INTO integrations (id, service) VALUES (1, 'seer');
"""


class ResetStore(ResetMixin):
    """Minimal DatabaseManager stand-in wired to an in-memory SQLite connection."""

    db_type = "sqlite"

    def __init__(self, connection):
        self.connection = connection
        self.logger = logging.getLogger("test-reset")

    def get_connection(self):
        return self.connection


def _connection(schema: str) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.executescript(schema)
    return connection


def _count(connection: sqlite3.Connection, table: str) -> int:
    return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_reset_clears_generated_data_and_reports_counts():
    connection = _connection(GENERATED_TABLES_SCHEMA + CONFIG_SCHEMA)

    deleted = ResetStore(connection).reset_suggestions_and_results()

    assert deleted == {
        'suggestions': 3,
        'requests': 2,
        'job_runs': 1,
        'pause_cycles': 1,
        'ai_search_seen': 1,
        'ai_search_feedback': 1,
        'submission_locks': 1,
    }
    for table, _key in RESULT_TABLES:
        assert _count(connection, table) == 0


def test_reset_keeps_configuration_jobs_users_and_blacklist():
    connection = _connection(GENERATED_TABLES_SCHEMA + CONFIG_SCHEMA)

    ResetStore(connection).reset_suggestions_and_results()

    for table in ('discover_jobs', 'suggestion_blacklist', 'auth_users', 'api_keys',
                  'cleanup_settings', 'cleanup_log', 'integrations'):
        assert _count(connection, table) == 1, table


def test_reset_failure_raises_database_error_and_rolls_back():
    connection = _connection(GENERATED_TABLES_SCHEMA + CONFIG_SCHEMA)
    connection.execute("DROP TABLE job_execution_history")

    with pytest.raises(DatabaseError):
        ResetStore(connection).reset_suggestions_and_results()

    assert _count(connection, "pending_requests") == 3
    assert _count(connection, "requests") == 2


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
        deleted = {"suggestions": 3, "requests": 2}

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
