"""Queue routing per Seer target: right client, right expiry instance, outage isolation.

The worker tests reuse the mocking style of test_queue_outage.py: the database
is a MagicMock and the clients are fakes patching the module-level names, so
the primary construction stays the one existing tests patch.
"""
import asyncio
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import api_service.db.database_manager  # noqa: F401  registers the SQLite datetime adapter
from api_service.db.components.request_expiry_mixin import RequestExpiryMixin
from api_service.db.components.request_queue_mixin import RequestQueueMixin
from api_service.db.components.schema_manager import SchemaManager
from api_service.db.components.suggestion_feedback_mixin import SuggestionFeedbackMixin
from api_service.db.components.webhook_mixin import WebhookMixin
from api_service.exceptions.api_exceptions import BackendUnavailableError
from api_service.jobs import request_expiry
from api_service.jobs.queue_worker import _run_worker
from api_service.services.seer.seer_client import SeerClient

ENV = {
    'REQUEST_BACKEND': 'seer',
    'SEER_API_URL': 'http://primary:5055', 'SEER_TOKEN': 'primary-token',
    'SECONDARY_SEER_API_URL': 'http://secondary:5055', 'SECONDARY_SEER_TOKEN': 'secondary-token',
}
PRIMARY_ONLY_ENV = {key: value for key, value in ENV.items() if not key.startswith('SECONDARY_SEER')}


class Client:
    """A fake async client recording the payloads it was asked to submit."""

    def __init__(self, outcome=True):
        self.outcome = outcome
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def init(self):
        return None

    async def submit_queued_request(self, payload):
        self.calls.append(payload)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def row(row_id, target=None, backend='seer', media='movie'):
    payload = {'mediaType': media, 'mediaId': row_id, '_backend': backend}
    if target is not None:
        payload['_seer_target'] = target
    return {'id': row_id, 'tmdb_id': str(row_id), 'media_type': media, 'retry_count': 0, 'job_id': 1,
            'execution_id': None, 'unavailable_since': None, 'payload': json.dumps(payload)}


def work(rows, env, seer_factory, arr=None):
    """Run one worker cycle; seer_factory(api_url, api_key, **kwargs) returns the fake client."""
    db = MagicMock()
    db.expire_pending_approvals.return_value = 0
    db.check_request_exists.return_value = False
    db.mark_pending_submitting.return_value = True
    db.get_due_requests.return_value = rows
    with patch('api_service.jobs.queue_worker.DatabaseManager', return_value=db), \
            patch('api_service.jobs.queue_worker.ConfigService.get_runtime_config', return_value=env), \
            patch('api_service.jobs.queue_worker.SeerClient', side_effect=seer_factory), \
            patch('api_service.jobs.queue_worker.ArrRequestClient', return_value=arr or Client()):
        asyncio.run(_run_worker())
    return db


def two_clients(primary=None, secondary=None):
    """A SeerClient factory returning a distinct fake per instance URL."""
    clients = {'http://primary:5055': primary or Client(), 'http://secondary:5055': secondary or Client()}

    def factory(api_url, api_key, **kwargs):
        return clients[api_url]
    return factory, clients


SUCCESS = {'id': 11, 'createdAt': datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()}


# --- routing --------------------------------------------------------------------

def test_rows_are_delivered_by_the_client_of_their_recorded_target():
    factory, clients = two_clients(primary=Client(SUCCESS), secondary=Client(SUCCESS))
    db = work([row(1), row(2, target='secondary'), row(3, target='primary')], ENV, factory)
    assert [p['mediaId'] for p in clients['http://primary:5055'].calls] == [1, 3]
    assert [p['mediaId'] for p in clients['http://secondary:5055'].calls] == [2]
    assert db.mark_pending_submitted.call_count == 3
    assert db.mark_pending_unavailable.call_count == 0


def test_a_row_without_the_marker_is_still_primary():
    factory, clients = two_clients()
    work([row(1)], ENV, factory)
    assert len(clients['http://primary:5055'].calls) == 1
    assert clients['http://secondary:5055'].calls == []


def test_expiry_tracking_records_the_instance_the_request_was_sent_to():
    factory, clients = two_clients(primary=Client(SUCCESS), secondary=Client(SUCCESS))
    db = work([row(1), row(2, target='secondary')], ENV, factory)
    tracked = {call.args[0]: call.args[3] for call in db.track_seer_request.call_args_list}
    assert tracked == {1: 'http://primary:5055', 2: 'http://secondary:5055'}


def test_arr_rows_ignore_the_seer_target():
    arr = Client(True)
    factory, clients = two_clients()
    db = work([row(1, target='secondary', backend='arr')], ENV, factory, arr=arr)
    assert len(arr.calls) == 1
    assert clients['http://secondary:5055'].calls == []
    db.mark_pending_submitted.assert_called_once()


# --- outage isolation ------------------------------------------------------------

def test_a_down_secondary_parks_only_its_own_rows():
    factory, clients = two_clients(secondary=Client(BackendUnavailableError('down')))
    db = work([row(1), row(2, target='secondary'), row(3, target='secondary'), row(4)], ENV, factory)
    # Primary rows are delivered; the second secondary row is not even tried.
    assert [p['mediaId'] for p in clients['http://primary:5055'].calls] == [1, 4]
    assert [p['mediaId'] for p in clients['http://secondary:5055'].calls] == [2]
    assert db.mark_pending_unavailable.call_count == 2
    parked = {call.args[0] for call in db.mark_pending_unavailable.call_args_list}
    assert parked == {2, 3}
    assert db.mark_pending_submitted.call_count == 2
    assert db.increment_pending_retry.call_count == 0


def test_an_unconfigured_secondary_parks_its_rows_without_touching_primary():
    factory, clients = two_clients()
    db = work([row(1, target='secondary'), row(2)], PRIMARY_ONLY_ENV, factory)
    assert [p['mediaId'] for p in clients['http://primary:5055'].calls] == [2]
    assert db.mark_pending_unavailable.call_count == 1
    reason = db.mark_pending_unavailable.call_args.args[2]
    assert 'secondary' in reason.lower()
    db.mark_pending_submitted.assert_called_once()
    assert db.mark_pending_failed.call_count == 0


def test_a_broken_primary_does_not_park_secondary_rows():
    secondary = Client(SUCCESS)

    def factory(api_url, api_key, **kwargs):
        if api_url == 'http://primary:5055':
            raise ValueError('no url')
        return secondary
    db = work([row(1), row(2, target='secondary')], ENV, factory)
    assert [p['mediaId'] for p in secondary.calls] == [2]
    assert db.mark_pending_unavailable.call_count == 1
    assert db.mark_pending_unavailable.call_args.args[0] == 1
    db.mark_pending_submitted.assert_called_once_with(2, 0)


def test_primary_rows_never_wait_for_the_secondary_client():
    """The secondary client is built lazily: primary-only cycles never construct it."""
    constructed = []

    def factory(api_url, api_key, **kwargs):
        constructed.append(api_url)
        return Client(SUCCESS)
    work([row(1), row(2)], ENV, factory)
    assert constructed == ['http://primary:5055']


# --- database: the target write is atomic with the status change -----------------

class MemoryDB(RequestQueueMixin, WebhookMixin, SuggestionFeedbackMixin):
    db_type = 'sqlite'
    logger = MagicMock()

    def __init__(self):
        self.connection = sqlite3.connect(':memory:', detect_types=sqlite3.PARSE_DECLTYPES)
        self.connection.row_factory = sqlite3.Row
        SchemaManager(self).initialize_db()

    @contextmanager
    def get_connection(self):
        yield self.connection

    def add(self, row_id, status, payload, owner_id=7):
        self.connection.execute(
            'INSERT INTO pending_requests (id,tmdb_id,media_type,payload,status,owner_id) VALUES (?,?,?,?,?,?)',
            (row_id, str(row_id * 10), 'movie', json.dumps(payload), status, owner_id))
        self.connection.commit()

    def payload(self, row_id):
        return json.loads(self.connection.execute(
            'SELECT payload FROM pending_requests WHERE id=?', (row_id,)).fetchone()[0])

    def status(self, row_id):
        return self.connection.execute(
            'SELECT status FROM pending_requests WHERE id=?', (row_id,)).fetchone()[0]


@pytest.fixture
def db():
    memory = MemoryDB()
    yield memory
    memory.connection.close()


SEER_PAYLOAD = {'mediaType': 'movie', 'mediaId': 10}
ARR_PAYLOAD = {'mediaType': 'movie', 'mediaId': 20, '_backend': 'arr'}


def test_approve_merges_the_target_into_seer_payloads_only(db):
    db.add(1, 'awaiting_approval', dict(SEER_PAYLOAD))
    db.add(2, 'awaiting_approval', dict(ARR_PAYLOAD))
    assert db.decide_suggestions([1, 2], 7, 7, True, seer_target='secondary') == 2
    assert db.status(1) == 'queued' and db.status(2) == 'queued'
    assert db.payload(1)['_seer_target'] == 'secondary'
    assert '_seer_target' not in db.payload(2)  # arr rows keep their own routing


def test_approve_without_the_field_leaves_payloads_byte_identical(db):
    db.add(1, 'awaiting_approval', dict(SEER_PAYLOAD))
    db.decide_suggestions([1], 7, 7, True)
    assert db.payload(1) == SEER_PAYLOAD


def test_reject_does_not_write_the_target(db):
    db.add(1, 'awaiting_approval', dict(SEER_PAYLOAD))
    db.decide_suggestions([1], 7, 7, False, seer_target='secondary')
    assert db.status(1) == 'rejected'
    assert '_seer_target' not in db.payload(1)


def test_retry_re_routes_a_failed_row(db):
    db.add(1, 'failed', dict(SEER_PAYLOAD, _seer_target='secondary'))
    assert db.retry_suggestions([1], 7, seer_target='primary') == 1
    assert db.status(1) == 'queued'
    assert db.payload(1)['_seer_target'] == 'primary'


def test_request_again_re_routes_a_rejected_row(db):
    db.add(1, 'rejected', dict(SEER_PAYLOAD))
    assert db.request_rejected([1], 7, seer_target='secondary') == 1
    assert db.status(1) == 'queued'
    assert db.payload(1)['_seer_target'] == 'secondary'


def test_retry_without_the_field_keeps_the_recorded_target(db):
    db.add(1, 'failed', dict(SEER_PAYLOAD, _seer_target='secondary'))
    db.retry_suggestions([1], 7)
    assert db.payload(1)['_seer_target'] == 'secondary'


def test_list_suggestions_exposes_the_recorded_target(db):
    db.add(1, 'awaiting_approval', dict(SEER_PAYLOAD, _seer_target='secondary'))
    db.add(2, 'awaiting_approval', dict(SEER_PAYLOAD))
    items, _ = db.list_suggestions(7, 'awaiting_approval')
    targets = {item['id']: item['seer_target'] for item in items}
    assert targets == {1: 'secondary', 2: 'primary'}


# --- expiry verifies each tracked request against its own instance --------------

class ExpiryDB(RequestExpiryMixin):
    db_type = 'sqlite'
    logger = MagicMock()

    def __init__(self):
        self.connection = sqlite3.connect(':memory:', detect_types=sqlite3.PARSE_DECLTYPES)
        SchemaManager(self).initialize_db()

    @contextmanager
    def get_connection(self):
        yield self.connection


def _tracked_delivery(db, row_id, instance, age_days=8):
    created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=age_days)
    db.connection.execute(
        'INSERT INTO pending_requests(id,tmdb_id,media_type,payload,status) VALUES(?,?,?,?,?)',
        (row_id, str(row_id + 100), 'movie', '{}', 'submitted'))
    db.track_seer_request(row_id, row_id + 10, created_at, instance)
    return {'id': row_id + 10, 'createdAt': created_at.isoformat() + 'Z', 'status': 1,
            'type': 'movie', 'media': {'tmdbId': row_id + 100}}


def _run_expiry(db, env, seers):
    def factory(api_url, api_key):
        return seers[api_url]
    with patch.object(request_expiry, 'DatabaseManager', return_value=db), \
            patch.object(request_expiry.ConfigService, 'get_runtime_config', return_value=env), \
            patch.object(request_expiry, 'SeerClient', side_effect=factory):
        return asyncio.run(request_expiry.execute_request_expiry())


def _fake_seer(remote):
    seer = MagicMock()
    seer.__aenter__ = AsyncMock(return_value=seer)
    seer.__aexit__ = AsyncMock(return_value=False)
    seer._is_pending_request = SeerClient._is_pending_request
    seer.request_expiry_action = AsyncMock(return_value=(200, remote))
    return seer


EXPIRY_ENV = dict(ENV, SEER_AUTO_DECLINE_DAYS=7, SEER_AUTO_DECLINE_DRY_RUN=True)


def test_expiry_checks_each_tracked_instance_with_its_own_client():
    db = ExpiryDB()
    primary_remote = _tracked_delivery(db, 1, 'http://primary:5055')
    secondary_remote = _tracked_delivery(db, 2, 'http://secondary:5055')
    seers = {'http://primary:5055': _fake_seer(primary_remote),
             'http://secondary:5055': _fake_seer(secondary_remote)}
    result = _run_expiry(db, EXPIRY_ENV, seers)
    assert result['candidates'] == 2
    assert result['simulated'] == 2
    seers['http://primary:5055'].request_expiry_action.assert_awaited_once_with(11)
    seers['http://secondary:5055'].request_expiry_action.assert_awaited_once_with(12)


def test_expiry_without_a_secondary_leaves_its_tracked_rows_alone():
    db = ExpiryDB()
    primary_remote = _tracked_delivery(db, 1, 'http://primary:5055')
    _tracked_delivery(db, 2, 'http://secondary:5055')  # tracked while the secondary existed
    seers = {'http://primary:5055': _fake_seer(primary_remote)}
    env = {key: value for key, value in EXPIRY_ENV.items() if not key.startswith('SECONDARY_SEER')}
    result = _run_expiry(db, env, seers)
    assert result['candidates'] == 1
    assert result['simulated'] == 1
    seers['http://primary:5055'].request_expiry_action.assert_awaited_once_with(11)
