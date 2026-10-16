# -*- coding: utf-8 -*-
"""service.py: signal-file consumption, the stale rules, and the per-media-type prompt gates."""
import json
import time
import unittest
from unittest import mock

import tests.kodi_stubs as stubs

import service

_DIR = service._SIGNAL_DIR


def _put(name, payload):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    stubs._FAKE_FILES[_DIR + name] = raw


class _Monitor:
    def __init__(self, abort_on_wait=False):
        self.abort_on_wait = abort_on_wait
        self.waited = []

    def waitForAbort(self, seconds):
        self.waited.append(seconds)
        return self.abort_on_wait

    def abortRequested(self):
        return False


class TestService(unittest.TestCase):
    def setUp(self):
        stubs.reset_vfs()
        stubs._FAKE_DIRS.add(_DIR)
        self.addon = mock.MagicMock()
        self.addon.getSettingInt.return_value = 0
        self.addon.getSettingBool.return_value = True
        p = mock.patch.object(service, 'ADDON', self.addon)
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(service.rate_flow, 'prompt_and_submit')
        self.prompt = q.start()
        self.addCleanup(q.stop)

    def test_pending_lists_only_rating_json_sorted(self):
        for n in ('rating_b.json', 'rating_a.json', 'other.json', 'rating_c.tmp'):
            _put(n, {})
        self.assertEqual(service._pending_signal_files(), ['rating_a.json', 'rating_b.json'])

    def test_pending_without_directory_is_empty(self):
        stubs.reset_vfs()
        self.assertEqual(service._pending_signal_files(), [])

    def test_startup_flush_deletes_every_signal_without_prompting(self):
        _put('rating_1.json', {'title': 'x'})
        _put('rating_2.json', b'not json')
        service._flush_stale_startup_signals()
        self.assertEqual(service._pending_signal_files(), [])
        self.prompt.assert_not_called()

    def test_stale_rules(self):
        now_ms = time.time() * 1000
        self.addon.getSettingInt.return_value = 10
        self.assertTrue(service._is_stale({'writtenAt': now_ms - 11 * 60000}))
        self.assertFalse(service._is_stale({'writtenAt': now_ms - 9 * 60000}))
        self.assertFalse(service._is_stale({}))                       # missing: not stale
        self.assertFalse(service._is_stale({'writtenAt': 'x'}))       # malformed: not stale
        self.addon.getSettingInt.return_value = 0
        self.assertFalse(service._is_stale({'writtenAt': 1}))         # 0 disables the rule

    def test_consume_prompts_and_deletes_before_prompting(self):
        _put('rating_1.json', {'mediaType': 'movie', 'title': 'T'})
        seen = []
        self.prompt.side_effect = lambda p: seen.append(service._pending_signal_files())
        service._consume('rating_1.json', _Monitor())
        self.prompt.assert_called_once()
        self.assertEqual(seen, [[]])  # already gone when the dialog was up

    def test_consume_unreadable_signal_is_deleted_and_skipped(self):
        _put('rating_1.json', b'{broken')
        service._consume('rating_1.json', _Monitor())
        self.prompt.assert_not_called()
        self.assertEqual(service._pending_signal_files(), [])

    def test_consume_stale_signal_is_discarded(self):
        self.addon.getSettingInt.return_value = 1
        _put('rating_1.json', {'mediaType': 'movie', 'writtenAt': time.time() * 1000 - 5 * 60000})
        service._consume('rating_1.json', _Monitor())
        self.prompt.assert_not_called()

    def test_prompt_gate_is_per_media_type(self):
        self.addon.getSettingBool.side_effect = lambda sid: sid == 'rating_prompt_movies'
        _put('rating_1.json', {'mediaType': 'episode', 'title': 'E'})
        _put('rating_2.json', {'mediaType': 'movie', 'title': 'M'})
        service._consume('rating_1.json', _Monitor())
        self.prompt.assert_not_called()
        service._consume('rating_2.json', _Monitor())
        self.prompt.assert_called_once()

    def test_minimum_delay_waits_and_abort_skips_the_dialog(self):
        _put('rating_1.json', {'mediaType': 'movie', 'writtenAt': time.time() * 1000})
        m = _Monitor(abort_on_wait=True)
        service._consume('rating_1.json', m)
        self.assertEqual(len(m.waited), 1)
        self.assertTrue(0 < m.waited[0] <= service._MIN_PROMPT_DELAY_SECONDS)
        self.prompt.assert_not_called()

    def test_old_enough_signal_does_not_wait(self):
        _put('rating_1.json', {'mediaType': 'movie', 'writtenAt': time.time() * 1000 - 60000})
        m = _Monitor()
        service._consume('rating_1.json', m)
        self.assertEqual(m.waited, [])
        self.prompt.assert_called_once()


if __name__ == '__main__':
    unittest.main()


class TestRunLoop(unittest.TestCase):
    def setUp(self):
        stubs.reset_vfs()
        stubs._FAKE_DIRS.add(_DIR)
        self.addon = mock.MagicMock()
        self.addon.getSettingInt.return_value = 0
        self.addon.getSettingBool.return_value = True
        for obj, name, new in ((service, 'ADDON', self.addon), (service.rate_flow, 'prompt_and_submit', mock.Mock())):
            p = mock.patch.object(obj, name, new)
            p.start()
            self.addCleanup(p.stop)
        self.prompt = service.rate_flow.prompt_and_submit

    def _run(self, polls):
        remaining = [polls]

        class Monitor:
            def abortRequested(self_):
                return False

            def waitForAbort(self_, seconds):
                remaining[0] -= 1
                return remaining[0] <= 0
        with mock.patch.object(service.xbmc, 'Monitor', Monitor):
            service.run()

    def test_signals_left_over_from_before_the_service_started_are_discarded_not_prompted(self):
        _put('rating_1.json', {'mediaType': 'movie', 'title': 'Old'})
        self._run(polls=1)
        self.prompt.assert_not_called()
        self.assertEqual(service._pending_signal_files(), [])

    def test_a_signal_arriving_during_the_run_is_prompted(self):
        class Arrive(service.xbmc.Monitor):
            pass
        calls = {'n': 0}
        original = service._pending_signal_files

        def pending():
            calls['n'] += 1
            if calls['n'] == 2:       # first call is the startup flush; the loop's first poll finds a new signal
                _put('rating_2.json', {'mediaType': 'movie', 'title': 'New'})
            return original()
        with mock.patch.object(service, '_pending_signal_files', side_effect=pending):
            self._run(polls=1)
        self.prompt.assert_called_once()

    def test_a_poll_error_does_not_end_the_service(self):
        with mock.patch.object(service, '_pending_signal_files', side_effect=[[], RuntimeError('vfs down'), []]):
            self._run(polls=2)
