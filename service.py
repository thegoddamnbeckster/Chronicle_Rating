# -*- coding: utf-8 -*-
"""script.chronicle.rating — Background service entry point.

Watches special://temp/chronicle_scrobbler/ for the small JSON signal files
Chronicle_Scrobbler's monitor.py writes when a session crosses the watched
threshold (see that file's _write_rating_signal()), and shows the SIMKL-style
"rate 1-10 or skip" prompt for each one, gated by this addon's own
per-media-type prompt settings (rating_prompt_movies/rating_prompt_episodes,
both default on -- mirrors SIMKL's own rating_prompt_movies/rating_prompt_shows
split, see resources/settings.xml).

Polling a directory rather than any tighter cross-addon signalling (a pipe, a
socket, a shared in-memory object) because Kodi addons are separate processes
with no supported IPC beyond the filesystem and JSON-RPC -- the same
constraint every other cross-addon coordination in this codebase already
works within (see Chronicle_Scraper's activity_tracker.py/rebuild_state.py).

Two safeguards against ambushing the user with a rating dialog at a moment
they didn't expect one, confirmed live (2026-08-28): a session watched right
before Kodi was closed writes its signal file same as any other, but if Kodi
was shut down before this service's next poll got to it, the file just sits
there -- and without either of these, the very next time Kodi starts back up,
THIS service's own first poll cycle (with no startup delay at all previously)
fires within moments, popping a modal rating dialog the instant the user
turns the TV back on, for something they watched an unrelated amount of time
ago. _STARTUP_GRACE_SECONDS delays the very first poll so a normal "turn Kodi
on and immediately do something" doesn't collide with it; _is_stale() then
discards (not prompts for) anything old enough that a rating prompt for it
would no longer make sense as "what did you just watch."
"""

import json
import time

import xbmc
import xbmcaddon
import xbmcvfs

from lib.logger import Logger
from lib import rate_flow

ADDON = xbmcaddon.Addon()
log   = Logger('service')

_SIGNAL_DIR             = 'special://temp/chronicle_scrobbler/'
_POLL_INTERVAL_SECONDS  = 5
_STARTUP_GRACE_SECONDS  = 20

# Setting id (per media type) that gates whether _consume() prompts at all --
# keyed by the exact 'mediaType' string Chronicle_Scrobbler's MediaInfo.media_type
# writes into the signal payload (lib/media_info.py: 'movie' or 'episode').
_PROMPT_SETTING_BY_MEDIA_TYPE = {
    'movie':   'rating_prompt_movies',
    'episode': 'rating_prompt_episodes',
}


def _pending_signal_files():
    if not xbmcvfs.exists(_SIGNAL_DIR):
        return []
    _dirs, files = xbmcvfs.listdir(_SIGNAL_DIR)
    return sorted(f for f in files if f.startswith('rating_') and f.endswith('.json'))


def _is_stale(payload: dict) -> bool:
    """True if this signal was written too long ago to still make sense as an
    automatic "what did you just watch" prompt -- see module docstring. Missing
    writtenAt (a signal from before this field existed, or a malformed one)
    is treated as NOT stale -- fails toward the old prompt-always behaviour
    rather than silently discarding something a genuinely-current session
    wrote."""
    written_at = payload.get('writtenAt')
    if not isinstance(written_at, (int, float)):
        return False
    max_age_minutes = ADDON.getSettingInt('rating_max_age_minutes')
    if max_age_minutes <= 0:
        return False  # 0 = disabled, never treat a signal as stale
    age_ms = (time.time() * 1000) - written_at
    return age_ms > (max_age_minutes * 60 * 1000)


def _consume(filename: str) -> None:
    path = _SIGNAL_DIR + filename
    try:
        f = xbmcvfs.File(path, 'r')
        try:
            raw = f.read()
        finally:
            f.close()
        payload = json.loads(raw)
    except Exception as exc:
        log.warning('Could not read/parse rating signal {0}: {1}'.format(filename, exc))
        xbmcvfs.delete(path)
        return

    # Delete before prompting, not after -- the rating dialog can sit open for a
    # while (the user isn't necessarily still at the couch), and "a file existing
    # means not yet handled" is a simpler invariant than trying to track in-flight
    # prompts across a possible Kodi restart while one is up.
    xbmcvfs.delete(path)

    if _is_stale(payload):
        log.info('Rating signal for {0!r} is older than the configured max age -- '
                 'discarding without prompting'.format(payload.get('displayTitle')))
        return

    media_type = payload.get('mediaType')
    setting_id = _PROMPT_SETTING_BY_MEDIA_TYPE.get(media_type)
    if setting_id is not None and not ADDON.getSettingBool(setting_id):
        log.debug('Automatic rating prompt is off for media type {0!r} -- discarding '
                 'signal for {1!r}'.format(media_type, payload.get('displayTitle')))
        return

    rate_flow.prompt_and_submit(payload)


def run() -> None:
    monitor = xbmc.Monitor()
    log.info('service: Chronicle Rating background service started')

    # See module docstring: without this, a signal already waiting when Kodi
    # starts gets consumed (and its dialog shown) on the very first poll below,
    # within moments of startup.
    if monitor.waitForAbort(_STARTUP_GRACE_SECONDS):
        log.info('service: Chronicle Rating background service stopped during startup grace period')
        return

    while not monitor.abortRequested():
        try:
            for filename in _pending_signal_files():
                if monitor.abortRequested():
                    break
                _consume(filename)
        except Exception as exc:
            log.error('service: poll error: {0}'.format(exc))

        if monitor.waitForAbort(_POLL_INTERVAL_SECONDS):
            break

    log.info('service: Chronicle Rating background service stopped')


if __name__ == '__main__':
    run()
