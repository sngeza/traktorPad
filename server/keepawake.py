"""Keeps the Mac's display awake (no screen saver, no lock) while Traktor plays.

    a deck is playing                 ->  awake
    the last deck stopped < GRACE ago ->  still awake
    anything else                     ->  macOS idles and locks as usual

"Anything else" includes Traktor running with nothing playing, and a bridge
that has not reported yet: starting Traktor alone never keeps the Mac awake.

The hold is a `caffeinate -d -i -w <server pid>` child process, the same power
assertion a video player takes. `-w` ties it to this server, so even a crashed
or killed server never leaves the Mac stuck awake.
"""

import os
import subprocess
import threading
import time

GRACE = 60.0            # seconds to stay awake after the last deck stops
PERIOD = 1.0            # how often the deck state is checked
MODES = ("auto", "always", "off")


def deck_playing(state, online):
    """True while the deck bridge is online and any loaded deck is playing."""
    if not online:
        return False
    decks = state.get("decks") or {}
    return any(isinstance(d, dict) and d.get("loaded") and d.get("playing")
               for d in decks.values())


class Caffeinate:
    """The power assertion, held by a caffeinate child while `hold` is on."""

    def __init__(self, command="caffeinate"):
        self.command = command
        self.process = None

    def hold(self, on):
        if on and self.process is None:
            self.process = subprocess.Popen(
                [self.command, "-d", "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
        elif not on and self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None

    @property
    def held(self):
        return self.process is not None and self.process.poll() is None


class KeepAwake:
    """Watches the hub and holds the Mac awake by the rule at the top of this file."""

    def __init__(self, hub, mode="auto", grace=GRACE, holder=None, log=print):
        if mode not in MODES:
            raise ValueError("mode must be one of %s" % ", ".join(MODES))
        self.hub = hub
        self.mode = mode
        self.grace = grace
        self.holder = holder or Caffeinate()
        self.log = log
        self.last_playing = None
        self.awake = False
        self.stopping = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=2)
        self._set(False, "server stopping")

    def _run(self):
        while not self.stopping.is_set():
            try:
                self.update(time.monotonic())
            except Exception as error:      # noqa: BLE001 - must never stop the server
                self.log("[keepawake] %s: %s" % (type(error).__name__, error))
            self.stopping.wait(PERIOD)

    def snapshot(self):
        with self.hub.lock:
            decks = {k: dict(v) for k, v in self.hub.state.get("decks", {}).items()
                     if isinstance(v, dict)}
            online = self.hub.bridges().get("main", False)
        return {"decks": decks}, online

    def update(self, now):
        """Decide for this moment; returns whether the Mac is held awake."""
        if self.mode == "always":
            return self._set(True, "--keep-awake always")
        if self.mode == "off":
            return self._set(False, "--keep-awake off")
        state, online = self.snapshot()
        if deck_playing(state, online):
            self.last_playing = now
            return self._set(True, "deck playing")
        if self.last_playing is not None and now - self.last_playing < self.grace:
            return self.awake           # the grace period: keep whatever we had
        return self._set(False, "no deck playing" if online else "Traktor not connected")

    def _set(self, on, reason):
        if self.awake and not self.holder.held:
            self.awake = False          # caffeinate died under us: take it again
        if on != self.awake:
            self.holder.hold(on)
            self.awake = on
            self.log("[keepawake] Mac %s (%s)" % ("kept awake" if on else "may sleep", reason))
        return self.awake
