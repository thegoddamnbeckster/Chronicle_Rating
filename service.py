# -*- coding: utf-8 -*-
"""script.chronicle.rating — Background service entry point.

Watches special://temp/chronicle_scrobbler/ for the small JSON signal files
Chronicle_Scrobbler's monitor.py writes when a session crosses the watched
threshold (see that file's _write_rating_signal()), and shows the SIMKL-style
"rate 1-10 or skip" prompt for each one, gated by this addon's own
"prompt_after_playback" setting (default on).

Polling a directory rather than any tighter cross-addon signalling (a pipe, a
socket, a shared in-memory object) because Kodi addons are separate processes
with no supported IPC beyond the filesystem and JSON-RPC -- the same
constraint every other cross-addon coordination in this codebase already
works within (see Chronicle_Scraper's activity_tracker.py/rebuild_state.py).
"""

import json

import xbmc
import xbmcaddon
import xbmcvfs

from lib.logger import Logger
from lib import rate_flow

ADDON = xbmcaddon.Addon()
log   = Logger('service')

_SIGNAL_DIR             = 'special://temp/chronicle_scrobbler/'
_POLL_INTERVAL_SECONDS  = 5


def _pending_signal_files():
    if not xbmcvfs.exists(_SIGNAL_DIR):
        return []
    _dirs, files = xbmcvfs.listdir(_SIGNAL_DIR)
    return sorted(f for f in files if f.startswith('rating_') and f.endswith('.json'))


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

    if not ADDON.getSettingBool('prompt_after_playback'):
        log.debug('Automatic rating prompt is off -- discarding signal for {0!r}'.format(
                  payload.get('displayTitle')))
        return

    rate_flow.prompt_and_submit(payload)


def run() -> None:
    monitor = xbmc.Monitor()
    log.info('service: Chronicle Rating background service started')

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
