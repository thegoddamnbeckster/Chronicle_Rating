# -*- coding: utf-8 -*-
"""script.chronicle.rating — context-menu entry point.

Invoked by Kodi's kodi.context.item extension (see addon.xml) when the user
picks "Rate on Chronicle" from a movie or episode's context menu in the video
library. Deliberately a separate file from default.py: Kodi gives a context
item and the addon-browser launch (xbmc.python.script) no distinguishing
marker in sys.argv, so there's no reliable way to tell them apart from inside
one shared script -- two entry points, one per extension point, is what real
addons (and Team Kodi's own bundled ones) do instead.

Reads the currently-focused ListItem's own infolabels rather than anything
passed on argv -- kodi.context.item invokes the library script directly with
no querystring, the same way the video library's own focused item is always
read via xbmc.getInfoLabel('ListItem.*') by any context script.
"""

import xbmc
import xbmcaddon
import xbmcgui

from lib.logger import Logger
from lib import rate_flow

ADDON = xbmcaddon.Addon()
log   = Logger('context')


def _info(label: str) -> str:
    return xbmc.getInfoLabel('ListItem.{0}'.format(label)) or ''


def _build_payload():
    dbtype = _info('DBTYPE')
    external_ids = {}
    for source in ('imdb', 'tmdb', 'tvdb'):
        val = _info('UniqueID({0})'.format(source))
        if val:
            external_ids[source] = val

    if dbtype == 'movie':
        title = _info('Title') or _info('Label')
        year  = _info('Year')
        return {
            'title':        title,
            'displayTitle': title,
            'mediaType':    'movie',
            'externalIds':  external_ids,
            'year':         int(year) if year.isdigit() else None,
        }

    if dbtype == 'episode':
        show_title = _info('TVShowTitle')
        season     = _info('Season')
        episode    = _info('Episode')
        display = '{0} S{1:02d}E{2:02d}'.format(
            show_title, int(season or 0), int(episode or 0)) if show_title else _info('Title')
        return {
            'title':        show_title or _info('Title'),
            'displayTitle': display,
            # 'episode', not 'tv_episode' -- must match Chronicle_Scrobbler's own
            # MediaInfo.media_type exactly (lib/media_info.py), since Chronicle's
            # TryFindMediaItemAsync falls back to a title+year+mediaType match
            # whenever an episode has no matching external ID tagged in Kodi's
            # library (common -- per-episode UniqueIDs aren't always set). A
            # mismatched mediaType here made that fallback silently fail to
            # resolve the item for exactly the episodes the ID-based match
            # couldn't already handle, while the automatic post-playback path
            # (which always sends the correct 'episode') worked fine -- the two
            # rating entry points must send identical values for the same field.
            'mediaType':    'episode',
            'season':       int(season) if season.isdigit() else None,
            'episode':      int(episode) if episode.isdigit() else None,
            'externalIds':  external_ids,
        }

    return None


def run():
    payload = _build_payload()
    if payload is None or not payload.get('title'):
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),   # "Chronicle Rating"
            ADDON.getLocalizedString(32007),   # "Can't rate this item."
            xbmcgui.NOTIFICATION_WARNING,
            4000,
        )
        return
    rate_flow.prompt_and_submit(payload)


if __name__ == '__main__':
    run()
