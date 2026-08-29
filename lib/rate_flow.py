# -*- coding: utf-8 -*-
"""Shared "show the rating prompt, submit the choice" flow -- used identically
by service.py's automatic post-playback prompt and context.py's manual
"Rate on Chronicle" context-menu action, so the two entry points can never
drift into two different rating UIs or two different submission payloads.

RatingDialog is a custom star-rating window, following the same interaction
pattern as SIMKL's own Kodi rating dialog (per-user request, 2026-08-28: "you
need to follow the same way of doing things as the Simkl stuff") -- a
horizontal row of 10 stars, hover/D-pad preview, Submit/Cancel -- built from
this addon's own original assets (resources/skins/default/720p/
script-chronicle-rate.xml + .../media/*.png), not SIMKL's. No "Unrate"
option: unlike SIMKL, Chronicle's own rating endpoint only accepts 1-10
([Range(1,10)] server-side) -- there's currently no way to clear a rating
once set, so this dialog doesn't offer to.
"""

import xbmcaddon
import xbmcgui

from lib.chronicle_client import ChronicleClient
from lib.logger import Logger

ADDON = xbmcaddon.Addon()
log   = Logger('rate_flow')


class RatingDialog(xbmcgui.WindowXMLDialog):
    """10-star rating window. IDs 1-10 are the invisible button overlays over
    each star (see script-chronicle-rate.xml); 201-210 are the always-visible
    grey (empty) star images; 301-310 are the gold (filled) star images,
    toggled by _highlight_stars() to preview/confirm a rating; 9000/9010 are
    Cancel/Submit."""

    def __init__(self, *args, **kwargs):
        super(RatingDialog, self).__init__()
        self.display_title  = kwargs.get('display_title', '')
        self.selected_rating = None
        self._focused_star   = None  # last star hovered via D-pad/mouse, not yet clicked
        self.submitted        = False

    def onInit(self):
        try:
            for i in range(1, 11):
                self.getControl(300 + i).setVisible(False)
            self.getControl(100).setLabel(
                ADDON.getLocalizedString(32001).format(self.display_title))  # "Rate {0}"
            self.getControl(101).setLabel(ADDON.getLocalizedString(32017))   # "Click a star to rate"
        except Exception as exc:
            log.error('RatingDialog.onInit() error: {0}'.format(exc))

    def onClick(self, controlId):
        if 1 <= controlId <= 10:
            if self.selected_rating == controlId:
                # Clicking the same star again deselects.
                self.selected_rating = None
                self._focused_star = None
                self._highlight_stars(0)
                self.getControl(101).setLabel(ADDON.getLocalizedString(32017))
            else:
                self.selected_rating = controlId
                self._focused_star = None  # explicit click supersedes hover
                self._update_description(controlId)
                self._highlight_stars(controlId)

        elif controlId == 9010:  # Submit
            # D-pad/keyboard navigation fires onFocus but not onClick for a star
            # never explicitly selected -- promote the last-focused star so
            # remote navigation works the same as a mouse click.
            if self.selected_rating is None and self._focused_star is not None:
                self.selected_rating = self._focused_star

            if self.selected_rating is not None:
                self.submitted = True
                self.close()
            else:
                xbmcgui.Dialog().notification(
                    ADDON.getLocalizedString(32000),   # "Chronicle Rating"
                    ADDON.getLocalizedString(32018),   # "Pick a rating first"
                    xbmcgui.NOTIFICATION_WARNING,
                    3000,
                )

        elif controlId == 9000:  # Cancel
            self.submitted = False
            self.close()

    def onFocus(self, controlId):
        if 1 <= controlId <= 10:
            self._focused_star = controlId
            self._update_description(controlId)
            self._highlight_stars(controlId)
        else:
            # Focus moved to Submit/Cancel -- restore the visual to the actual
            # selection so the hover preview doesn't persist and mislead.
            display = self.selected_rating if self.selected_rating is not None else 0
            self._highlight_stars(display)
            if display:
                self._update_description(display)
            else:
                try:
                    self.getControl(101).setLabel(ADDON.getLocalizedString(32017))
                except Exception:
                    pass

    def _update_description(self, rating):
        try:
            self.getControl(101).setLabel(ADDON.getLocalizedString(32019).format(rating))  # "{0}/10"
        except Exception as exc:
            log.error('RatingDialog._update_description() error: {0}'.format(exc))

    def _highlight_stars(self, rating):
        try:
            for i in range(1, 11):
                self.getControl(300 + i).setVisible(i <= rating)
        except Exception as exc:
            log.error('RatingDialog._highlight_stars() error: {0}'.format(exc))


def prompt_and_submit(payload: dict) -> bool:
    """payload carries whatever RateRequestDto needs minus 'rating' (mediaItemId,
    title, year, mediaType, externalIds) plus a 'displayTitle' used only for the
    dialog heading and a 'writtenAt' timestamp used only by service.py's own
    staleness check -- neither is sent to Chronicle. Shows the star dialog,
    submits on a real choice, does nothing on Cancel. Returns True only when a
    rating was actually submitted successfully -- callers that manage a queue
    (service.py) use this to decide whether to log a failure and re-offer the
    item later.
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

    dialog = RatingDialog(
        'script-chronicle-rate.xml', ADDON.getAddonInfo('path'), 'default', '720p',
        display_title=display_title,
    )
    dialog.doModal()

    if not dialog.submitted or dialog.selected_rating is None:
        log.info('Rating skipped for {0!r}'.format(display_title))
        return False

    rating = dialog.selected_rating
    submit_payload = {k: v for k, v in payload.items() if k not in ('displayTitle', 'writtenAt')}
    submit_payload['rating'] = rating

    ok = client.submit_rating(submit_payload)
    if ok:
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),
            ADDON.getLocalizedString(32020).format(display_title, rating),  # "Rated {0}: {1}/10"
            xbmcgui.NOTIFICATION_INFO,
            3000,
        )
    else:
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),
            ADDON.getLocalizedString(32005),   # "Couldn't submit rating..."
            xbmcgui.NOTIFICATION_ERROR,
            5000,
        )
    return ok
