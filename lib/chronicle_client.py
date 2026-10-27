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
import urllib.request
import urllib.error

import xbmcaddon

from lib import connection_health
from lib.http_core import api_headers, call_with_timeout, normalize_base_url, user_agent
from lib.logger import Logger

log = Logger('client')

_USER_AGENT = user_agent('script.chronicle.rating')
_SCROBBLER_ADDON_ID = 'service.chronicle.scrobbler'


class ChronicleClient:
    """Talks to Chronicle's /api/v1/scrobble/rating endpoint using the Scrobbler's
    already-saved connection, read fresh on every call (not cached at construction)
    so a settings change or a fresh Connect on the Scrobbler is picked up immediately
    without this addon needing to be restarted."""

    @staticmethod
    def _settings():
        """The Scrobbler's (url, api key), or ('', '') when the Scrobbler is not installed -- xbmcaddon.Addon(id) raises
        RuntimeError for an unknown id, which used to crash the rating prompt and the menu on a device without it."""
        try:
            scrobbler = xbmcaddon.Addon(_SCROBBLER_ADDON_ID)
        except RuntimeError:
            return '', ''
        return normalize_base_url(scrobbler.getSetting('chronicle_url')), scrobbler.getSetting('api_key')

    def is_configured(self) -> bool:
        """True when the scrobbler's connection is usable; otherwise tells the user (a warning) that nothing can be rated."""
        base_url, api_key = self._settings()
        return health.not_configured(base_url, api_key)

    def _request(self, path, payload=None):
        base_url, api_key = self._settings()
        body = json.dumps(payload).encode('utf-8') if payload is not None else None
        return urllib.request.Request(
            base_url + path, data=body, headers=api_headers(api_key, _USER_AGENT),
            method='POST' if payload is not None else 'GET')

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
        if not self.is_configured():
            return None
        req = self._request('/api/v1/users/me')

        def _do():
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode('utf-8')).get('data')

        try:
            return call_with_timeout(_do, 5)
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
        if not self.is_configured():
            return None
        req = self._request('/api/v1/scrobble/rating/lookup', payload)

        def _do():
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode('utf-8')).get('data')

        try:
            data = call_with_timeout(_do, 5)
            if not data:
                return None
            rating = data.get('rating')
            return rating if isinstance(rating, int) and not isinstance(rating, bool) else None
        except Exception as exc:
            log.warning('get_current_rating() failed: {0}'.format(exc))
            return None

    def submit_rating(self, payload: dict) -> bool:
        """POST /api/v1/scrobble/rating

        payload keys match Chronicle.API's RateRequestDto:
            mediaItemId  (int, optional)
            rating       (int, 1-10, or 0 to remove the rating; required)
            title        (str, optional -- required when mediaItemId absent)
            year         (int, optional)
            mediaType    (str, optional)
            externalIds  (dict, optional)

        Returns True on success (HTTP 2xx), False otherwise -- every failure is
        logged and swallowed, same as Chronicle_Scrobbler's own client, since a
        failed rating submission has no useful recovery the user can act on beyond
        "try rating it again later."
        """
        if not self.is_configured():
            log.warning('Chronicle Scrobbler is not connected — rating skipped')
            return False
        req = self._request('/api/v1/scrobble/rating', payload)

        def _do():
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status

        try:
            status = call_with_timeout(_do, 10)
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


# Watches every request this add-on makes and warns when the scrobbler connection it borrows is missing or rejected. Defined after the
# class because the address it reports is the scrobbler's, read through the class's own accessor.
health = connection_health.install(xbmcaddon.Addon(), log, base_url_getter=lambda: ChronicleClient._settings()[0])
