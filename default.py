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
    client = ChronicleClient()
    if client.is_configured():
        xbmcgui.Dialog().ok(
            ADDON.getLocalizedString(32000),   # "Chronicle Rating"
            ADDON.getLocalizedString(32008),   # "Connected via Chronicle Scrobbler..."
        )
        ADDON.openSettings()
    else:
        xbmcgui.Dialog().ok(
            ADDON.getLocalizedString(32000),
            ADDON.getLocalizedString(32003),   # "Chronicle Scrobbler is not connected..."
        )


if __name__ == '__main__':
    show_menu()
