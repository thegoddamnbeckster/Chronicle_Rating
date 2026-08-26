# -*- coding: utf-8 -*-
"""Shared "show the rating prompt, submit the choice" flow -- used identically
by service.py's automatic post-playback prompt and default.py's manual
"Rate on Chronicle" context-menu action, so the two entry points can never
drift into two different rating UIs or two different submission payloads.
"""

import xbmcaddon
import xbmcgui

from lib.chronicle_client import ChronicleClient
from lib.logger import Logger

ADDON = xbmcaddon.Addon()
log   = Logger('rate_flow')

_RATING_OPTIONS = [str(n) for n in range(10, 0, -1)]  # "10".."1" -- best first


def prompt_and_submit(payload: dict) -> bool:
    """payload carries whatever RateRequestDto needs minus 'rating' (mediaItemId,
    title, year, mediaType, externalIds) plus a 'displayTitle' used only for the
    dialog heading. Shows a select-style 10..1 + Skip prompt (matching SIMKL's own
    scrobbler add-on's rating flow), submits on a real choice, does nothing on
    Skip/cancel. Returns True only when a rating was actually submitted
    successfully -- callers that manage a queue (service.py) use this to decide
    whether to log a failure and re-offer the item later.
    """
    client = ChronicleClient()
    if not client.is_configured():
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),   # "Chronicle Rating"
            ADDON.getLocalizedString(32003),   # "Chronicle Scrobbler is not connected..."
            xbmcgui.NOTIFICATION_WARNING,
            5000,
        )
        return False

    display_title = payload.get('displayTitle') or payload.get('title') or ''
    heading = ADDON.getLocalizedString(32001).format(display_title)  # "Rate {0}"
    options = _RATING_OPTIONS + [ADDON.getLocalizedString(32002)]    # + "Skip"

    choice = xbmcgui.Dialog().select(heading, options)
    if choice < 0 or choice == len(options) - 1:
        log.info('Rating skipped for {0!r}'.format(display_title))
        return False

    rating = int(_RATING_OPTIONS[choice])
    submit_payload = {k: v for k, v in payload.items() if k != 'displayTitle'}
    submit_payload['rating'] = rating

    ok = client.submit_rating(submit_payload)
    if not ok:
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),
            ADDON.getLocalizedString(32005),   # "Couldn't submit rating..."
            xbmcgui.NOTIFICATION_ERROR,
            5000,
        )
    return ok
