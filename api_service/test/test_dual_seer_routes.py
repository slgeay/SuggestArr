"""HTTP contract of the dual Seer routing: /api/seer/targets, /api/seer/test-secondary,
the automation decide endpoints' seer_target field, and the AI Search request field."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from flask import Flask, g

from api_service.auth.limiter import limiter
from api_service.api.v1 import blueprint as public_api_v1
from api_service.blueprints.ai_search import routes as ai_search_routes
from api_service.blueprints.automation import routes as automation_routes
from api_service.blueprints.jobs import routes as jobs_routes
from api_service.blueprints.seer import routes as seer_routes

ADMIN = {'id': 1, 'username': 'admin', 'role': 'admin'}
USER = {'id': 2, 'username': 'bob', 'role': 'user'}

FULL_ENV = {
    'SEER_API_URL': 'http://primary:5055', 'SEER_TOKEN': 'primary-token',
    'SEER_EXTERNAL_URL': 'https://seer.example.com',
    'SECONDARY_SEER_API_URL': 'http://secondary:5055', 'SECONDARY_SEER_TOKEN': 'secondary-token',
    'SEER_PRIMARY_LABEL': 'Home', 'SECONDARY_SEER_LABEL': 'Remote',
}
PRIMARY_ONLY_ENV = {key: value for key, value in FULL_ENV.items() if not key.startswith('SECONDARY_SEER')}


def _app(blueprint, prefix, user=ADMIN):
    app = Flask(__name__)
    app.config.update(TESTING=True, RATELIMIT_ENABLED=False)
    limiter.init_app(app)

    @app.before_request
    def inject_user():
        g.current_user = user

    app.register_blueprint(blueprint, url_prefix=prefix)
    return app.test_client()


# --- GET /api/seer/targets -------------------------------------------------------

def test_targets_lists_both_instances_with_labels_and_web_urls(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: FULL_ENV)
    client = _app(seer_routes.seer_bp, '/api/seer', user=USER)  # any authenticated user
    response = client.get('/api/seer/targets')
    assert response.status_code == 200
    assert response.get_json()['targets'] == [
        {'id': 'primary', 'label': 'Home', 'configured': True, 'web_url': 'https://seer.example.com'},
        {'id': 'secondary', 'label': 'Remote', 'configured': True, 'web_url': 'http://secondary:5055'},
    ]


def test_targets_marks_the_secondary_unconfigured_without_leaking_secrets(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: PRIMARY_ONLY_ENV)
    client = _app(seer_routes.seer_bp, '/api/seer')
    response = client.get('/api/seer/targets')
    assert response.status_code == 200
    targets = response.get_json()['targets']
    assert targets[1] == {'id': 'secondary', 'label': 'Secondary', 'configured': False, 'web_url': None}
    assert 'secondary-token' not in response.get_data(as_text=True)


def test_targets_rejects_query_overrides(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: FULL_ENV)
    client = _app(seer_routes.seer_bp, '/api/seer')
    assert client.get('/api/seer/targets?target=secondary').status_code == 400


# --- GET|POST /api/seer/test-secondary ---------------------------------------------

def test_test_secondary_is_400_when_not_configured(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: PRIMARY_ONLY_ENV)
    client = _app(seer_routes.seer_bp, '/api/seer')
    response = client.post('/api/seer/test-secondary', json={})
    assert response.status_code == 400
    assert 'not configured' in response.get_json()['message']


def test_test_secondary_rejects_an_incomplete_explicit_tuple(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: FULL_ENV)
    client = _app(seer_routes.seer_bp, '/api/seer')
    response = client.post('/api/seer/test-secondary', json={'SECONDARY_SEER_API_URL': 'http://10.0.0.5:5055'})
    assert response.status_code == 400


def test_test_secondary_uses_the_saved_configuration(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: FULL_ENV)
    monkeypatch.setattr(seer_routes, 'validate_url', lambda *args, **kwargs: None)  # no DNS in tests
    monkeypatch.setattr(seer_routes, '_simple_seer_http_test',
                        AsyncMock(return_value=(True, 'ok', {'http_status': 200})))
    seer = MagicMock()
    seer.__aenter__ = AsyncMock(return_value=seer)
    seer.__aexit__ = AsyncMock(return_value=False)
    seer.get_all_users = AsyncMock(return_value=[{'id': 1, 'username': 'bob'}])
    monkeypatch.setattr(seer_routes, 'SeerClient', MagicMock(return_value=seer))
    client = _app(seer_routes.seer_bp, '/api/seer')
    response = client.post('/api/seer/test-secondary', json={})
    assert response.status_code == 200
    assert response.get_json()['status'] == 'success'
    # The client was built from the secondary credentials, not the primary's.
    assert seer_routes.SeerClient.call_args.kwargs['api_url'] == 'http://secondary:5055'
    assert seer_routes.SeerClient.call_args.kwargs['api_key'] == 'secondary-token'


def test_test_secondary_accepts_explicit_body_credentials(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: PRIMARY_ONLY_ENV)
    monkeypatch.setattr(seer_routes, 'validate_url', lambda *args, **kwargs: None)  # no DNS in tests
    monkeypatch.setattr(seer_routes, '_simple_seer_http_test',
                        AsyncMock(return_value=(True, 'ok', {'http_status': 200})))
    seer = MagicMock()
    seer.__aenter__ = AsyncMock(return_value=seer)
    seer.__aexit__ = AsyncMock(return_value=False)
    seer.get_all_users = AsyncMock(return_value=[{'id': 1}])
    monkeypatch.setattr(seer_routes, 'SeerClient', MagicMock(return_value=seer))
    client = _app(seer_routes.seer_bp, '/api/seer')
    response = client.post('/api/seer/test-secondary', json={
        'SECONDARY_SEER_API_URL': 'http://10.0.0.5:5055', 'SECONDARY_SEER_TOKEN': 'explicit-token'})
    assert response.status_code == 200
    assert seer_routes.SeerClient.call_args.kwargs['api_key'] == 'explicit-token'


def test_test_secondary_requires_admin(monkeypatch):
    monkeypatch.setattr(seer_routes, 'load_env_vars', lambda: FULL_ENV)
    client = _app(seer_routes.seer_bp, '/api/seer', user=USER)
    assert client.post('/api/seer/test-secondary', json={}).status_code == 403


# --- automation decide endpoints ----------------------------------------------------

def _automation_client(monkeypatch, env):
    db = MagicMock()
    db.decide_suggestions.return_value = 1
    db.retry_suggestions.return_value = 1
    db.request_rejected.return_value = 1
    monkeypatch.setattr(automation_routes, 'DatabaseManager', MagicMock(return_value=db))
    monkeypatch.setattr(automation_routes, 'load_env_vars', lambda: env)
    return _app(automation_routes.automation_bp, '/api/automation'), db


def test_approve_with_an_unconfigured_secondary_is_400(monkeypatch):
    client, db = _automation_client(monkeypatch, PRIMARY_ONLY_ENV)
    response = client.post('/api/automation/requests/workflow/approve',
                           json={'ids': [1], 'seer_target': 'secondary'})
    assert response.status_code == 400
    assert response.get_json()['message'] == 'Secondary Seer is not configured.'
    db.decide_suggestions.assert_not_called()


def test_reject_and_retry_also_validate_the_target(monkeypatch):
    client, db = _automation_client(monkeypatch, PRIMARY_ONLY_ENV)
    for path in ('reject', 'blacklist', 'retry', 'request-again'):
        response = client.post(f'/api/automation/requests/workflow/{path}',
                               json={'ids': [1], 'seer_target': 'secondary'})
        assert response.status_code == 400, path
    db.decide_suggestions.assert_not_called()
    db.retry_suggestions.assert_not_called()
    db.request_rejected.assert_not_called()


def test_approve_passes_the_normalized_target_to_the_queue(monkeypatch):
    client, db = _automation_client(monkeypatch, FULL_ENV)
    response = client.post('/api/automation/requests/workflow/approve',
                           json={'ids': [1], 'seer_target': ' Secondary '})
    assert response.status_code == 200
    assert db.decide_suggestions.call_args.kwargs['seer_target'] == 'secondary'


def test_approve_without_the_field_keeps_the_exact_previous_call(monkeypatch):
    client, db = _automation_client(monkeypatch, FULL_ENV)
    response = client.post('/api/automation/requests/workflow/approve', json={'ids': [1]})
    assert response.status_code == 200
    args, kwargs = db.decide_suggestions.call_args
    assert 'seer_target' not in kwargs
    assert args[:5] == ([1], None, 1, True, False)


def test_retry_and_request_again_pass_the_target_when_sent(monkeypatch):
    client, db = _automation_client(monkeypatch, FULL_ENV)
    assert client.post('/api/automation/requests/workflow/retry',
                       json={'ids': [1], 'seer_target': 'secondary'}).status_code == 200
    assert db.retry_suggestions.call_args.kwargs['seer_target'] == 'secondary'
    assert client.post('/api/automation/requests/workflow/request-again',
                       json={'ids': [1], 'seer_target': 'primary'}).status_code == 200
    assert db.request_rejected.call_args.kwargs['seer_target'] == 'primary'


def test_an_unknown_target_value_normalizes_to_primary(monkeypatch):
    client, db = _automation_client(monkeypatch, PRIMARY_ONLY_ENV)
    response = client.post('/api/automation/requests/workflow/approve',
                           json={'ids': [1], 'seer_target': 'garbage'})
    assert response.status_code == 200
    assert db.decide_suggestions.call_args.kwargs['seer_target'] == 'primary'


# --- legacy jobs decide endpoints --------------------------------------------------

def _jobs_client(monkeypatch, env):
    db = MagicMock()
    db.decide_suggestions.return_value = 1
    db.retry_suggestions.return_value = 1
    repository = MagicMock()
    repository.db = db
    monkeypatch.setattr(jobs_routes, 'JobRepository', MagicMock(return_value=repository))
    monkeypatch.setattr(jobs_routes, 'load_env_vars', lambda: env)
    return _app(jobs_routes.jobs_bp, '/api/jobs'), db


def test_jobs_approve_with_an_unconfigured_secondary_is_400(monkeypatch):
    client, db = _jobs_client(monkeypatch, PRIMARY_ONLY_ENV)
    response = client.post('/api/jobs/suggestions/approve',
                           json={'ids': [1], 'seer_target': 'secondary'})
    assert response.status_code == 400
    assert response.get_json() == {'status': 'error', 'message': 'Secondary Seer is not configured.'}
    db.decide_suggestions.assert_not_called()


def test_jobs_reject_blacklist_and_retry_also_validate_the_target(monkeypatch):
    client, db = _jobs_client(monkeypatch, PRIMARY_ONLY_ENV)
    for path in ('reject', 'blacklist', 'retry'):
        response = client.post(f'/api/jobs/suggestions/{path}',
                               json={'ids': [1], 'seer_target': 'secondary'})
        assert response.status_code == 400, path
        assert response.get_json()['message'] == 'Secondary Seer is not configured.'
    db.decide_suggestions.assert_not_called()
    db.retry_suggestions.assert_not_called()


def test_jobs_approve_passes_the_normalized_target_to_the_queue(monkeypatch):
    client, db = _jobs_client(monkeypatch, FULL_ENV)
    response = client.post('/api/jobs/suggestions/approve',
                           json={'ids': [1], 'seer_target': ' Secondary '})
    assert response.status_code == 200
    assert db.decide_suggestions.call_args.kwargs['seer_target'] == 'secondary'


def test_jobs_approve_without_the_field_keeps_the_exact_previous_call(monkeypatch):
    client, db = _jobs_client(monkeypatch, FULL_ENV)
    response = client.post('/api/jobs/suggestions/approve', json={'ids': [1]})
    assert response.status_code == 200
    args, kwargs = db.decide_suggestions.call_args
    assert 'seer_target' not in kwargs
    assert args[:5] == ([1], None, 1, True, False)


def test_jobs_retry_passes_the_target_only_when_sent(monkeypatch):
    client, db = _jobs_client(monkeypatch, FULL_ENV)
    assert client.post('/api/jobs/suggestions/retry',
                       json={'ids': [1], 'seer_target': 'secondary'}).status_code == 200
    assert db.retry_suggestions.call_args.kwargs['seer_target'] == 'secondary'
    assert client.post('/api/jobs/suggestions/retry', json={'ids': [1]}).status_code == 200
    assert 'seer_target' not in db.retry_suggestions.call_args.kwargs


def test_jobs_reject_and_blacklist_validate_but_never_write_the_marker(monkeypatch):
    client, db = _jobs_client(monkeypatch, FULL_ENV)
    for path, blacklist in (('reject', False), ('blacklist', True)):
        response = client.post(f'/api/jobs/suggestions/{path}',
                               json={'ids': [1], 'seer_target': 'secondary'})
        assert response.status_code == 200, path
        args, kwargs = db.decide_suggestions.call_args
        assert 'seer_target' not in kwargs, path
        assert args[:5] == ([1], None, 1, False, blacklist)


# --- public API v1 suggestion actions ------------------------------------------------

def _public_api_client(monkeypatch, env):
    db = MagicMock()
    db.decide_suggestions.return_value = 1
    db.retry_suggestions.return_value = 1
    db.request_rejected.return_value = 1
    monkeypatch.setattr(public_api_v1, 'DatabaseManager', MagicMock(return_value=db))
    monkeypatch.setattr(public_api_v1, 'load_env_vars', lambda: env)
    return _app(public_api_v1.public_api_v1_bp, '/api/v1'), db


def test_public_api_rejects_an_unconfigured_secondary_for_every_action(monkeypatch):
    client, db = _public_api_client(monkeypatch, PRIMARY_ONLY_ENV)
    for action in ('approve', 'reject', 'blacklist', 'retry', 'request_again'):
        response = client.post('/api/v1/suggestions/actions',
                               json={'action': action, 'ids': [1], 'seer_target': 'secondary'})
        assert response.status_code == 400, action
        assert response.get_json() == {'error': {'code': 'validation_error',
                                                 'message': 'Secondary Seer is not configured.'}}
    db.decide_suggestions.assert_not_called()
    db.retry_suggestions.assert_not_called()
    db.request_rejected.assert_not_called()


def test_public_api_delivering_actions_forward_the_target(monkeypatch):
    client, db = _public_api_client(monkeypatch, FULL_ENV)
    assert client.post('/api/v1/suggestions/actions',
                       json={'action': 'approve', 'ids': [1], 'seer_target': 'secondary'}).status_code == 200
    assert db.decide_suggestions.call_args.kwargs['seer_target'] == 'secondary'
    assert client.post('/api/v1/suggestions/actions',
                       json={'action': 'retry', 'ids': [1], 'seer_target': 'secondary'}).status_code == 200
    assert db.retry_suggestions.call_args.kwargs['seer_target'] == 'secondary'
    assert client.post('/api/v1/suggestions/actions',
                       json={'action': 'request_again', 'ids': [1], 'seer_target': 'primary'}).status_code == 200
    assert db.request_rejected.call_args.kwargs['seer_target'] == 'primary'


def test_public_api_without_the_field_keeps_the_exact_previous_call(monkeypatch):
    client, db = _public_api_client(monkeypatch, FULL_ENV)
    for action in ('approve', 'reject', 'blacklist', 'retry', 'request_again'):
        response = client.post('/api/v1/suggestions/actions', json={'action': action, 'ids': [1]})
        assert response.status_code == 200, action
    for call in (db.decide_suggestions.call_args_list[0], db.decide_suggestions.call_args_list[1],
                 db.decide_suggestions.call_args_list[2], db.retry_suggestions.call_args,
                 db.request_rejected.call_args):
        assert 'seer_target' not in call.kwargs


def test_public_api_reject_and_blacklist_validate_but_never_write_the_marker(monkeypatch):
    client, db = _public_api_client(monkeypatch, FULL_ENV)
    for action in ('reject', 'blacklist'):
        response = client.post('/api/v1/suggestions/actions',
                               json={'action': action, 'ids': [1], 'seer_target': 'secondary'})
        assert response.status_code == 200, action
        assert 'seer_target' not in db.decide_suggestions.call_args.kwargs, action


# --- AI Search /request ---------------------------------------------------------------

def _ai_search_call(monkeypatch, env, body):
    """Call the ai_search_request view directly (bypassing the limiter)."""
    monkeypatch.setattr(ai_search_routes.ConfigService, 'get_runtime_config', lambda: env)
    app = Flask(__name__)
    with app.test_request_context(json=body):
        return asyncio.run(ai_search_routes.ai_search_request.__wrapped__())


def test_ai_search_request_rejects_an_unconfigured_secondary(monkeypatch):
    response, status = _ai_search_call(monkeypatch, PRIMARY_ONLY_ENV,
                                       {'tmdb_id': 1, 'media_type': 'movie', 'seer_target': 'secondary'})
    assert status == 400
    assert response.get_json()['message'] == 'Secondary Seer is not configured.'


def test_ai_search_request_posts_to_the_secondary_instance(monkeypatch):
    posted = []

    class FakeResponse:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

    class FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        def post(self, url, **kwargs):
            posted.append(url)
            return FakeResponse()

    monkeypatch.setattr(ai_search_routes.aiohttp, 'ClientSession', FakeSession)
    record = MagicMock()
    monkeypatch.setattr(ai_search_routes, '_record_local_request', record)
    response, status = _ai_search_call(monkeypatch, FULL_ENV,
                                       {'tmdb_id': 1, 'media_type': 'movie', 'seer_target': 'secondary'})
    assert status == 200
    assert posted == ['http://secondary:5055/api/v1/request']
    record.assert_called_once()


def test_ai_search_request_defaults_to_the_primary_instance(monkeypatch):
    posted = []

    class FakeResponse:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

    class FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        def post(self, url, **kwargs):
            posted.append(url)
            return FakeResponse()

    monkeypatch.setattr(ai_search_routes.aiohttp, 'ClientSession', FakeSession)
    monkeypatch.setattr(ai_search_routes, '_record_local_request', MagicMock())
    response, status = _ai_search_call(monkeypatch, FULL_ENV, {'tmdb_id': 1, 'media_type': 'movie'})
    assert status == 200
    assert posted == ['http://primary:5055/api/v1/request']
