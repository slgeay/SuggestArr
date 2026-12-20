"""Dual Seer targets: identifier normalization, per-target config, client construction, config keys."""
import pytest

from api_service.config.config import get_config_sections, get_default_values
from api_service.services.config_secrets import SETTINGS_SECRET_KEYS, redact_settings
from api_service.services.integration_security import bind_flat_credentials
from api_service.services.seer import seer_config
from api_service.services.seer.seer_config import (
    create_seer_client,
    get_seer_target_config,
    is_secondary_seer_configured,
    list_seer_targets,
)
from api_service.services.seer.seer_targets import (
    SEER_TARGET_PAYLOAD_KEY,
    VALID_TARGETS,
    normalize_seer_target,
    payload_seer_target,
)

ENV = {
    'SEER_API_URL': 'http://primary:5055/',
    'SEER_TOKEN': 'primary-token',
    'SEER_SESSION_TOKEN': 'primary-session',
    'SEER_USER_NAME': 'primary-user',
    'SEER_USER_PSW': 'primary-psw',
    'SEER_EXTERNAL_URL': 'https://seer.example.com/',
    'SECONDARY_SEER_API_URL': 'http://secondary:5055/',
    'SECONDARY_SEER_TOKEN': 'secondary-token',
    'SECONDARY_SEER_SESSION_TOKEN': 'secondary-session',
    'SECONDARY_SEER_USER_NAME': 'secondary-user',
    'SECONDARY_SEER_USER_PSW': 'secondary-psw',
}


# --- target identifiers ------------------------------------------------------

def test_valid_targets_are_primary_and_secondary():
    assert VALID_TARGETS == frozenset({'primary', 'secondary'})
    assert SEER_TARGET_PAYLOAD_KEY == '_seer_target'


@pytest.mark.parametrize('value,expected', [
    (None, 'primary'), ('', 'primary'), ('primary', 'primary'), ('PRIMARY', 'primary'),
    ('secondary', 'secondary'), (' Secondary ', 'secondary'),
    ('garbage', 'primary'), (42, 'primary'), ('seer', 'primary'),
])
def test_normalize_seer_target(value, expected):
    assert normalize_seer_target(value) == expected


def test_payload_seer_target_reads_the_marker_and_defaults_to_primary():
    assert payload_seer_target({'_seer_target': 'secondary'}) == 'secondary'
    assert payload_seer_target({'_seer_target': 'garbage'}) == 'primary'
    assert payload_seer_target({}) == 'primary'
    assert payload_seer_target(None) == 'primary'
    assert payload_seer_target('not-a-dict') == 'primary'


# --- per-target configuration -------------------------------------------------

def test_primary_config_requires_url_and_token():
    assert get_seer_target_config({}, 'primary') is None
    assert get_seer_target_config({'SEER_API_URL': 'http://seer'}, 'primary') is None
    assert get_seer_target_config({'SEER_TOKEN': 'k'}, 'primary') is None
    config = get_seer_target_config(ENV, 'primary')
    assert config == {
        'api_url': 'http://primary:5055/',
        'token': 'primary-token',
        'session_token': 'primary-session',
        'user_name': 'primary-user',
        'password': 'primary-psw',
    }


def test_secondary_config_is_independent_from_primary():
    assert get_seer_target_config(ENV, 'secondary')['api_url'] == 'http://secondary:5055/'
    assert get_seer_target_config(ENV, 'secondary')['token'] == 'secondary-token'
    # A primary-only configuration leaves the secondary unconfigured.
    primary_only = {key: value for key, value in ENV.items() if not key.startswith('SECONDARY_SEER')}
    assert get_seer_target_config(primary_only, 'secondary') is None
    assert not is_secondary_seer_configured(primary_only)
    assert is_secondary_seer_configured(ENV)
    # Unknown targets normalize to primary.
    assert get_seer_target_config(ENV, 'garbage') == get_seer_target_config(ENV, 'primary')


def test_list_seer_targets_always_returns_both_targets():
    targets = list_seer_targets(ENV)
    assert [t['id'] for t in targets] == ['primary', 'secondary']
    primary, secondary = targets
    assert primary['configured'] is True
    # The browser-facing external URL wins over the internal API URL.
    assert primary['web_url'] == 'https://seer.example.com'
    assert primary['label'] == 'Primary'
    assert secondary['configured'] is True
    assert secondary['web_url'] == 'http://secondary:5055'
    assert secondary['label'] == 'Secondary'


def test_list_seer_targets_marks_an_unconfigured_secondary():
    env = {key: value for key, value in ENV.items() if not key.startswith('SECONDARY_SEER')}
    env['SEER_PRIMARY_LABEL'] = 'Home'
    env['SECONDARY_SEER_LABEL'] = 'Remote'
    primary, secondary = list_seer_targets(env)
    assert primary == {'id': 'primary', 'label': 'Home', 'configured': True,
                       'web_url': 'https://seer.example.com'}
    assert secondary == {'id': 'secondary', 'label': 'Remote', 'configured': False, 'web_url': None}


def test_list_seer_targets_falls_back_to_the_api_url_without_an_external_url():
    env = dict(ENV)
    del env['SEER_EXTERNAL_URL']
    assert list_seer_targets(env)[0]['web_url'] == 'http://primary:5055'


# --- client construction -------------------------------------------------------

def test_create_seer_client_returns_none_when_the_target_is_not_configured():
    assert create_seer_client({}, 'primary') is None
    assert create_seer_client({}, 'secondary') is None
    primary_only = {key: value for key, value in ENV.items() if not key.startswith('SECONDARY_SEER')}
    assert create_seer_client(primary_only, 'secondary') is None


def test_create_seer_client_builds_each_target_from_its_own_credentials(monkeypatch):
    built = {}

    class FakeClient:
        def __init__(self, api_url, api_key, **kwargs):
            built[api_url] = (api_key, kwargs)

    monkeypatch.setattr(seer_config, 'SeerClient', FakeClient)
    create_seer_client(ENV, 'primary')
    create_seer_client(ENV, 'secondary')
    assert built['http://primary:5055/'][0] == 'primary-token'
    assert built['http://secondary:5055/'][0] == 'secondary-token'
    assert built['http://secondary:5055/'][1]['session_token'] == 'secondary-session'
    assert built['http://secondary:5055/'][1]['seer_user_name'] == 'secondary-user'
    assert built['http://secondary:5055/'][1]['seer_password'] == 'secondary-psw'
    # Runtime kwargs override the delivery defaults.
    create_seer_client(ENV, 'secondary', number_of_seasons=3)
    assert built['http://secondary:5055/'][1]['number_of_seasons'] == 3


# --- config keys, section placement, secret handling ----------------------------

def test_secondary_seer_defaults():
    defaults = {key: value() for key, value in get_default_values().items()}
    assert defaults['SECONDARY_SEER_API_URL'] == ''
    assert defaults['SECONDARY_SEER_TOKEN'] == ''
    assert defaults['SECONDARY_SEER_USER_NAME'] is None
    assert defaults['SECONDARY_SEER_USER_PSW'] is None
    assert defaults['SECONDARY_SEER_SESSION_TOKEN'] is None
    assert defaults['SEER_PRIMARY_LABEL'] == 'Primary'
    assert defaults['SECONDARY_SEER_LABEL'] == 'Secondary'


def test_secondary_seer_keys_belong_to_the_services_section():
    services = get_config_sections()['services']
    for key in ('SECONDARY_SEER_API_URL', 'SECONDARY_SEER_TOKEN', 'SECONDARY_SEER_USER_NAME',
                'SECONDARY_SEER_USER_PSW', 'SECONDARY_SEER_SESSION_TOKEN',
                'SEER_PRIMARY_LABEL', 'SECONDARY_SEER_LABEL'):
        assert key in services


def test_secondary_seer_secrets_are_redacted_everywhere():
    from api_service.blueprints.config.routes import _SECRET_KEYS
    for key in ('SECONDARY_SEER_TOKEN', 'SECONDARY_SEER_USER_PSW', 'SECONDARY_SEER_SESSION_TOKEN'):
        assert key in SETTINGS_SECRET_KEYS
        assert key in _SECRET_KEYS
    redacted = redact_settings({'SECONDARY_SEER_TOKEN': 'live-token', 'SECONDARY_SEER_API_URL': 'http://s',
                                 'SECONDARY_SEER_USER_NAME': 'not-a-secret'})
    assert redacted['SECONDARY_SEER_TOKEN'] == '***'
    assert redacted['SECONDARY_SEER_API_URL'] == 'http://s'
    assert redacted['SECONDARY_SEER_USER_NAME'] == 'not-a-secret'


def test_bind_flat_credentials_protects_the_secondary_seer_keys():
    existing = {'SECONDARY_SEER_API_URL': 'http://old:5055', 'SECONDARY_SEER_TOKEN': 'old-token',
                'SECONDARY_SEER_SESSION_TOKEN': 'old-session'}
    # Changing the URL requires explicit new credentials, like the primary Seer.
    with pytest.raises(ValueError):
        bind_flat_credentials({'SECONDARY_SEER_API_URL': 'http://new:5055',
                               'SECONDARY_SEER_TOKEN': '***'}, existing)
    # Clearing the URL clears the token and the session.
    cleared = bind_flat_credentials({'SECONDARY_SEER_API_URL': ''}, existing)
    assert cleared['SECONDARY_SEER_TOKEN'] == ''
    assert cleared['SECONDARY_SEER_SESSION_TOKEN'] == ''
    # A new token invalidates the stored session.
    rotated = bind_flat_credentials({'SECONDARY_SEER_API_URL': 'http://old:5055',
                                     'SECONDARY_SEER_TOKEN': 'new-token'}, existing)
    assert rotated['SECONDARY_SEER_SESSION_TOKEN'] == ''
    # Untouched keys pass through unchanged.
    assert bind_flat_credentials({'LOG_LEVEL': 'DEBUG'}, existing) == {'LOG_LEVEL': 'DEBUG'}
