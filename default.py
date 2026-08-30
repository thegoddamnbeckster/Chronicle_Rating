# -*- coding: utf-8 -*-
"""script.chronicle.rating — Script entry point.

Shown when the user opens the addon from the Kodi add-on browser. This
addon has nothing of its own to configure or connect -- it reuses whatever
Chronicle_Scrobbler already has connected (see lib/chronicle_client.py) -- so
opening it just explains that, and offers a shortcut into this addon's own
one real setting (the automatic-prompt toggle) or into the Scrobbler's
settings if it isn't connected yet.

Also handles action=rate (media_type, dbid params), invoked via RunScript
from the separate context.chronicle.rate addon's "Rate on Chronicle"
context-menu item -- see that addon's addon.py for the delegation and its
addon.xml for why the context-menu registration has to live in a separate
addon rather than as an extension declared here.

_get_kodi_item_payload() resolves a Kodi library DBID to this addon's rating
payload shape via fresh VideoLibrary JSON-RPC lookups (GetMovieDetails /
GetEpisodeDetails+GetTVShowDetails), mirroring script.simkl.scrobbler's own
_get_kodi_item_info() exactly -- DBID + a JSON-RPC round-trip is reliable in
every Kodi view, unlike reading ListItem.* infolabels directly (the old
context.py approach), where per-episode UniqueIDs in particular are often
just empty depending on view/context.
"""

import sys
import json

import xbmc
import xbmcaddon
import xbmcgui

from lib.logger import Logger
from lib.chronicle_client import ChronicleClient

ADDON = xbmcaddon.Addon()
log   = Logger('default')


def _parse_argv_params():
    """RunScript(script.chronicle.rating,action=rate,media_type=movie,dbid=123)
    hands each key=value pair to this script as its own sys.argv entry
    (argv[0] is the addon id, not a param) -- not a single querystring like
    xbmc.python.script gets when launched from the add-on browser."""
    params = {}
    for arg in sys.argv[1:]:
        if '=' in arg:
            key, _, value = arg.partition('=')
            params[key] = value
    return params


def _get_kodi_item_payload(media_type, dbid):
    """DBID-based JSON-RPC lookup -> this addon's rate_flow payload shape
    (see context.py's now-removed _build_payload() / rate_flow.prompt_and_
    submit() for the shape every caller must produce: title, displayTitle,
    mediaType, externalIds, plus year for movies or season/episode for
    episodes)."""
    try:
        dbid = int(dbid)
    except (ValueError, TypeError):
        log.error('Invalid DBID: {0}'.format(dbid))
        return None

    if media_type == 'movie':
        request = json.dumps({
            'jsonrpc': '2.0', 'id': 1,
            'method': 'VideoLibrary.GetMovieDetails',
            'params': {
                'movieid': dbid,
                'properties': ['title', 'year', 'imdbnumber', 'uniqueid'],
            },
        })
        response = json.loads(xbmc.executeJSONRPC(request))
        details = response.get('result', {}).get('moviedetails')
        if not details:
            log.warning('GetMovieDetails returned no result for DBID {0}'.format(dbid))
            return None

        external_ids = {}
        uniqueid = details.get('uniqueid', {}) or {}
        if uniqueid.get('imdb'):
            external_ids['imdb'] = uniqueid['imdb']
        if uniqueid.get('tmdb'):
            external_ids['tmdb'] = str(uniqueid['tmdb'])
        imdbnumber = details.get('imdbnumber', '') or ''
        if imdbnumber.startswith('tt') and 'imdb' not in external_ids:
            external_ids['imdb'] = imdbnumber

        title = details.get('title', '') or ''
        return {
            'title':        title,
            'displayTitle': title,
            'mediaType':    'movie',
            'externalIds':  external_ids,
            'year':         details.get('year'),
            # See rate_flow.py's own doc: lets a successful submission also push
            # the rating straight back into this device's own Kodi library.
            'dbId':         dbid,
        }

    if media_type == 'episode':
        request = json.dumps({
            'jsonrpc': '2.0', 'id': 1,
            'method': 'VideoLibrary.GetEpisodeDetails',
            'params': {
                'episodeid': dbid,
                'properties': ['title', 'showtitle', 'season', 'episode',
                                'uniqueid', 'tvshowid'],
            },
        })
        response = json.loads(xbmc.executeJSONRPC(request))
        details = response.get('result', {}).get('episodedetails')
        if not details:
            log.warning('GetEpisodeDetails returned no result for DBID {0}'.format(dbid))
            return None

        show_title = details.get('showtitle', '') or ''
        season     = details.get('season')
        episode    = details.get('episode')

        # Show-level external ids, not the episode's own uniqueid -- Chronicle
        # only ever rates at the show/movie level for external-ID matching
        # purposes (mirrors script.simkl.scrobbler's own GetTVShowDetails
        # follow-up call for the same reason).
        external_ids = {}
        tvshowid = details.get('tvshowid')
        if tvshowid:
            show_request = json.dumps({
                'jsonrpc': '2.0', 'id': 1,
                'method': 'VideoLibrary.GetTVShowDetails',
                'params': {
                    'tvshowid': tvshowid,
                    'properties': ['imdbnumber', 'uniqueid'],
                },
            })
            show_response = json.loads(xbmc.executeJSONRPC(show_request))
            show_details = show_response.get('result', {}).get('tvshowdetails', {}) or {}
            show_uniqueid = show_details.get('uniqueid', {}) or {}
            if show_uniqueid.get('imdb'):
                external_ids['imdb'] = show_uniqueid['imdb']
            if show_uniqueid.get('tvdb'):
                external_ids['tvdb'] = str(show_uniqueid['tvdb'])
            if show_uniqueid.get('tmdb'):
                external_ids['tmdb'] = str(show_uniqueid['tmdb'])
            imdbnumber = show_details.get('imdbnumber', '') or ''
            if imdbnumber.startswith('tt') and 'imdb' not in external_ids:
                external_ids['imdb'] = imdbnumber
            elif imdbnumber.isdigit() and 'tvdb' not in external_ids:
                external_ids['tvdb'] = imdbnumber

        display = '{0} S{1:02d}E{2:02d}'.format(show_title, season or 0, episode or 0) \
            if show_title else (details.get('title', '') or '')
        return {
            'title':        show_title or (details.get('title', '') or ''),
            'displayTitle': display,
            # 'episode', not 'tv_episode' -- must match Chronicle_Scrobbler's own
            # MediaInfo.media_type exactly. See context.py's old docstring
            # (now removed) for the full explanation of why this mismatch
            # silently broke title-fallback matching.
            'mediaType':    'episode',
            'season':       season,
            'episode':      episode,
            'externalIds':  external_ids,
            # See rate_flow.py's own doc: lets a successful submission also push
            # the rating straight back into this device's own Kodi library.
            'dbId':         dbid,
        }

    log.warning("Unhandled media_type '{0}'".format(media_type))
    return None


def handle_rate_action(media_type, dbid):
    from lib import rate_flow

    payload = _get_kodi_item_payload(media_type, dbid)
    if payload is None or not payload.get('title'):
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),   # "Chronicle Rating"
            ADDON.getLocalizedString(32007),   # "Can't rate this item."
            xbmcgui.NOTIFICATION_WARNING,
            4000,
        )
        return
    rate_flow.prompt_and_submit(payload)


def show_menu():
    """Per-user request (2026-08-28): say WHO this addon is connected as
    (via the Scrobbler's reused connection), not just that it's connected --
    shown BEFORE anything else, same as the Scraper/Scrobbler addons' own
    menu headings now do. Falls back to the generic "Connected via Chronicle
    Scrobbler" message (32008) when the identity lookup fails (network
    error, revoked key) -- the Scrobbler's own connection state is what
    actually matters here, and this addon has no Connect flow of its own to
    fall back to regardless.
    """
    client = ChronicleClient()
    if client.is_configured():
        user = client.get_current_user()
        name = user.get('displayName') or user.get('username') if user else None
        xbmcgui.Dialog().ok(
            ADDON.getLocalizedString(32000),   # "Chronicle Rating"
            ADDON.getLocalizedString(32012).format(name) if name
            else ADDON.getLocalizedString(32008),   # "Connected via Chronicle Scrobbler..."
        )
        ADDON.openSettings()
    else:
        xbmcgui.Dialog().ok(
            ADDON.getLocalizedString(32000),
            ADDON.getLocalizedString(32003),   # "Chronicle Scrobbler is not connected..."
        )


if __name__ == '__main__':
    params = _parse_argv_params()
    if params.get('action') == 'rate':
        handle_rate_action(params.get('media_type'), params.get('dbid'))
    else:
        show_menu()
