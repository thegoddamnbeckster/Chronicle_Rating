# -*- coding: utf-8 -*-
"""script.chronicle.rating — Script entry point.

Shown when the user opens the addon from the Kodi add-on browser. This
addon has nothing of its own to configure or connect -- it reuses whatever
Chronicle_Scrobbler already has connected (see lib/chronicle_client.py) -- so
opening it just explains that, and offers a shortcut into this addon's own
one real setting (the automatic-prompt toggle) or into the Scrobbler's
settings if it isn't connected yet.
"""

import xbmcaddon
import xbmcgui

from lib.logger import Logger
from lib.chronicle_client import ChronicleClient

ADDON = xbmcaddon.Addon()
log   = Logger('default')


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
    show_menu()
