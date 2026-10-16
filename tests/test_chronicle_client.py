# -*- coding: utf-8 -*-
"""The rating client reuses the Scrobbler's saved connection: it must read it fresh, tolerate the Scrobbler being absent, and never raise."""
import io
import json
import unittest
import urllib.error
from unittest import mock

import tests.kodi_stubs  # noqa: F401  (must come before any addon import)
import xbmcaddon

from lib import chronicle_client
from lib.chronicle_client import ChronicleClient


class _Resp:
    def __init__(self, body=b'', status=200):
        self._body, self.status = body, status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _scrobbler(url='http://chronicle:7979/', key='k'):
    addon = mock.MagicMock()
    addon.getSetting.side_effect = lambda k: {'chronicle_url': url, 'api_key': key}.get(k, '')
    return addon


class TestSettings(unittest.TestCase):
    def test_reads_url_normalised_and_key(self):
        with mock.patch.object(xbmcaddon, 'Addon', return_value=_scrobbler('chronicle:7979/')):
            self.assertEqual(ChronicleClient._settings(), ('http://chronicle:7979', 'k'))

    def test_scrobbler_not_installed_is_not_configured_and_does_not_raise(self):
        with mock.patch.object(xbmcaddon, 'Addon', side_effect=RuntimeError('unknown addon')):
            c = ChronicleClient()
            self.assertEqual(c._settings(), ('', ''))
            self.assertFalse(c.is_configured())
            self.assertIsNone(c.get_current_user())
            self.assertIsNone(c.get_current_rating({'title': 't'}))
            self.assertFalse(c.submit_rating({'title': 't', 'rating': 5}))

    def test_missing_key_or_url_is_not_configured(self):
        for url, key in (('', 'k'), ('http://x', ''), ('file:///etc/passwd', 'k')):
            with mock.patch.object(xbmcaddon, 'Addon', return_value=_scrobbler(url, key)):
                self.assertFalse(ChronicleClient().is_configured(), (url, key))

    def test_connection_is_read_fresh_on_every_call(self):
        addon = _scrobbler('http://a', 'k1')
        with mock.patch.object(xbmcaddon, 'Addon', return_value=addon):
            c = ChronicleClient()
            self.assertEqual(c._settings()[0], 'http://a')
            addon.getSetting.side_effect = lambda k: {'chronicle_url': 'http://b', 'api_key': 'k2'}.get(k, '')
            self.assertEqual(c._settings(), ('http://b', 'k2'))


class TestRequests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(xbmcaddon, 'Addon', return_value=_scrobbler())
        p.start()
        self.addCleanup(p.stop)

    def _urlopen(self, resp=None, exc=None):
        calls = []

        def fake(req, timeout=None):
            calls.append((req, timeout))
            if exc:
                raise exc
            return resp
        return mock.patch.object(chronicle_client.urllib.request, 'urlopen', side_effect=fake), calls

    def test_submit_rating_sends_key_agent_and_body(self):
        patch, calls = self._urlopen(_Resp(status=204))
        with patch:
            self.assertTrue(ChronicleClient().submit_rating({'title': 'T', 'rating': 7}))
        req = calls[0][0]
        self.assertEqual(req.full_url, 'http://chronicle:7979/api/v1/scrobble/rating')
        self.assertEqual(req.get_method(), 'POST')
        self.assertEqual(req.get_header('X-api-key'), 'k')
        self.assertEqual(req.get_header('User-agent'), 'Kodi/Chronicle-Rating/1.0')
        self.assertEqual(json.loads(req.data), {'title': 'T', 'rating': 7})

    def test_submit_rating_failure_modes_return_false(self):
        errors = [
            urllib.error.HTTPError('u', 401, 'Unauthorized', {}, io.BytesIO(b'nope')),
            urllib.error.URLError('down'),
            TimeoutError('slow'),
            ValueError('weird'),
        ]
        for exc in errors:
            patch, _ = self._urlopen(exc=exc)
            with patch:
                self.assertFalse(ChronicleClient().submit_rating({'title': 'T', 'rating': 7}), exc)

    def test_submit_rating_unexpected_status_is_false(self):
        patch, _ = self._urlopen(_Resp(status=202))
        with patch:
            self.assertFalse(ChronicleClient().submit_rating({'title': 'T', 'rating': 7}))

    def test_get_current_rating_returns_int(self):
        patch, calls = self._urlopen(_Resp(json.dumps({'data': {'rating': 8}}).encode()))
        with patch:
            self.assertEqual(ChronicleClient().get_current_rating({'title': 'T'}), 8)
        self.assertEqual(calls[0][0].full_url, 'http://chronicle:7979/api/v1/scrobble/rating/lookup')
        self.assertEqual(calls[0][1], 5)

    def test_get_current_rating_non_int_or_missing_is_none(self):
        for body in ({'data': None}, {'data': {}}, {'data': {'rating': 'x'}}, {'data': {'rating': True}}):
            patch, _ = self._urlopen(_Resp(json.dumps(body).encode()))
            with patch:
                self.assertIsNone(ChronicleClient().get_current_rating({'title': 'T'}), body)

    def test_get_current_rating_network_error_is_none(self):
        patch, _ = self._urlopen(exc=urllib.error.URLError('down'))
        with patch:
            self.assertIsNone(ChronicleClient().get_current_rating({'title': 'T'}))

    def test_get_current_user(self):
        patch, calls = self._urlopen(_Resp(json.dumps({'data': {'username': 'u', 'displayName': 'U'}}).encode()))
        with patch:
            self.assertEqual(ChronicleClient().get_current_user()['displayName'], 'U')
        self.assertEqual(calls[0][0].get_method(), 'GET')

    def test_get_current_user_failure_is_none(self):
        patch, _ = self._urlopen(exc=urllib.error.URLError('down'))
        with patch:
            self.assertIsNone(ChronicleClient().get_current_user())


if __name__ == '__main__':
    unittest.main()
