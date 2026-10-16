# -*- coding: utf-8 -*-
"""default.py: argument parsing, Kodi DBID -> rating payload resolution and the menu."""
import json
import unittest
from unittest import mock

import tests.kodi_stubs  # noqa: F401
import xbmc

import default


def _rpc(*responses):
    xbmc.executeJSONRPC.reset_mock()
    xbmc.executeJSONRPC.side_effect = [json.dumps(r) for r in responses]


class TestArgs(unittest.TestCase):
    def test_parses_key_value_pairs_and_keeps_equals_in_values(self):
        with mock.patch.object(default.sys, 'argv', ['default.py', 'action=rate', 'media_type=movie', 'x=a=b', 'junk']):
            self.assertEqual(default._parse_argv_params(), {'action': 'rate', 'media_type': 'movie', 'x': 'a=b'})


class TestMoviePayload(unittest.TestCase):
    def test_external_ids_from_uniqueid_with_imdbnumber_fallback(self):
        _rpc({'result': {'moviedetails': {'title': 'M', 'year': 1999, 'uniqueid': {'tmdb': 603}, 'imdbnumber': 'tt0133093'}}})
        p = default._get_kodi_item_payload('movie', '42')
        self.assertEqual(p['externalIds'], {'tmdb': '603', 'imdb': 'tt0133093'})
        self.assertEqual((p['title'], p['year'], p['dbId'], p['mediaType']), ('M', 1999, 42, 'movie'))

    def test_explicit_imdb_uniqueid_wins_over_imdbnumber(self):
        _rpc({'result': {'moviedetails': {'title': 'M', 'uniqueid': {'imdb': 'tt1'}, 'imdbnumber': 'tt2'}}})
        self.assertEqual(default._get_kodi_item_payload('movie', 1)['externalIds'], {'imdb': 'tt1'})

    def test_unknown_dbid_and_bad_dbid_give_none(self):
        _rpc({'result': {}})
        self.assertIsNone(default._get_kodi_item_payload('movie', 1))
        for bad in ('x', None):
            self.assertIsNone(default._get_kodi_item_payload('movie', bad))

    def test_unknown_media_type_gives_none(self):
        self.assertIsNone(default._get_kodi_item_payload('song', 1))


class TestEpisodePayload(unittest.TestCase):
    def test_uses_show_level_ids_and_display_title(self):
        _rpc({'result': {'episodedetails': {'title': 'Pilot', 'showtitle': 'Show', 'season': 1, 'episode': 2, 'tvshowid': 7}}},
             {'result': {'tvshowdetails': {'uniqueid': {'tvdb': 81189}, 'imdbnumber': 'tt0903747'}}})
        p = default._get_kodi_item_payload('episode', 9)
        self.assertEqual(p['title'], 'Show')
        self.assertEqual(p['displayTitle'], 'Show S01E02')
        self.assertEqual(p['mediaType'], 'episode')
        self.assertEqual((p['season'], p['episode'], p['dbId']), (1, 2, 9))
        self.assertEqual(p['externalIds'], {'tvdb': '81189', 'imdb': 'tt0903747'})

    def test_numeric_imdbnumber_is_the_tvdb_id(self):
        _rpc({'result': {'episodedetails': {'showtitle': 'S', 'season': 1, 'episode': 1, 'tvshowid': 7}}},
             {'result': {'tvshowdetails': {'imdbnumber': '12345'}}})
        self.assertEqual(default._get_kodi_item_payload('episode', 9)['externalIds'], {'tvdb': '12345'})

    def test_no_show_title_falls_back_to_the_episode_title(self):
        _rpc({'result': {'episodedetails': {'title': 'Loose', 'season': 1, 'episode': 1}}})
        p = default._get_kodi_item_payload('episode', 9)
        self.assertEqual((p['title'], p['displayTitle'], p['externalIds']), ('Loose', 'Loose', {}))

    def test_unknown_episode_gives_none(self):
        _rpc({'result': {}})
        self.assertIsNone(default._get_kodi_item_payload('episode', 9))


class TestActions(unittest.TestCase):
    def test_rate_action_with_unresolvable_item_notifies(self):
        with mock.patch.object(default, '_get_kodi_item_payload', return_value=None), \
                mock.patch.object(default.xbmcgui, 'Dialog') as dlg, \
                mock.patch('lib.rate_flow.prompt_and_submit') as submit:
            default.handle_rate_action('movie', 1)
        dlg.return_value.notification.assert_called_once()
        submit.assert_not_called()

    def test_rate_action_hands_the_payload_to_the_flow(self):
        payload = {'title': 'M', 'mediaType': 'movie'}
        with mock.patch.object(default, '_get_kodi_item_payload', return_value=payload), \
                mock.patch('lib.rate_flow.prompt_and_submit') as submit:
            default.handle_rate_action('movie', 1)
        submit.assert_called_once_with(payload)

    def test_menu_when_scrobbler_missing_explains_without_crashing(self):
        client = mock.MagicMock()
        client.is_configured.return_value = False
        with mock.patch.object(default, 'ChronicleClient', return_value=client), \
                mock.patch.object(default.xbmcgui, 'Dialog') as dlg:
            default.show_menu()
        dlg.return_value.ok.assert_called_once()

    def test_menu_names_the_connected_user_then_opens_settings(self):
        client = mock.MagicMock()
        client.is_configured.return_value = True
        client.get_current_user.return_value = {'displayName': 'Ada', 'username': 'ada'}
        with mock.patch.object(default, 'ChronicleClient', return_value=client), \
                mock.patch.object(default.xbmcgui, 'Dialog') as dlg, \
                mock.patch.object(default, 'ADDON') as addon:
            addon.getLocalizedString.side_effect = lambda i: '{0}' if i == 32012 else 's{0}'.format(i)
            default.show_menu()
        self.assertEqual(dlg.return_value.ok.call_args[0][1], 'Ada')
        addon.openSettings.assert_called_once()


if __name__ == '__main__':
    unittest.main()
