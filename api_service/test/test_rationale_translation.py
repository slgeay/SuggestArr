"""The "why it was suggested" rationale in the reader's language.

The stored rationale stays English; listing routes swap in a cached
translation per reader, translated by the LLM once per distinct text and
language.  Any failure keeps the original text.
"""
import asyncio
import sqlite3
import time
from unittest.mock import MagicMock

import pytest
from flask import Flask, g

from api_service.auth.limiter import limiter
from api_service.blueprints.automation import routes as automation_routes
from api_service.db.components.translation_mixin import TranslationMixin
from api_service.services.llm import rationale_translation as rt

ORIGINAL = "Because you enjoyed quiet sci-fi mysteries."
TRANSLATED = "Parce que vous avez aimé les mysteres de science-fiction calmes."


class Store(TranslationMixin):
    """Minimal DatabaseManager stand-in wired to an in-memory SQLite connection."""

    db_type = "sqlite"

    def __init__(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.executescript("""
            CREATE TABLE rationale_translations (rationale_hash TEXT NOT NULL, language TEXT NOT NULL,
                translated TEXT, fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (rationale_hash, language));
        """)

    def get_connection(self):
        return self.connection


def run(coro):
    return asyncio.run(coro)


def _fake_llm(responder, calls):
    """An LLM client whose create() collects its kwargs and answers via responder."""
    client = MagicMock()

    async def create(**kwargs):
        calls.append(kwargs)
        content = responder(kwargs)
        if content is None:
            raise RuntimeError("LLM failure")
        return MagicMock(choices=[MagicMock(message=MagicMock(content=content))])

    async def close():
        pass

    client.chat.completions.create = create
    client.close = close
    return client


def _patch_llm(monkeypatch, client):
    monkeypatch.setattr(rt, 'llm_runtime_config', lambda: {'LLM_MODEL': 'test-model'})
    monkeypatch.setattr(rt, 'get_llm_client', lambda **kwargs: client)


def _items():
    return [{'tmdb_id': '10', 'media_type': 'movie', 'title': 'The Messenger', 'rationale': ORIGINAL}]


# --- the cache ----------------------------------------------------------------

def test_a_cache_hit_avoids_the_llm(monkeypatch):
    store, calls = Store(), []
    store.save_rationale_translation(rt.rationale_hash(ORIGINAL), 'fr', TRANSLATED)
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: "SHOULD NOT BE CALLED", calls))

    items = _items()
    rt.translate_rationales(items, 'fr', store, run=run)

    assert items[0]['rationale'] == TRANSLATED
    assert calls == []


def test_a_miss_calls_the_llm_once_and_caches(monkeypatch):
    store, calls = Store(), []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: TRANSLATED, calls))

    for _ in range(2):
        items = _items()
        rt.translate_rationales(items, 'fr', store, run=run)
        assert items[0]['rationale'] == TRANSLATED

    assert len(calls) == 1
    cached = store.get_rationale_translations([rt.rationale_hash(ORIGINAL)], 'fr')
    assert cached == {rt.rationale_hash(ORIGINAL): TRANSLATED}


def test_the_same_text_is_cached_separately_per_language(monkeypatch):
    store, calls = Store(), []
    store.save_rationale_translation(rt.rationale_hash(ORIGINAL), 'fr', TRANSLATED)
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: "Weil du ruhige Sci-Fi-Krimis mochtest.", calls))

    items = _items()
    rt.translate_rationales(items, 'de', store, run=run)

    assert items[0]['rationale'] == "Weil du ruhige Sci-Fi-Krimis mochtest."
    assert len(calls) == 1
    assert store.get_rationale_translations([rt.rationale_hash(ORIGINAL)], 'fr') == {
        rt.rationale_hash(ORIGINAL): TRANSLATED}
    assert store.get_rationale_translations([rt.rationale_hash(ORIGINAL)], 'de') == {
        rt.rationale_hash(ORIGINAL): "Weil du ruhige Sci-Fi-Krimis mochtest."}


def test_items_without_a_rationale_are_left_alone(monkeypatch):
    store = Store()
    get_llm_client = MagicMock(side_effect=AssertionError("must not be called"))
    monkeypatch.setattr(rt, 'get_llm_client', get_llm_client)
    items = [{'tmdb_id': '10', 'media_type': 'movie', 'title': 'No rationale'},
             {'tmdb_id': '11', 'media_type': 'movie', 'rationale': None},
             {'tmdb_id': '12', 'media_type': 'movie', 'rationale': '   '}]
    assert rt.translate_rationales(items, 'fr', store, run=run) is items
    get_llm_client.assert_not_called()


# --- when translation does not happen -------------------------------------------

def test_english_readers_cost_no_lookup(monkeypatch):
    db = MagicMock()
    get_llm_client = MagicMock(side_effect=AssertionError("must not be called"))
    monkeypatch.setattr(rt, 'get_llm_client', get_llm_client)
    items = _items()
    rt.translate_rationales(items, 'en', db, run=run)
    assert items[0]['rationale'] == ORIGINAL
    db.get_rationale_translations.assert_not_called()
    get_llm_client.assert_not_called()


def test_an_unconfigured_llm_keeps_the_original_and_tries_again_next_time(monkeypatch):
    store = Store()
    monkeypatch.setattr(rt, 'llm_runtime_config', lambda: {})
    monkeypatch.setattr(rt, 'get_llm_client', lambda **kwargs: None)

    for _ in range(2):
        items = _items()
        rt.translate_rationales(items, 'fr', store, run=run)
        assert items[0]['rationale'] == ORIGINAL
    # A failure is not cached, so the next request asks again.
    assert store.get_rationale_translations([rt.rationale_hash(ORIGINAL)], 'fr') == {}


def test_an_llm_error_keeps_the_original(monkeypatch):
    store, calls = Store(), []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: None, calls))

    items = _items()
    rt.translate_rationales(items, 'fr', store, run=run)

    assert items[0]['rationale'] == ORIGINAL
    assert len(calls) == 1
    assert store.get_rationale_translations([rt.rationale_hash(ORIGINAL)], 'fr') == {}


def test_a_list_shaped_llm_answer_is_translated(monkeypatch):
    """Mistral returns content as a list of chunks; the translation is still read."""
    store, calls = Store(), []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: [{'type': 'text', 'text': TRANSLATED}], calls))

    items = _items()
    rt.translate_rationales(items, 'fr', store, run=run)

    assert items[0]['rationale'] == TRANSLATED


def test_an_empty_llm_answer_keeps_the_original(monkeypatch):
    store, calls = Store(), []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: "   ", calls))

    items = _items()
    rt.translate_rationales(items, 'fr', store, run=run)

    assert items[0]['rationale'] == ORIGINAL


def test_a_slow_llm_is_cut_off_by_the_budget(monkeypatch):
    """An unresponsive provider must not hold a list request: whatever has not
    answered when the budget is used up is left for the next request."""
    store, calls = Store(), []

    async def slow_create(**kwargs):
        calls.append(kwargs)
        await asyncio.sleep(30)
        return MagicMock(choices=[MagicMock(message=MagicMock(content=TRANSLATED))])

    client = MagicMock()
    client.chat.completions.create = slow_create

    async def close():
        pass

    client.close = close
    _patch_llm(monkeypatch, client)
    monkeypatch.setattr(rt, 'TRANSLATION_BUDGET_SECONDS', 0.05)

    started = time.monotonic()
    items = _items()
    rt.translate_rationales(items, 'fr', store, run=run)

    assert time.monotonic() - started < 5
    assert items[0]['rationale'] == ORIGINAL
    assert store.get_rationale_translations([rt.rationale_hash(ORIGINAL)], 'fr') == {}


def test_a_broken_cache_keeps_the_original():
    db = MagicMock()
    db.get_rationale_translations.side_effect = RuntimeError('database gone')
    items = _items()
    rt.translate_rationales(items, 'fr', db, run=run)
    assert items[0]['rationale'] == ORIGINAL


# --- failure logging ----------------------------------------------------------

def test_a_repeated_llm_failure_warns_once_then_logs_at_debug(monkeypatch):
    """A failure is retried on every request, so each distinct one must be
    visible in the default INFO logs once, without spamming them afterwards."""
    store, calls = Store(), []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: None, calls))
    logger = MagicMock()
    monkeypatch.setattr(rt, 'logger', logger)
    rt._warned_failures.clear()

    for _ in range(2):
        rt.translate_rationales(_items(), 'fr', store, run=run)

    assert logger.warning.call_count == 1
    assert "Rationale translation to '%s' failed" in logger.warning.call_args.args[0]
    assert logger.warning.call_args.args[1] == 'fr'
    assert logger.debug.call_count == 1

    # A different language is a distinct failure and warns again.
    rt.translate_rationales(_items(), 'de', store, run=run)
    assert logger.warning.call_count == 2


def test_an_unconfigured_llm_warns_at_warning_level(monkeypatch):
    store = Store()
    monkeypatch.setattr(rt, 'llm_runtime_config', lambda: {})
    monkeypatch.setattr(rt, 'get_llm_client', lambda **kwargs: None)
    logger = MagicMock()
    monkeypatch.setattr(rt, 'logger', logger)
    rt._warned_failures.clear()

    rt.translate_rationales(_items(), 'fr', store, run=run)

    assert logger.warning.call_count == 1
    assert 'LLM not configured' in logger.warning.call_args.args[0]


# --- the prompt -------------------------------------------------------------------

def test_the_prompt_names_the_language_and_asks_for_the_translation_only(monkeypatch):
    store, calls = Store(), []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: TRANSLATED, calls))

    rt.translate_rationales(_items(), 'fr', store, run=run)

    messages = calls[0]['messages']
    assert messages[0] == {'role': 'system',
                           'content': "You are a translator. Output only the translation, nothing else."}
    user = messages[1]['content']
    assert messages[1]['role'] == 'user'
    assert 'to French' in user
    assert ORIGINAL in user


@pytest.mark.parametrize('code, expected', [
    ('fr', 'French'), ('de', 'German'), ('pt-BR', 'Brazilian Portuguese'),
    ('ja', 'Japanese'), ('hi', 'Hindi'),
    ('fr-CA', 'French'),   # unknown region falls back to the base language
    ('xx', 'xx'),          # unknown code falls back to the raw code
])
def test_the_language_name_reaches_the_prompt(monkeypatch, code, expected):
    store, calls = Store(), []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: TRANSLATED, calls))

    rt.translate_rationales(_items(), code, store, run=run)

    assert f'to {expected}' in calls[0]['messages'][1]['content']


def test_the_budget_and_per_call_timeout_are_small():
    assert 2 <= rt.TRANSLATION_BUDGET_SECONDS <= 5
    assert rt.PER_CALL_TIMEOUT_SECONDS < 120


# --- the routes -------------------------------------------------------------------

def _app(monkeypatch, db):
    app = Flask(__name__)
    app.config.update(TESTING=True, RATELIMIT_ENABLED=False)

    @app.before_request
    def authenticate():
        g.current_user = {'id': '1', 'username': 'achim', 'role': 'user'}

    limiter.init_app(app)
    app.register_blueprint(automation_routes.automation_bp, url_prefix='/api/automation')
    return app.test_client()


def _route_db(language):
    db = MagicMock()
    db.get_user_language.return_value = language
    db.get_integration.return_value = {}
    db.get_translations.return_value = {}
    db.get_rationale_translations.return_value = {}
    db.list_suggestions.return_value = (_items(), 1)
    return db


def test_the_workflow_list_shows_a_french_reader_the_translated_rationale(monkeypatch):
    db = _route_db('fr')
    calls = []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: TRANSLATED, calls))
    monkeypatch.setattr(automation_routes, 'DatabaseManager', MagicMock(return_value=db))
    monkeypatch.setattr(automation_routes, 'load_env_vars', lambda: {})
    client = _app(monkeypatch, db)

    body = client.get('/api/automation/requests/workflow').get_json()

    assert body['items'][0]['rationale'] == TRANSLATED
    assert len(calls) == 1
    db.save_rationale_translation.assert_called_once_with(rt.rationale_hash(ORIGINAL), 'fr', TRANSLATED)


def test_the_workflow_list_keeps_the_original_for_an_english_reader(monkeypatch):
    db = _route_db(None)
    calls = []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: TRANSLATED, calls))
    monkeypatch.setattr(automation_routes, 'DatabaseManager', MagicMock(return_value=db))
    monkeypatch.setattr(automation_routes, 'load_env_vars', lambda: {})
    client = _app(monkeypatch, db)

    body = client.get('/api/automation/requests/workflow').get_json()

    assert body['items'][0]['rationale'] == ORIGINAL
    assert calls == []
    db.get_rationale_translations.assert_not_called()


def test_the_grouped_request_list_translates_the_rationale_of_its_requests(monkeypatch):
    db = _route_db('fr')
    db.get_all_requests_grouped_by_source.return_value = {'data': [{
        'source_id': '1', 'media_type': 'movie', 'source_title': 'Source', 'source_overview': 'S.',
        'requests': [{'request_id': '2', 'media_type': 'movie', 'title': 'Suggestion',
                      'overview': 'X.', 'rationale': ORIGINAL}],
    }]}
    calls = []
    _patch_llm(monkeypatch, _fake_llm(lambda kwargs: TRANSLATED, calls))
    monkeypatch.setattr(automation_routes, 'DatabaseManager', MagicMock(return_value=db))
    monkeypatch.setattr(automation_routes, 'load_env_vars', lambda: {})
    client = _app(monkeypatch, db)

    source = client.get('/api/automation/requests').get_json()['data'][0]

    assert source['requests'][0]['rationale'] == TRANSLATED
    assert len(calls) == 1
