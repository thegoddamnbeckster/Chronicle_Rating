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

Safeguards against ambushing the user with a rating dialog at a moment they
didn't expect one, confirmed live (2026-08-28): a session watched right
before Kodi was closed writes its signal file same as any other, but if Kodi
was shut down before this service's next poll got to it, the file just sits
there -- and without a fix, the very next time Kodi starts back up, THIS
service's own first poll cycle fires within moments, popping a modal rating
dialog the instant the user turns the TV back on, for something watched an
unrelated amount of time ago (a previous fix here tried a startup delay +
age cutoff instead; per-user correction, 2026-08-28: "no queued prompts.
Kodi gets shut off and then turned back on, you get a fresh instance for
ratings" -- the actual model wanted is a hard session boundary, not a fuzzy
time window).

_flush_stale_startup_signals(), called once before the poll loop starts,
discards every signal already sitting in the directory when THIS service
instance starts -- unconditionally, regardless of how recently it was
written. A signal is only ever prompted for if it was written by a
Chronicle_Scrobbler session that overlapped with this rating service's own
current run. rating_max_age_minutes / _is_stale() still exists as a
SEPARATE, secondary safeguard for a signal that arrives mid-session but
doesn't get consumed for a long time (e.g. the poll loop is blocked for a
while behind an earlier signal's own still-open modal dialog -- prompt_and_
submit() blocks synchronously until that one is dismissed) -- unrelated to
the restart case, which the startup flush now handles unconditionally.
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

# Per-user request (2026-09-04): "the rating addon pops up immediately after a video is
# finished playing. This is too fast... delay until after the video has finished
# scrobbling and then 3 seconds have elapsed... work exactly the same as the simkl rating
# tool." The scrobble itself is already complete by the time a signal file exists --
# Chronicle_Scrobbler's onPlayBackEnded sends its final scrobble synchronously BEFORE
# writing the signal, see monitor.py's _write_rating_signal -- so the only gap to close is
# a guaranteed minimum pause before the modal appears, rather than however much of this
# service's own _POLL_INTERVAL_SECONDS happened to be left (0-5s, no guaranteed minimum)
# when the signal landed.
_MIN_PROMPT_DELAY_SECONDS = 3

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


def _flush_stale_startup_signals() -> None:
    """Discards every signal file already present the moment this service
    instance starts -- see module docstring. Deliberately does NOT read or
    parse them (no point: they're being discarded unconditionally either
    way), just deletes and counts, so a startup with a large backlog from a
    long-closed Kodi session doesn't cost anything beyond a directory
    listing + some file deletes."""
    filenames = _pending_signal_files()
    if not filenames:
        return
    for filename in filenames:
        try:
            xbmcvfs.delete(_SIGNAL_DIR + filename)
        except Exception as exc:
            log.warning('Could not delete stale startup signal {0}: {1}'.format(filename, exc))
    log.info('service: discarded {0} rating signal(s) left over from before this '
             'service instance started -- fresh session, no queued prompts'.format(len(filenames)))


def _consume(filename: str, monitor: xbmc.Monitor) -> None:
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

    # Guaranteed minimum pause before the modal appears -- see _MIN_PROMPT_DELAY_SECONDS'
    # own doc. writtenAt missing/malformed (same fallback _is_stale uses) means don't wait,
    # rather than risk waiting on a bad value -- fails toward the old immediate-prompt
    # behaviour, not toward a stuck delay.
    written_at = payload.get('writtenAt')
    if isinstance(written_at, (int, float)):
        elapsed_seconds = (time.time() * 1000 - written_at) / 1000.0
        remaining = _MIN_PROMPT_DELAY_SECONDS - elapsed_seconds
        if remaining > 0 and monitor.waitForAbort(remaining):
            return  # Kodi is shutting down -- don't pop a dialog into a closing app

    rate_flow.prompt_and_submit(payload)


def run() -> None:
    monitor = xbmc.Monitor()
    log.info('service: Chronicle Rating background service started')

    # See module docstring: a fresh service instance starts with a clean slate --
    # nothing left over from before Kodi was last shut down gets prompted for.
    _flush_stale_startup_signals()

    while not monitor.abortRequested():
        try:
            for filename in _pending_signal_files():
                if monitor.abortRequested():
                    break
                _consume(filename, monitor)
        except Exception as exc:
            log.error('service: poll error: {0}'.format(exc))

        if monitor.waitForAbort(_POLL_INTERVAL_SECONDS):
            break

    log.info('service: Chronicle Rating background service stopped')


if __name__ == '__main__':
    run()
