# -*- coding: utf-8 -*-
"""rate_flow: the star dialog's interaction rules, the local-Kodi push and the prompt/submit orchestration."""
import json
import unittest
from unittest import mock

import tests.kodi_stubs as stubs
import xbmc

from lib import rate_flow

_RealDialog = rate_flow.RatingDialog


def _dialog(**kw):
    d = rate_flow.RatingDialog(**kw)
    d.display_title = kw.get('display_title', 'T')
    return d


def _visible(d):
    """Which gold stars are currently shown (control 301..310 setVisible(True) as the last call)."""
    return [i for i in range(1, 11) if d.getControl(300 + i).setVisible.call_args and d.getControl(300 + i).setVisible.call_args[0][0]]


class TestRatingDialog(unittest.TestCase):
    def test_initial_rating_only_accepts_ints(self):
        self.assertEqual(_dialog(current_rating=7).selected_rating, 7)
        self.assertIsNone(_dialog(current_rating='7').selected_rating)
        self.assertIsNone(_dialog().selected_rating)

    def test_click_selects_and_highlights_up_to_the_star(self):
        d = _dialog()
        d.onClick(4)
        self.assertEqual(d.selected_rating, 4)
        self.assertEqual(_visible(d), [1, 2, 3, 4])

    def test_clicking_the_selected_star_again_deselects(self):
        d = _dialog(current_rating=4)
        d.onClick(4)
        self.assertIsNone(d.selected_rating)
        self.assertEqual(_visible(d), [])

    def test_submit_promotes_a_dpad_focused_star(self):
        d = _dialog()
        d.onFocus(6)
        d.onClick(9010)
        self.assertTrue(d.submitted)
        self.assertEqual(d.selected_rating, 6)
        self.assertTrue(d.closed)

    def test_submit_without_any_choice_warns_and_stays_open(self):
        d = _dialog()
        with mock.patch.object(rate_flow.xbmcgui, 'Dialog') as dialog_cls:
            d.onClick(9010)
        self.assertFalse(d.submitted)
        self.assertFalse(d.closed)
        dialog_cls.return_value.notification.assert_called_once()

    def test_cancel_closes_without_submitting(self):
        d = _dialog(current_rating=5)
        d.onClick(9000)
        self.assertFalse(d.submitted)
        self.assertTrue(d.closed)

    def test_focus_leaving_the_stars_restores_the_real_selection(self):
        d = _dialog(current_rating=3)
        d.onFocus(8)
        self.assertEqual(_visible(d), list(range(1, 9)))
        d.onFocus(9010)
        self.assertEqual(_visible(d), [1, 2, 3])

    def test_init_hides_all_gold_stars_then_shows_current_rating(self):
        d = _dialog(current_rating=2, display_title='X')
        d.onInit()
        self.assertEqual(_visible(d), [1, 2])

    def test_init_swallows_control_errors(self):
        d = _dialog()
        d.getControl = mock.Mock(side_effect=RuntimeError('no control'))
        d.onInit()  # must not raise


class TestPushRating(unittest.TestCase):
    def setUp(self):
        xbmc.executeJSONRPC.reset_mock()
        xbmc.executeJSONRPC.side_effect = None
        xbmc.executeJSONRPC.return_value = '{"result": "OK"}'

    def test_movie_and_episode_use_their_own_method_and_key(self):
        rate_flow._push_rating_to_local_kodi({'dbId': 5, 'mediaType': 'movie'}, 9)
        rate_flow._push_rating_to_local_kodi({'dbId': 6, 'mediaType': 'episode'}, 4)
        sent = [json.loads(c[0][0]) for c in xbmc.executeJSONRPC.call_args_list]
        self.assertEqual(sent[0]['method'], 'VideoLibrary.SetMovieDetails')
        self.assertEqual(sent[0]['params'], {'movieid': 5, 'userrating': 9})
        self.assertEqual(sent[1]['method'], 'VideoLibrary.SetEpisodeDetails')
        self.assertEqual(sent[1]['params'], {'episodeid': 6, 'userrating': 4})

    def test_nothing_sent_without_a_usable_library_id_or_type(self):
        for payload in ({}, {'dbId': -1, 'mediaType': 'movie'}, {'dbId': 'x', 'mediaType': 'movie'},
                        {'dbId': 3, 'mediaType': 'music'}, {'dbId': 3}):
            rate_flow._push_rating_to_local_kodi(payload, 5)
        xbmc.executeJSONRPC.assert_not_called()

    def test_rpc_error_or_exception_is_swallowed(self):
        xbmc.executeJSONRPC.return_value = '{"error": {"message": "bad"}}'
        rate_flow._push_rating_to_local_kodi({'dbId': 5, 'mediaType': 'movie'}, 9)
        xbmc.executeJSONRPC.side_effect = RuntimeError('boom')
        rate_flow._push_rating_to_local_kodi({'dbId': 5, 'mediaType': 'movie'}, 9)


class TestPromptAndSubmit(unittest.TestCase):
    PAYLOAD = {'title': 'Movie', 'displayTitle': 'Movie (2020)', 'mediaType': 'movie', 'year': 2020,
               'externalIds': {'imdb': 'tt1'}, 'dbId': 12, 'writtenAt': 123}

    def setUp(self):
        self.client = mock.MagicMock()
        self.client.is_configured.return_value = True
        self.client.get_current_rating.return_value = 6
        self.client.submit_rating.return_value = True
        for target, new in (('ChronicleClient', mock.Mock(return_value=self.client)),
                            ('_push_rating_to_local_kodi', mock.Mock())):
            p = mock.patch.object(rate_flow, target, new)
            p.start()
            self.addCleanup(p.stop)
        self.push = rate_flow._push_rating_to_local_kodi

        # RatingDialog.__init__ calls super(RatingDialog, self), so the class itself must stay real; only the modal loop is faked.
        self.choice = None
        self.shown = {}
        outer = self

        def fake_modal(dialog):
            outer.shown['dialog'] = dialog
            outer.shown['initial'] = dialog.selected_rating
            if outer.choice is not None:
                dialog.selected_rating, dialog.submitted = outer.choice

        p = mock.patch.object(rate_flow.xbmcgui.WindowXMLDialog, 'doModal', fake_modal)
        p.start()
        self.addCleanup(p.stop)

    def _choose(self, rating, submit=True):
        self.choice = (rating, submit)

    def test_not_connected_notifies_and_does_nothing(self):
        self.client.is_configured.return_value = False
        with mock.patch.object(rate_flow.xbmcgui, 'Dialog') as d:
            self.assertFalse(rate_flow.prompt_and_submit(dict(self.PAYLOAD)))
        d.return_value.notification.assert_called_once()
        self.client.submit_rating.assert_not_called()

    def test_prefills_current_rating_from_a_lookup_without_client_only_fields(self):
        self._choose(None, submit=False)
        rate_flow.prompt_and_submit(dict(self.PAYLOAD))
        lookup = self.client.get_current_rating.call_args[0][0]
        self.assertNotIn('dbId', lookup)
        self.assertNotIn('displayTitle', lookup)
        self.assertNotIn('writtenAt', lookup)
        self.assertEqual(self.shown['initial'], 6)
        self.assertEqual(self.shown['dialog'].display_title, 'Movie (2020)')

    def test_deselecting_the_current_rating_and_submitting_removes_it(self):
        self.client.get_current_rating.return_value = 6
        self._choose(None)   # the stars were cleared and Submit pressed
        outer = self

        def fake_modal(dialog):
            outer.shown['dialog'] = dialog
            dialog.selected_rating = None
            dialog.onClick(9010)   # Submit with nothing selected, on an item that had a rating

        with mock.patch.object(rate_flow.xbmcgui.WindowXMLDialog, 'doModal', fake_modal),                 mock.patch.object(rate_flow.xbmcgui, 'Dialog'):
            self.assertTrue(rate_flow.prompt_and_submit(dict(self.PAYLOAD)))
        sent = self.client.submit_rating.call_args[0][0]
        self.assertEqual(sent['rating'], 0)
        self.push.assert_called_once()
        self.assertEqual(self.push.call_args[0][1], 0)

    def test_submitting_with_no_stars_on_an_unrated_item_still_asks_for_a_rating(self):
        self.client.get_current_rating.return_value = None
        outer = self

        def fake_modal(dialog):
            outer.shown['dialog'] = dialog
            dialog.onClick(9010)

        with mock.patch.object(rate_flow.xbmcgui.WindowXMLDialog, 'doModal', fake_modal),                 mock.patch.object(rate_flow.xbmcgui, 'Dialog'):
            self.assertFalse(rate_flow.prompt_and_submit(dict(self.PAYLOAD)))
        self.client.submit_rating.assert_not_called()

    def test_cancel_submits_nothing(self):
        self._choose(None, submit=False)
        self.assertFalse(rate_flow.prompt_and_submit(dict(self.PAYLOAD)))
        self.client.submit_rating.assert_not_called()

    def test_submit_sends_server_fields_only_and_pushes_locally(self):
        self._choose(8)
        with mock.patch.object(rate_flow.xbmcgui, 'Dialog'):
            self.assertTrue(rate_flow.prompt_and_submit(dict(self.PAYLOAD)))
        sent = self.client.submit_rating.call_args[0][0]
        self.assertEqual(sent, {'title': 'Movie', 'mediaType': 'movie', 'year': 2020,
                                'externalIds': {'imdb': 'tt1'}, 'rating': 8})
        self.push.assert_called_once()
        self.assertEqual(self.push.call_args[0][1], 8)
        self.assertEqual(self.push.call_args[0][0]['dbId'], 12)

    def test_failed_submission_returns_false_and_does_not_push(self):
        self._choose(8)
        self.client.submit_rating.return_value = False
        with mock.patch.object(rate_flow.xbmcgui, 'Dialog'):
            self.assertFalse(rate_flow.prompt_and_submit(dict(self.PAYLOAD)))
        self.push.assert_not_called()


if __name__ == '__main__':
    unittest.main()
