"""
Tests for the optional secondary media server in the library-content helpers.

Covers:
- get_secondary_server_config(): missing/partial/unsupported config, valid providers
- load_secondary_media_server_content(): Jellyfin/Emby and Plex clients, fail-open
- load_library_content(): not configured = unchanged, title present on the
  secondary server = treated as owned, title absent everywhere = kept,
  secondary client failure = fail-open, snapshot callers still get the secondary
"""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from api_service.services.library_content import (
    get_secondary_server_config,
    load_library_content,
    load_secondary_media_server_content,
)


def _seer_client(exclude_downloaded=True, available=None):
    seer_client = MagicMock()
    seer_client.exclude_downloaded = exclude_downloaded
    seer_client.get_available_tmdb_ids = AsyncMock(
        return_value=available if available is not None else {'movie': set(), 'tv': set()}
    )
    return seer_client


def _media_client(existing_content):
    client = MagicMock()
    client.existing_content = existing_content
    client.init_existing_content = AsyncMock()
    client.close = AsyncMock()
    return client


SECONDARY_ENV = {
    'SECONDARY_SERVICE': 'jellyfin',
    'SECONDARY_API_URL': 'http://secondary:8096',
    'SECONDARY_TOKEN': 'secondary-token',
    'SECONDARY_LIBRARIES': [{'id': 'lib9', 'name': 'Movies'}],
}


class TestGetSecondaryServerConfig(unittest.TestCase):

    def test_not_configured_returns_none(self):
        self.assertIsNone(get_secondary_server_config({}))
        self.assertIsNone(get_secondary_server_config({
            'SECONDARY_SERVICE': '', 'SECONDARY_API_URL': '', 'SECONDARY_TOKEN': '',
        }))

    def test_partial_config_returns_none(self):
        for env in (
            {'SECONDARY_SERVICE': 'jellyfin'},
            {'SECONDARY_SERVICE': 'jellyfin', 'SECONDARY_API_URL': 'http://s'},
            {'SECONDARY_SERVICE': 'jellyfin', 'SECONDARY_TOKEN': 'k'},
            {'SECONDARY_API_URL': 'http://s', 'SECONDARY_TOKEN': 'k'},
        ):
            self.assertIsNone(get_secondary_server_config(env), env)

    def test_unsupported_service_returns_none(self):
        env = {**SECONDARY_ENV, 'SECONDARY_SERVICE': 'kodi'}
        self.assertIsNone(get_secondary_server_config(env))

    def test_valid_config_is_normalized(self):
        config = get_secondary_server_config({
            'SECONDARY_SERVICE': ' Emby ',
            'SECONDARY_API_URL': ' http://secondary:8096 ',
            'SECONDARY_TOKEN': ' secondary-token ',
            'SECONDARY_LIBRARIES': [{'id': 'lib9'}],
        })
        self.assertEqual(config, {
            'service': 'emby',
            'api_url': 'http://secondary:8096',
            'token': 'secondary-token',
            'libraries': [{'id': 'lib9'}],
        })

    def test_non_list_libraries_become_empty(self):
        config = get_secondary_server_config({**SECONDARY_ENV, 'SECONDARY_LIBRARIES': 'lib9'})
        self.assertEqual(config['libraries'], [])

    def test_plex_is_supported(self):
        config = get_secondary_server_config({**SECONDARY_ENV, 'SECONDARY_SERVICE': 'plex'})
        self.assertEqual(config['service'], 'plex')


class TestLoadSecondaryMediaServerContent(unittest.IsolatedAsyncioTestCase):

    async def test_not_configured_returns_empty_without_client(self):
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient') as cls, \
                patch('api_service.services.plex.plex_client.PlexClient') as plex_cls:
            result = await load_secondary_media_server_content({'SELECTED_SERVICE': 'jellyfin'})

        self.assertEqual(result, {})
        cls.assert_not_called()
        plex_cls.assert_not_called()

    async def test_jellyfin_library_ids_are_loaded_and_client_closed(self):
        client = _media_client({'movie': [{'tmdb_id': '603'}], 'tv': [{'tmdb_id': '1399'}]})
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', return_value=client) as cls:
            result = await load_secondary_media_server_content(SECONDARY_ENV)

        self.assertEqual(result, {'movie': {'603'}, 'tv': {'1399'}})
        cls.assert_called_once_with(
            'http://secondary:8096', 'secondary-token', 10, [{'id': 'lib9', 'name': 'Movies'}],
        )
        client.close.assert_awaited_once()

    async def test_emby_uses_the_jellyfin_client(self):
        client = _media_client({'movie': [{'tmdb_id': '603'}]})
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', return_value=client) as cls:
            result = await load_secondary_media_server_content({**SECONDARY_ENV, 'SECONDARY_SERVICE': 'emby'})

        self.assertEqual(result, {'movie': {'603'}})
        cls.assert_called_once()

    async def test_plex_library_ids_are_loaded_and_client_closed(self):
        client = _media_client({'movie': [{'tmdb_id': '603'}]})
        with patch('api_service.services.plex.plex_client.PlexClient', return_value=client) as cls:
            result = await load_secondary_media_server_content({**SECONDARY_ENV, 'SECONDARY_SERVICE': 'plex'})

        self.assertEqual(result, {'movie': {'603'}})
        cls.assert_called_once_with(
            api_url='http://secondary:8096', token='secondary-token',
            max_content=10, library_ids=[{'id': 'lib9', 'name': 'Movies'}],
        )
        client.close.assert_awaited_once()

    async def test_client_failure_is_fail_open(self):
        client = _media_client({})
        client.init_existing_content = AsyncMock(side_effect=TimeoutError('unreachable'))
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', return_value=client):
            result = await load_secondary_media_server_content(SECONDARY_ENV)

        self.assertEqual(result, {})
        client.close.assert_awaited_once()

    async def test_unsupported_service_returns_empty_without_client(self):
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient') as cls:
            result = await load_secondary_media_server_content({**SECONDARY_ENV, 'SECONDARY_SERVICE': 'kodi'})

        self.assertEqual(result, {})
        cls.assert_not_called()


class TestLoadLibraryContentWithSecondaryServer(unittest.IsolatedAsyncioTestCase):

    def _primary_env(self, **overrides):
        env = {
            'SELECTED_SERVICE': 'jellyfin',
            'JELLYFIN_API_URL': 'http://primary:8096',
            'JELLYFIN_TOKEN': 'primary-token',
        }
        env.update(overrides)
        return env

    async def test_not_configured_leaves_primary_behaviour_unchanged(self):
        primary = _media_client({'movie': [{'tmdb_id': '603'}]})
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', return_value=primary) as cls:
            result = await load_library_content(self._primary_env(), _seer_client(available={'movie': {'155'}}))

        # Only the primary server was read; the result is exactly primary + Seer.
        self.assertEqual(result, {'movie': {'603', '155'}})
        cls.assert_called_once_with('http://primary:8096', 'primary-token', 10, [])

    async def test_title_present_on_secondary_is_treated_as_owned(self):
        primary = _media_client({'movie': [{'tmdb_id': '603'}]})
        secondary = _media_client({'movie': [{'tmdb_id': '155'}], 'tv': [{'tmdb_id': '1399'}]})

        def client_factory(api_url, token, max_content, libraries):
            return primary if api_url == 'http://primary:8096' else secondary

        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', side_effect=client_factory):
            result = await load_library_content(
                self._primary_env(**SECONDARY_ENV), _seer_client(),
            )

        # '155' and '1399' exist only on the secondary server: they are owned.
        self.assertEqual(result, {'movie': {'603', '155'}, 'tv': {'1399'}})
        secondary.close.assert_awaited_once()

    async def test_title_absent_everywhere_is_not_owned(self):
        primary = _media_client({'movie': [{'tmdb_id': '603'}]})
        secondary = _media_client({'movie': [{'tmdb_id': '155'}]})

        def client_factory(api_url, token, max_content, libraries):
            return primary if api_url == 'http://primary:8096' else secondary

        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', side_effect=client_factory):
            result = await load_library_content(
                self._primary_env(**SECONDARY_ENV), _seer_client(),
            )

        self.assertNotIn('27205', result.get('movie', set()))
        self.assertNotIn('27205', result.get('tv', set()))

    async def test_secondary_failure_is_fail_open(self):
        primary = _media_client({'movie': [{'tmdb_id': '603'}]})
        secondary = _media_client({})
        secondary.init_existing_content = AsyncMock(side_effect=RuntimeError('down'))

        def client_factory(api_url, token, max_content, libraries):
            return primary if api_url == 'http://primary:8096' else secondary

        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', side_effect=client_factory):
            result = await load_library_content(
                self._primary_env(**SECONDARY_ENV), _seer_client(available={'movie': {'155'}}),
            )

        # Primary + Seer still apply; the broken secondary changes nothing.
        self.assertEqual(result, {'movie': {'603', '155'}})

    async def test_snapshot_callers_still_get_the_secondary_server(self):
        secondary = _media_client({'movie': [{'tmdb_id': '155'}]})
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', return_value=secondary), \
                patch('api_service.services.library_content.load_media_server_content', AsyncMock()) as media_load:
            result = await load_library_content(
                self._primary_env(**SECONDARY_ENV), _seer_client(),
                media_server_content={'movie': {'603'}},
            )

        media_load.assert_not_awaited()
        self.assertEqual(result, {'movie': {'603', '155'}})

    async def test_skipped_when_exclude_downloaded_is_off(self):
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient') as cls:
            result = await load_library_content(
                self._primary_env(**SECONDARY_ENV), _seer_client(exclude_downloaded=False),
            )

        self.assertEqual(result, {})
        cls.assert_not_called()

    async def test_plex_secondary_merges_with_jellyfin_primary(self):
        primary = _media_client({'movie': [{'tmdb_id': '603'}]})
        secondary = _media_client({'tv': [{'tmdb_id': '1399'}]})
        with patch('api_service.services.jellyfin.jellyfin_client.JellyfinClient', return_value=primary), \
                patch('api_service.services.plex.plex_client.PlexClient', return_value=secondary):
            result = await load_library_content(
                self._primary_env(**{**SECONDARY_ENV, 'SECONDARY_SERVICE': 'plex'}), _seer_client(),
            )

        self.assertEqual(result, {'movie': {'603'}, 'tv': {'1399'}})


if __name__ == '__main__':
    unittest.main()
