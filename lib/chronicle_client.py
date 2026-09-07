# -*- coding: utf-8 -*-
"""HTTP client for Chronicle's rating endpoint.

Deliberately has no Connect/QR flow and no chronicle_url/api_key settings of
its own -- this addon reuses whatever Chronicle_Scrobbler (service.chronicle.
scrobbler) already has connected, via Kodi's cross-addon settings access.
That was an explicit design choice, not a shortcut: this add-on only ever
prompts for a rating right after Chronicle_Scrobbler's own signal file says a
session was watched, so there is no scenario where this addon needs to work
without the Scrobbler also being installed and connected -- unlike the TV
scraper, which very much can run standalone.
"""

import json
import threading
import urllib.request
import urllib.error

import xbmcaddon

from lib.logger import Logger

log = Logger('client')

_USER_AGENT = 'Kodi/Chronicle-Rating/1.0'
_SCROBBLER_ADDON_ID = 'service.chronicle.scrobbler'

# Same DNS-hang backstop as Chronicle_Scraper's client -- urlopen(timeout=N) only
# bounds the socket once it exists; the DNS lookup before that isn't covered by any
# timeout on any platform.
_WATCHDOG_GRACE_SECONDS = 5


def _call_with_timeout(fn, timeout):
    result = {}

    def _target():
        try:
            result['value'] = fn()
        except BaseException as exc:
            result['error'] = exc

    t = threading.Thread(target=_target, daemon=True)
    t.start()
    t.join(timeout + _WATCHDOG_GRACE_SECONDS)
    if t.is_alive():
        raise TimeoutError('no response within {0}s (DNS/network hang)'.format(
            timeout + _WATCHDOG_GRACE_SECONDS))
    if 'error' in result:
        raise result['error']
    return result.get('value')


class ChronicleClient:
    """Talks to Chronicle's /api/v1/scrobble/rating endpoint using the Scrobbler's
    already-saved connection, read fresh on every call (not cached at construction)
    so a settings change or a fresh Connect on the Scrobbler is picked up immediately
    without this addon needing to be restarted."""

    @staticmethod
    def _settings():
        scrobbler = xbmcaddon.Addon(_SCROBBLER_ADDON_ID)
        return (
            scrobbler.getSetting('chronicle_url').rstrip('/'),
            scrobbler.getSetting('api_key'),
        )

    def is_configured(self) -> bool:
        base_url, api_key = self._settings()
        return bool(base_url) and bool(api_key)

    def get_current_user(self):
        """GET /api/v1/users/me -- the identity behind the Scrobbler's API key,
        via the same reused cross-addon connection everything else in this
        client uses. Accepts the same X-Api-Key auth as the rating endpoint
        (Chronicle's default authorization policy takes either a JWT or an
        API key -- see Chronicle.API's Program.cs).

        Used only for default.py's "Connected via Chronicle Scrobbler" status
        message -- never anything rating-related. Short 5s timeout, same
        reasoning as Chronicle_Scraper/Chronicle_Scrobbler's own copy of this
        method: this can run when the addon's menu opens and must not make
        that feel stuck.

        Returns {'username', 'displayName', ...} dict, or None on any
        failure (not configured, network error, revoked key)."""
        base_url, api_key = self._settings()
        if not base_url or not api_key:
            return None

        url = '{0}/api/v1/users/me'.format(base_url)
        req = urllib.request.Request(
            url, headers={'Content-Type': 'application/json',
                           'X-Api-Key':    api_key,
                           'User-Agent':   _USER_AGENT},
            method='GET',
        )

        def _do():
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read().decode('utf-8'))
                return body.get('data')

        try:
            return _call_with_timeout(_do, 5)
        except Exception as exc:
            log.warning('get_current_user() failed: {0}'.format(exc))
            return None

    def get_current_rating(self, payload: dict):
        """POST /api/v1/scrobble/rating/lookup -- read-only counterpart to submit_rating,
        used to pre-fill the star dialog with whatever rating is already on file (per-user
        request, 2026-09-04: "just like the simkl rating tool"). payload is the same
        identifying subset submit_rating takes, minus 'rating' itself.

        Returns the current 1-10 rating (int), or None for "not configured", "item
        couldn't be resolved", "never rated", or any network/parse failure -- callers
        can't tell those apart and don't need to: None just means the dialog opens with
        no stars pre-selected, same as before this method existed. Never raises.
        """
        base_url, api_key = self._settings()
        if not base_url or not api_key:
            return None

        url = '{0}/api/v1/scrobble/rating/lookup'.format(base_url)
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(
            url, data=data,
            headers={'Content-Type': 'application/json',
                     'X-Api-Key':    api_key,
                     'User-Agent':   _USER_AGENT},
            method='POST',
        )

        def _do():
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read().decode('utf-8'))
                return body.get('data')

        try:
            data = _call_with_timeout(_do, 5)
            if not data:
                return None
            rating = data.get('rating')
            return rating if isinstance(rating, int) else None
        except Exception as exc:
            log.warning('get_current_rating() failed: {0}'.format(exc))
            return None

    def submit_rating(self, payload: dict) -> bool:
        """POST /api/v1/scrobble/rating

        payload keys match Chronicle.API's RateRequestDto:
            mediaItemId  (int, optional)
            rating       (int, 1-10, required)
            title        (str, optional -- required when mediaItemId absent)
            year         (int, optional)
            mediaType    (str, optional)
            externalIds  (dict, optional)

        Returns True on success (HTTP 2xx), False otherwise -- every failure is
        logged and swallowed, same as Chronicle_Scrobbler's own client, since a
        failed rating submission has no useful recovery the user can act on beyond
        "try rating it again later."
        """
        base_url, api_key = self._settings()
        if not base_url or not api_key:
            log.warning('Chronicle Scrobbler is not connected — rating skipped')
            return False

        url = '{0}/api/v1/scrobble/rating'.format(base_url)
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(
            url, data=data,
            headers={'Content-Type': 'application/json',
                     'X-Api-Key':    api_key,
                     'User-Agent':   _USER_AGENT},
            method='POST',
        )

        def _do():
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status

        try:
            status = _call_with_timeout(_do, 10)
            if status in (200, 201, 204):
                log.info('Rating submitted: {0!r} -> {1}'.format(payload.get('title'), payload.get('rating')))
                return True
            log.warning('Rating submit: unexpected HTTP {0}'.format(status))
            return False
        except urllib.error.HTTPError as exc:
            detail = ''
            try:
                detail = exc.read().decode('utf-8', errors='replace').strip()[:200]
            except Exception:
                pass
            log.error('Rating submit failed: HTTP {0} {1} — {2}'.format(
                       exc.code, exc.reason, detail or '(no body)'))
            return False
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            log.error('Rating submit failed: Chronicle not reachable ({0})'.format(exc))
            return False
        except Exception as exc:
            log.error('Rating submit failed: unexpected error: {0}'.format(exc))
            return False
