import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from flask import Flask, g

from api_service.blueprints.ai_search.routes import ai_search_inspiration, ai_search_query, ai_search_request


class TestAiSearchLanguage(unittest.IsolatedAsyncioTestCase):
    async def test_passes_valid_language_choices_and_defaults_to_prompt(self):
        app = Flask(__name__)
        for choice in (None, 'auto', 'any', 'en', 'es'):
            with self.subTest(choice=choice):
                body = {'query': 'a mystery'}
                if choice is not None:
                    body['original_language'] = choice
                with app.test_request_context(json=body), \
                     patch('api_service.blueprints.ai_search.routes.get_llm_client', return_value=object()), \
                     patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory:
                    factory.return_value.search = AsyncMock(return_value={'results': [], 'total': 0})
                    response, status = await ai_search_query.__wrapped__()
                self.assertEqual(status, 200)
                self.assertEqual(response.get_json()['status'], 'success')
                self.assertEqual(factory.return_value.search.await_args.kwargs['original_language'], choice or 'auto')

    async def test_invalid_language_is_rejected_before_calling_external_services(self):
        app = Flask(__name__)
        for choice in (None, '', 'English', 'en-US', 'ES', ['es'], {'id': 'es'}, 42, True):
            with self.subTest(choice=choice), \
                 app.test_request_context(json={'query': 'a mystery', 'original_language': choice}), \
                 patch('api_service.blueprints.ai_search.routes.get_llm_client') as llm, \
                 patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory:
                response, status = await ai_search_query.__wrapped__()
                self.assertEqual(status, 400)
                self.assertIn('original_language', response.get_json()['message'])
                llm.assert_not_called()
                factory.assert_not_called()


class TestAiSearchHistoryScope(unittest.IsolatedAsyncioTestCase):
    async def test_history_scope_uses_verified_provider_link_unless_admin_selects_ids(self):
        app = Flask(__name__)
        viewer = {'id': 7, 'role': 'user'}
        admin = {'id': 7, 'role': 'admin'}
        for provider in ('jellyfin', 'emby', 'plex'):
            own = {'provider': provider, 'external_user_id': 'own-id', 'verified': True}
            cases = [
                (viewer, [], [own], ['own-id']),
                (viewer, ['other-id'], [own], ['own-id']),
                (viewer, [], [], None),
                (viewer, ['other-id'], [], None),
                (viewer, [], [{**own, 'verified': False}], None),
                (viewer, [], [{'provider': provider, 'external_user_id': 'unproven'}], None),
                (viewer, [], [{**own, 'provider': 'different-provider'}], None),
                (viewer, [], [{**own, 'external_user_id': ''}], None),
                (admin, ['other-id'], [], ['other-id']),
                (admin, [], [own], ['own-id']),
                (admin, [], [], None),
                (None, ['other-id'], [own], None),
            ]
            for user, requested, profiles, expected in cases:
                with self.subTest(provider=provider, user=user, requested=requested, profiles=profiles), \
                     app.test_request_context(json={'query': 'a mystery', 'user_ids': requested}), \
                     patch('api_service.blueprints.ai_search.routes.DatabaseManager') as database, \
                     patch('api_service.blueprints.ai_search.routes.get_llm_client', return_value=object()), \
                     patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory:
                    g.current_user = user
                    database.return_value.get_user_media_profiles.return_value = profiles
                    factory.return_value.config = {'SELECTED_SERVICE': provider}
                    factory.return_value.search = AsyncMock(return_value={'results': [], 'total': 0})
                    response, status = await ai_search_query.__wrapped__()
                    self.assertEqual(status, 200)
                    self.assertEqual(response.get_json()['status'], 'success')
                    kwargs = factory.return_value.search.await_args.kwargs
                    self.assertEqual(kwargs['user_ids'], expected)
                    self.assertEqual(kwargs['use_history'], bool(expected))

    async def test_history_opt_out_is_preserved_with_a_verified_link(self):
        app = Flask(__name__)
        with app.test_request_context(json={'query': 'a mystery', 'use_history': False}), \
             patch('api_service.blueprints.ai_search.routes.DatabaseManager') as database, \
             patch('api_service.blueprints.ai_search.routes.get_llm_client', return_value=object()), \
             patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory:
            g.current_user = {'id': 7, 'role': 'user'}
            database.return_value.get_user_media_profiles.return_value = [
                {'provider': 'jellyfin', 'external_user_id': 'own-id', 'verified': True},
            ]
            factory.return_value.config = {'SELECTED_SERVICE': 'jellyfin'}
            factory.return_value.search = AsyncMock(return_value={})
            _, status = await ai_search_query.__wrapped__()
            self.assertEqual(status, 200)
            self.assertFalse(factory.return_value.search.await_args.kwargs['use_history'])


class TestAiSearchInspiration(unittest.IsolatedAsyncioTestCase):
    async def test_only_uses_current_users_linked_profile(self):
        app = Flask(__name__)
        with app.test_request_context('/inspiration?user_ids=other-user'), \
             patch('api_service.blueprints.ai_search.routes.DatabaseManager') as database, \
             patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory:
            g.current_user = {'id': 7, 'role': 'admin'}
            service = factory.return_value
            service.config = {'SELECTED_SERVICE': 'plex'}
            profile = {'provider': 'plex', 'external_user_id': 'own-id', 'verified': True}
            database.return_value.get_user_media_profiles.return_value = [
                {'provider': 'jellyfin', 'external_user_id': 'unused', 'verified': True}, profile,
            ]
            database.return_value.upsert_media_user_identity.return_value = {'id': 42}
            database.return_value.list_watched_media.return_value = [{'title': 'Saved'}, {'title': 'Kids', 'excluded': True}]
            service.inspiration = AsyncMock(return_value=[{'title': 'Own title'}])
            response, status = await ai_search_inspiration.__wrapped__()
            self.assertEqual(status, 200)
            self.assertEqual(response.get_json()['items'], [{'title': 'Own title'}])
            database.return_value.get_user_media_profiles.assert_called_once_with(7)
            database.return_value.list_watched_media.assert_called_once_with(42, limit=50)
            service.inspiration.assert_awaited_once_with(profile, [{'title': 'Saved'}])

    async def test_missing_profile_never_loads_all_server_history(self):
        app = Flask(__name__)
        with app.test_request_context(), \
             patch('api_service.blueprints.ai_search.routes.DatabaseManager') as database, \
             patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory:
            g.current_user = {'id': 8}
            factory.return_value.config = {'SELECTED_SERVICE': 'jellyfin'}
            database.return_value.get_user_media_profiles.return_value = []
            response, status = await ai_search_inspiration.__wrapped__()
            self.assertEqual(status, 200)
            self.assertEqual(response.get_json()['items'], [])
            factory.return_value.inspiration.assert_not_called()

    async def test_no_identity_does_not_access_database(self):
        app = Flask(__name__)
        with app.test_request_context(), \
             patch('api_service.blueprints.ai_search.routes.DatabaseManager') as database:
            response, status = await ai_search_inspiration.__wrapped__()
            self.assertEqual(status, 200)
            self.assertEqual(response.get_json()['items'], [])
            database.assert_not_called()

    async def test_unverified_profile_never_loads_live_or_saved_history(self):
        app = Flask(__name__)
        for role in ('user', 'admin'):
            for verified in (False, None):
                with self.subTest(role=role, verified=verified), app.test_request_context(), \
                     patch('api_service.blueprints.ai_search.routes.DatabaseManager') as database, \
                     patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory:
                    g.current_user = {'id': 7, 'role': role}
                    factory.return_value.config = {'SELECTED_SERVICE': 'jellyfin'}
                    database.return_value.get_user_media_profiles.return_value = [
                        {'provider': 'jellyfin', 'external_user_id': 'other-id', 'verified': verified},
                    ]
                    response, status = await ai_search_inspiration.__wrapped__()
                    self.assertEqual(status, 200)
                    self.assertEqual(response.get_json()['items'], [])
                    database.return_value.upsert_media_user_identity.assert_not_called()
                    database.return_value.list_watched_media.assert_not_called()
                    factory.return_value.inspiration.assert_not_called()

    async def test_errors_do_not_expose_internal_details(self):
        app = Flask(__name__)
        with app.test_request_context(), \
             patch('api_service.blueprints.ai_search.routes.DatabaseManager', side_effect=RuntimeError('private')), \
             patch('api_service.blueprints.ai_search.routes.AiSearchService'):
            g.current_user = {'id': 7}
            response, status = await ai_search_inspiration.__wrapped__()
            self.assertEqual(status, 503)
            self.assertNotIn('private', response.get_data(as_text=True))


def _response(status):
    response = MagicMock()
    response.status = status
    response.__aenter__ = AsyncMock(return_value=response)
    response.__aexit__ = AsyncMock(return_value=False)
    return response


def _session(response):
    session = MagicMock()
    session.post.return_value = response
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    return session


class TestAiSearchRequest(unittest.IsolatedAsyncioTestCase):
    async def test_retries_with_api_key_when_stored_session_is_forbidden(self):
        app = Flask(__name__)
        session_request = _session(_response(403))
        api_key_request = _session(_response(201))
        config = {
            "SEER_API_URL": "http://seer.local",
            "SEER_TOKEN": "api-key",
            "SEER_SESSION_TOKEN": "restricted-session",
        }

        with app.test_request_context(json={"tmdb_id": 42}), \
             patch("api_service.blueprints.ai_search.routes.ConfigService.get_runtime_config", return_value=config), \
             patch("api_service.blueprints.ai_search.routes.DatabaseManager"), \
             patch("api_service.blueprints.ai_search.routes.aiohttp.ClientSession",
                   side_effect=[session_request, api_key_request]) as client_session:
            response, status = await ai_search_request.__wrapped__()

        self.assertEqual(status, 200)
        self.assertEqual(response.get_json()["status"], "success")
        self.assertEqual(client_session.call_args_list[0].kwargs["cookies"], {"connect.sid": "restricted-session"})
        self.assertEqual(client_session.call_args_list[1].kwargs["headers"]["X-Api-Key"], "api-key")

    async def test_tv_request_sends_no_tvdb_id_and_keeps_metadata_on_requested_id(self):
        app = Flask(__name__)
        session = _session(_response(201))
        config = {"SEER_API_URL": "http://seer.local", "SEER_TOKEN": "api-key"}
        body = {"tmdb_id": 1399, "media_type": "tv",
                "metadata": {"id": "603", "title": "Game of Thrones", "poster_path": "/p.jpg", "secret": "x"}}

        with app.test_request_context(json=body), \
             patch("api_service.blueprints.ai_search.routes.ConfigService.get_runtime_config", return_value=config), \
             patch("api_service.blueprints.ai_search.routes.DatabaseManager") as database, \
             patch("api_service.blueprints.ai_search.routes.aiohttp.ClientSession", return_value=session):
            response, status = await ai_search_request.__wrapped__()

        self.assertEqual(status, 200)
        self.assertNotIn("tvdbId", session.post.call_args.kwargs["json"])
        saved, media_type = database.return_value.save_metadata.call_args.args
        self.assertEqual(saved, {"id": "1399", "title": "Game of Thrones", "poster_path": "/p.jpg"})
        self.assertEqual(media_type, "tv")

    async def test_request_errors_do_not_expose_internal_details(self):
        app = Flask(__name__)
        with app.test_request_context(json={"tmdb_id": 42}), \
             patch("api_service.blueprints.ai_search.routes.ConfigService.get_runtime_config",
                   side_effect=RuntimeError("http://internal:5055 token=abc")):
            response, status = await ai_search_request.__wrapped__()

        self.assertEqual(status, 500)
        self.assertNotIn("internal", response.get_data(as_text=True))


class TestAiSearchFeedbackValidation(unittest.IsolatedAsyncioTestCase):
    async def test_feedback_values_match_requests_page_and_unknown_is_rejected(self):
        from flask import Flask
        from api_service.blueprints.ai_search import routes
        app = Flask(__name__)
        with app.test_request_context('/feedback', method='POST',
                                      json={'tmdb_id': 1, 'media_type': 'movie', 'feedback': 'loved_it'}):
            response, status = routes.ai_search_feedback_set.__wrapped__() if hasattr(routes.ai_search_feedback_set, '__wrapped__') else routes.ai_search_feedback_set()
        self.assertEqual(status, 400)


class TestAiSearchRationaleLanguage(unittest.IsolatedAsyncioTestCase):
    """The query page shows titles, overviews and rationales in the reader's language."""

    RESULTS = [{'id': 1, 'media_type': 'movie', 'title': 'X', 'overview': 'Some plot.',
                'rationale': 'Because you watched Y.'}]

    async def _run_query(self, results, env=None, own_language=None, user=None, integration=None):
        app = Flask(__name__)
        with app.test_request_context(json={'query': 'a mystery'}), \
             patch('api_service.blueprints.ai_search.routes.get_llm_client', return_value=object()), \
             patch('api_service.blueprints.ai_search.routes.AiSearchService') as factory, \
             patch('api_service.blueprints.ai_search.routes.translate_rationales') as translate, \
             patch('api_service.blueprints.ai_search.routes.localize_items') as localize, \
             patch('api_service.blueprints.ai_search.routes.DatabaseManager') as db_factory, \
             patch('api_service.blueprints.ai_search.routes.load_env_vars', return_value=env or {}), \
             patch('api_service.blueprints.ai_search.routes._verified_media_profile', return_value=None):
            factory.return_value.search = AsyncMock(return_value={'results': results, 'total': len(results)})
            db_factory.return_value.get_user_language.return_value = own_language
            db_factory.return_value.get_integration.return_value = integration or {}
            if user is not None:
                g.current_user = user
            response, status = await ai_search_query.__wrapped__()
        return response, status, translate, localize, db_factory

    async def test_titles_and_overviews_are_localized_for_the_configured_language(self):
        response, status, _translate, localize, _db = await self._run_query(
            self.RESULTS, env={'TMDB_LANGUAGE': 'fr'})
        self.assertEqual(status, 200)
        localize.assert_called_once()
        items, language, _db, _api_key, fields = localize.call_args.args
        self.assertEqual(language, 'fr')
        self.assertEqual(items, self.RESULTS)
        self.assertEqual(fields, [('id', 'media_type', 'title', 'overview')])

    async def test_rationales_are_translated_for_the_configured_language(self):
        response, status, translate, _localize, _db = await self._run_query(self.RESULTS, env={'TMDB_LANGUAGE': 'fr'})
        self.assertEqual(status, 200)
        translate.assert_called_once()
        items, language, _db = translate.call_args.args
        self.assertEqual(language, 'fr')
        self.assertEqual(items, self.RESULTS)

    async def test_the_readers_own_language_wins_over_the_configured_default(self):
        _response, _status, translate, localize, _db = await self._run_query(
            self.RESULTS, env={'TMDB_LANGUAGE': 'fr'}, own_language='de', user={'id': 7, 'role': 'user'})
        _items, language, _db = translate.call_args.args
        self.assertEqual(language, 'de')
        _items, language, _db, _api_key, _fields = localize.call_args.args
        self.assertEqual(language, 'de')

    async def test_english_reader_keeps_the_original_language_code(self):
        _response, _status, translate, localize, _db = await self._run_query(self.RESULTS, env={})
        _items, language, _db = translate.call_args.args
        self.assertEqual(language, 'en')
        _items, language, _db, _api_key, _fields = localize.call_args.args
        self.assertEqual(language, 'en')

    async def test_the_tmdb_api_key_comes_from_the_integration_before_the_environment(self):
        _response, _status, _translate, localize, _db = await self._run_query(
            self.RESULTS, env={'TMDB_LANGUAGE': 'fr', 'TMDB_API_KEY': 'env-key'},
            integration={'api_key': 'integration-key'})
        _items, _language, _db, api_key, _fields = localize.call_args.args
        self.assertEqual(api_key, 'integration-key')

    async def test_the_tmdb_api_key_falls_back_to_the_environment(self):
        _response, _status, _translate, localize, _db = await self._run_query(
            self.RESULTS, env={'TMDB_LANGUAGE': 'fr', 'TMDB_API_KEY': 'env-key'})
        _items, _language, _db, api_key, _fields = localize.call_args.args
        self.assertEqual(api_key, 'env-key')

    async def test_results_without_rationales_still_localize_titles_but_skip_translation(self):
        results = [{'id': 1, 'media_type': 'movie', 'title': 'X', 'overview': 'Some plot.', 'rationale': ''}]
        response, status, translate, localize, db_factory = await self._run_query(
            results, env={'TMDB_LANGUAGE': 'fr'}, user={'id': 7, 'role': 'user'})
        self.assertEqual(status, 200)
        translate.assert_not_called()
        localize.assert_called_once()
        db_factory.return_value.get_user_language.assert_called_once()

    async def test_a_search_without_results_touches_neither_helper_nor_the_language_lookup(self):
        response, status, translate, localize, db_factory = await self._run_query([], env={'TMDB_LANGUAGE': 'fr'})
        self.assertEqual(status, 200)
        translate.assert_not_called()
        localize.assert_not_called()
        db_factory.return_value.get_user_language.assert_not_called()
