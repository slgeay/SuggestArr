"""Job attribution on requests: a request keeps the name of the job that produced it."""
from unittest.mock import patch

from api_service.db import database_manager as dm_mod
from api_service.db.database_manager import DatabaseManager
from api_service.db.job_repository import JobRepository
from api_service.services.request_sources import DISCOVER_SOURCE


def _fresh_db(tmp_path):
    db_file = str(tmp_path / "requests.db")
    patches = (
        patch.object(dm_mod, "DB_PATH", db_file),
        patch("api_service.db.database_manager.load_env_vars", return_value={"DB_TYPE": "sqlite"}),
    )
    for p in patches:
        p.start()
    DatabaseManager._instance = None
    return DatabaseManager(), patches


def _stop(patches):
    for p in patches:
        p.stop()
    DatabaseManager._instance = None


def _create_job(db, name):
    repository = JobRepository.__new__(JobRepository)
    repository.db = db
    repository.logger = db.logger
    return repository.create_job({
        'name': name,
        'job_type': 'discover',
        'media_type': 'movie',
        'schedule_type': 'preset',
        'schedule_value': 'weekly',
    })


def test_grouped_requests_expose_the_job_that_produced_them(tmp_path):
    db, patches = _fresh_db(tmp_path)
    try:
        job_id = _create_job(db, 'Weekly Discover')
        db.save_metadata({"id": "101", "title": "Job Request"}, "movie")
        db.save_metadata({"id": "102", "title": "Manual Request"}, "movie")
        db.save_request("movie", "101", DISCOVER_SOURCE, job_id=job_id)
        db.save_request("movie", "102", DISCOVER_SOURCE)

        result = db.get_all_requests_grouped_by_source(page=1, per_page=10)
    finally:
        _stop(patches)

    requests = {r["title"]: r for s in result["data"] for r in s["requests"]}
    assert requests["Job Request"]["job_name"] == 'Weekly Discover'
    assert requests["Manual Request"]["job_name"] is None


def test_list_suggestions_expose_the_job_name(tmp_path):
    db, patches = _fresh_db(tmp_path)
    try:
        job_id = _create_job(db, 'AI-powered')
        db.save_metadata({"id": "201", "title": "Pending Suggestion"}, "movie")
        db.enqueue_request("201", "movie", None, {}, status='awaiting_approval', job_id=job_id)

        items, total = db.list_suggestions(status='awaiting_approval')
    finally:
        _stop(patches)

    assert total == 1
    assert items[0]["job_name"] == 'AI-powered'
    assert items[0]["job_id"] == job_id


def test_deleting_the_job_keeps_the_request_history(tmp_path):
    """job_id carries no foreign key: removing a job must not erase past requests."""
    db, patches = _fresh_db(tmp_path)
    try:
        job_id = _create_job(db, 'Short-lived')
        db.save_metadata({"id": "301", "title": "Orphan Request"}, "movie")
        db.save_request("movie", "301", DISCOVER_SOURCE, job_id=job_id)
        with db.get_connection() as conn:
            conn.cursor().execute("DELETE FROM discover_jobs WHERE id = ?", (job_id,))
            conn.commit()

        result = db.get_all_requests_grouped_by_source(page=1, per_page=10)
    finally:
        _stop(patches)

    requests = [r for s in result["data"] for r in s["requests"]]
    assert len(requests) == 1
    assert requests[0]["job_name"] is None
