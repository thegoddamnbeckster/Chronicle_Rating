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
option of its own; a rating is taken off the way Kodi does it: click the selected star
again to deselect it, then Submit. Chronicle's rating endpoint reads a rating of 0 as
"remove the rating" (v1.5.0; it used to accept only 1-10, so a rating could never be cleared).
"""

import json

import xbmc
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
        # Per-user request (2026-09-04): "the rating tool needs to have the current rating
        # set when it loads. Just like the simkl rating tool." Pre-selecting it (not just
        # displaying it) means an unchanged Submit re-sends the same value rather than
        # requiring the user to re-pick a rating they'd already given.
        initial_rating = kwargs.get('current_rating')
        self.selected_rating = initial_rating if isinstance(initial_rating, int) else None
        # What the item was rated when the dialog opened: deselecting it and pressing Submit removes the rating.
        self.initial_rating  = self.selected_rating
        self.removing        = False
        self._focused_star   = None  # last star hovered via D-pad/mouse, not yet clicked
        self.submitted        = False

    def onInit(self):
        try:
            for i in range(1, 11):
                self.getControl(300 + i).setVisible(False)
            self.getControl(100).setLabel(
                ADDON.getLocalizedString(32001).format(self.display_title))  # "Rate {0} on Chronicle"
            if self.selected_rating is not None:
                self._highlight_stars(self.selected_rating)
                self.getControl(101).setLabel(
                    ADDON.getLocalizedString(32021).format(self.selected_rating))  # "Currently rated {0}/10..."
            else:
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
                self.getControl(101).setLabel(ADDON.getLocalizedString(
                    32022 if self.initial_rating is not None else 32017))   # "Submit removes the rating" / "Click a star to rate"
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
            elif self.initial_rating is not None:
                # The item had a rating and the stars were cleared: Submit takes the rating off.
                self.removing = True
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


_SET_DETAILS_BY_MEDIA_TYPE = {
    'movie':   ('VideoLibrary.SetMovieDetails',   'movieid'),
    'episode': ('VideoLibrary.SetEpisodeDetails', 'episodeid'),
}


def _push_rating_to_local_kodi(payload: dict, rating: int) -> None:
    """Per-user request (2026-08-30): "when a rating is completed at any point,
    the media item that was ranked needs to be saved to the Kodi my rating."
    Chronicle is already the source of truth once submit_rating() above
    succeeds -- this just keeps THIS device's own local Kodi library's
    "My Rating" field from silently disagreeing with it until the next time
    someone runs Chronicle_Scrobbler's separate bulk "Sync Watch History &
    Ratings Now" action. Best-effort: a failure here is logged, never
    surfaced to the user or treated as the rating itself having failed --
    Chronicle already has it either way.

    dbId is -1 (or absent, for a caller predating this field) when Kodi has
    no local library entry for this item at all -- nothing to push to.
    """
    db_id = payload.get('dbId')
    media_type = payload.get('mediaType')
    method_and_key = _SET_DETAILS_BY_MEDIA_TYPE.get(media_type)
    if not method_and_key or not isinstance(db_id, int) or db_id < 0:
        return

    method, id_key = method_and_key
    request = json.dumps({
        'jsonrpc': '2.0', 'id': 1,
        'method': method,
        'params': {id_key: db_id, 'userrating': rating},
    })
    try:
        response = json.loads(xbmc.executeJSONRPC(request))
    except Exception as exc:
        log.warning('Could not push rating to local Kodi library ({0} {1}): {2}'.format(
            id_key, db_id, exc))
        return

    if 'error' in response:
        log.warning('{0} rejected pushing userrating={1} for {2}={3}: {4}'.format(
            method, rating, id_key, db_id, response['error']))
    else:
        log.info('Pushed userrating={0} to local Kodi library ({1}={2})'.format(
            rating, id_key, db_id))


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

    # Same identifying subset sent to submit_rating below (dbId/displayTitle/writtenAt are
    # client-side-only fields the server doesn't know about). Best-effort: a lookup failure
    # (server unreachable, item not yet resolvable) just means the dialog opens with no
    # stars pre-filled, same as before this feature existed -- never blocks rating.
    lookup_payload = {k: v for k, v in payload.items() if k not in ('displayTitle', 'writtenAt', 'dbId')}
    current_rating = client.get_current_rating(lookup_payload)

    dialog = RatingDialog(
        'script-chronicle-rate.xml', ADDON.getAddonInfo('path'), 'default', '720p',
        display_title=display_title, current_rating=current_rating,
    )
    dialog.doModal()

    removing = dialog.submitted and dialog.removing and dialog.selected_rating is None
    if not dialog.submitted or (dialog.selected_rating is None and not removing):
        log.info('Rating skipped for {0!r}'.format(display_title))
        return False

    rating = 0 if removing else dialog.selected_rating   # 0 = remove the rating, as Kodi itself says it
    # dbId/displayTitle/writtenAt are client-side-only fields Chronicle's RateRequestDto
    # has no corresponding property for -- dbId is read straight off the original
    # payload by _push_rating_to_local_kodi below, never sent to Chronicle itself.
    submit_payload = {k: v for k, v in payload.items() if k not in ('displayTitle', 'writtenAt', 'dbId')}
    submit_payload['rating'] = rating

    ok = client.submit_rating(submit_payload)
    if ok:
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),
            (ADDON.getLocalizedString(32023).format(display_title) if removing           # "Removed the rating from {0}"
             else ADDON.getLocalizedString(32020).format(display_title, rating)),         # "Rated {0}: {1}/10"
            xbmcgui.NOTIFICATION_INFO,
            3000,
        )
        _push_rating_to_local_kodi(payload, rating)
    else:
        xbmcgui.Dialog().notification(
            ADDON.getLocalizedString(32000),
            ADDON.getLocalizedString(32005),   # "Couldn't submit rating..."
            xbmcgui.NOTIFICATION_ERROR,
            5000,
        )
    return ok
