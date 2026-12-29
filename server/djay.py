"""djay Pro as the source of deck state, instead of Traktor.

    djay Pro 6 --OSC, UDP, loopback--> DjayBridge --> Hub --> iPad and LED panel
    djay's library (read-only) --file path, hotcues--^

Which deck is on air comes from the NowPlaying.txt djay keeps next to its library.

djay repeats the playhead 50 times a second but everything else only when it
changes. For a deck that was loaded before this server started, the track is
taken from djay's history and the tempo is measured from the playhead.

djay sends OSC but cannot be controlled over it, so this is display only.
Addresses: https://help.algoriddim.com/user-manual/djay-pro-windows/settings/osc
"""

import re
import socket
import statistics
import struct
import subprocess
import threading
import time
from collections import deque

from djaylib import Library, same_track

OSC_PORT = 10000              # djay's own default
DECKS = (1, 2, 3, 4)
INSTANCE = "djay"
POSITION_INTERVAL = 0.1         # playhead updates to the iPad
SNAPSHOT_INTERVAL = 0.05        # coalesces the burst of a track load
HEARTBEAT = 1.0                 # must stay under the hub's BRIDGE_GRACE
LIBRARY_INTERVAL = 2.0
SILENCE = 5.0                   # then check whether djay is still running
# djay sends the playhead values one after the other, 60 times a second.
# Values closer together than this belong to the same instant.
SAME_TICK = 0.006
GRID_JITTER = 0.004             # s: smaller grid changes are not worth a redraw
AUDIBLE = 0.02
MEASURE = 10.0                  # s of playhead the speed is measured over
MEASURE_MIN = 1.5
STILL = 0.3                     # s without movement: the deck is paused
SAME_BPM = 0.01                 # a track from the history must match this closely

KEYS = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


# -- OSC ------------------------------------------------------------------------


def _osc_string(data, at):
    end = data.index(b"\0", at)
    return data[at:end], (end // 4 + 1) * 4


def parse_osc(data):
    """[(address, [arguments])] of a packet, bundles included. ValueError if bad."""
    try:
        if data[:8] == b"#bundle\0":
            messages, at = [], 16
            while at < len(data):
                size = struct.unpack_from(">i", data, at)[0]
                if size <= 0 or at + 4 + size > len(data):
                    raise ValueError("bad bundle")
                messages += parse_osc(data[at + 4:at + 4 + size])
                at += 4 + size
            return messages
        address, at = _osc_string(data, 0)
        if not address.startswith(b"/"):
            raise ValueError("not OSC")
        if at >= len(data):
            return [(address.decode("ascii"), [])]
        tags, at = _osc_string(data, at)
        arguments = []
        for tag in tags[1:].decode("ascii"):
            if tag in "ifhdt":
                code, size = {"i": (">i", 4), "f": (">f", 4), "h": (">q", 8),
                              "d": (">d", 8), "t": (">Q", 8)}[tag]
                arguments.append(struct.unpack_from(code, data, at)[0])
                at += size
            elif tag in "sS":
                text, at = _osc_string(data, at)
                arguments.append(text.decode("utf-8", "replace"))
            elif tag in "TF":
                arguments.append(tag == "T")
            elif tag == "N":
                arguments.append(None)
            else:
                raise ValueError("unsupported OSC type %r" % tag)
        return [(address.decode("ascii"), arguments)]
    except (struct.error, UnicodeDecodeError) as error:
        raise ValueError("bad OSC packet: %s" % error)


def unescape(text):
    """djay sends ASCII, with other characters escaped.

    The manual only says "\\123 escapes". That is either UTF-8 bytes in octal, or
    Apple's "non-lossy ASCII": Latin-1 in octal and the rest as \\u0151.
    """
    def octal(match):
        raw = bytes(int(code, 8) for code in match.group(0).split("\\")[1:])
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("latin-1")

    def utf16(match):
        raw = bytes.fromhex(match.group(0).replace("\\u", ""))
        return raw.decode("utf-16-be", "replace")

    text = re.sub(r"(?:\\[0-3][0-7]{2})+", octal, text)
    return re.sub(r"(?:\\u[0-9a-fA-F]{4})+", utf16, text)


def key_index(djay_key):
    """djay: C, Am, Db, Bbm, D ... -> the page's 0-11 major, 12-23 minor from C."""
    if not isinstance(djay_key, (int, float)) or not 0 <= djay_key < 24:
        return -1
    pair, minor = divmod(int(djay_key), 2)
    return 12 + (pair + 9) % 12 if minor else pair


def key_name(index):
    return "" if index < 0 else KEYS[index % 12] + ("m" if index >= 12 else "")


def _num(value, default=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return default
    return value


# -- decks ------------------------------------------------------------------------


class Deck:
    def __init__(self, index):
        self.index = index
        self.values = {}                # "song/title" -> latest value
        self.stamps = {}                # and when it arrived
        self.track = None               # library entry
        self.looked_up = None           # (title, artist, duration, library version)
        self.estimates = deque(maxlen=15)
        self.grid = 0.0                 # s: position of a bar line
        self.samples = deque()          # (clock, position, beats)
        self.anchor = None              # the first of them since the last jump
        self.measured = (0.0, 1.0)      # BPM of the track, and its speed
        self.moved = None               # when the playhead last moved
        self.was_playing = False
        self.changed = True

    def get(self, name, default=0.0):
        return _num(self.values.get(name), default)

    def text(self, name):
        value = self.values.get(name)
        return unescape(value) if isinstance(value, str) else ""

    @property
    def loaded(self):
        # djay only sends changes, so "loaded" may have been missed if djay
        # loaded the track before this server started.
        if "song/loaded" in self.values:
            return bool(self.values["song/loaded"])
        return self.get("playback/time") > 0 or bool(self.values.get("playback/playing"))

    @property
    def early(self):
        """Loaded before we listened, so djay has not told us the track."""
        return self.loaded and "song/title" not in self.values

    @property
    def playing(self):
        if "playback/playing" in self.values:
            return bool(self.values["playback/playing"])
        return self.moved is not None and \
            self.stamps.get("playback/time", 0) - self.moved < STILL

    @property
    def base_bpm(self):
        return self.get("song/bpm") or self.measured[0] or self.get("playback/bpm")

    @property
    def tempo(self):
        now, base = self.get("playback/bpm"), self.base_bpm
        if now > 0 and base > 0:
            return now / base
        return self.measured[1]

    def update(self, name, value, now):
        moving = name in ("playback/time", "playback/bar", "playback/beat",
                          "playback/phase", "playback/barPhase")
        if name.startswith("song/") and self.values.get(name) != value:
            self.estimates.clear()
            self.samples.clear()
            self.measured = (0.0, 1.0)
            self.looked_up = None
        if name == "playback/time" and name in self.values and self.values[name] != value:
            self.moved = now
        self.values[name] = value
        self.stamps[name] = now
        if moving:
            if name == "playback/barPhase" and "song/bpm" not in self.values:
                self.measure(now)
            self.update_grid()
            if self.playing != self.was_playing:
                self.was_playing = self.playing
                self.changed = True
        else:
            self.changed = True

    @property
    def beats(self):
        return (self.get("playback/bar") - 1) * 4 + self.get("playback/barPhase")

    def measure(self, now):
        """The track's BPM and speed, from how the playhead moves."""
        position, beats = self.get("playback/time"), self.beats
        if self.samples:
            clock, before, beats_before = self.samples[-1]
            step = position - before
            # Paused, or jumped, or the beatgrid was changed: start again.
            if not 0 < step < 0.25 or not -0.01 < beats - beats_before < 1:
                self.samples.clear()
        self.samples.append((now, position, beats))
        while now - self.samples[0][0] > MEASURE:
            self.samples.popleft()
        if len(self.samples) == 1:
            self.anchor = self.samples[0]
        if now - self.samples[0][0] < MEASURE_MIN:
            return
        clocks, positions, _ = zip(*self.samples)
        # djay's grid follows every beat, so the longer the stretch the better.
        bpm = 60 * (beats - self.anchor[2]) / (position - self.anchor[1])
        middle, centre = statistics.fmean(clocks), statistics.fmean(positions)
        # Packets arrive unevenly, so fit a line rather than use the ends.
        speed = (sum((c - middle) * (p - centre) for c, p in zip(clocks, positions))
                 / sum((c - middle) ** 2 for c in clocks))
        old_bpm, old_speed = self.measured
        if abs(bpm - old_bpm) > 0.05 or abs(speed - old_speed) > 0.002:
            if abs(bpm - old_bpm) > 0.05:
                self.estimates.clear()
            self.measured = (bpm, speed)
            self.changed = True

    def update_grid(self):
        """Where the bar lines are, from the playhead and the position in the bar.

        Only the nearest bar line matters, so a grid that is not straight is
        still right around the playhead.
        """
        stamps = [self.stamps.get("playback/" + n) for n in ("time", "bar", "barPhase")]
        if None in stamps or max(stamps) - min(stamps) > SAME_TICK or self.base_bpm <= 0:
            return
        self.estimates.append(self.get("playback/time") - self.beats * 60 / self.base_bpm)
        middle = statistics.median(self.estimates)
        if abs(middle - self.grid) > GRID_JITTER:
            self.grid = middle
            self.changed = True

    @property
    def identity(self):
        track = self.track or {}
        return (track.get("title") or self.text("song/title"),
                track.get("artist") or self.text("song/artist"),
                self.get("song/duration") or track.get("duration") or 0)

    def snapshot(self):
        if not self.loaded:
            return {"loaded": False, "playing": False, "file": "", "cues": []}
        track = self.track or {}
        known = bool(self.values.get("song/title"))
        song_key = key_index(self.values.get("song/key", track.get("key")))
        play_key = key_index(self.values.get("playback/key"))
        loop_in, loop_out = self.get("loop/inTime"), self.get("loop/outTime")
        return {
            "loaded": True, "type": 0,
            "title": track.get("title") or self.text("song/title")
                     or ("" if known else "Loaded before TraktorPad started"),
            "artist": track.get("artist") or self.text("song/artist")
                      or ("" if known else "Load it again in djay to see its details"),
            "key": key_name(song_key), "legacyKey": "",
            "keyIndex": song_key, "keyNow": play_key if play_key >= 0 else song_key,
            "file": track.get("file") or "", "length": self.get("song/duration") or track.get("duration") or 0,
            "gridOffset": self.grid * 1000, "baseBpm": self.base_bpm,
            "tempo": self.tempo,
            "playing": self.playing,
            "sync": False,                      # djay does not send it
            "keyLock": False,
            "loopActive": bool(self.values.get("loop/active")) and loop_out > loop_in,
            "loopSize": self.get("loop/beats"),
            "cueStart": loop_in, "cueLength": max(0.0, loop_out - loop_in),
            "cues": track.get("cues") or [],
        }


class Djay:
    """Everything djay has told us, and what the iPad needs to know of it."""

    def __init__(self, library=None):
        self.library = library or Library()
        self.decks = {i: Deck(i) for i in DECKS}
        self.mixer = {}
        self.mixer_changed = True
        self.master = 0
        self.on_air = None              # (title, artist, duration)

    def receive(self, address, arguments, now):
        parts = address.split("/", 3)               # "", "djay", "turntable1", rest
        if len(parts) < 4 or parts[1] != "djay" or not arguments:
            return
        section, name, value = parts[2], parts[3], arguments[0]
        if section == "mixer":
            if name.endswith(("crossfader", "/lineFader")) and self.mixer.get(name) != value:
                self.mixer[name] = value
                self.mixer_changed = True
        elif section.startswith("turntable") and section[9:].isdigit():
            deck = self.decks.get(int(section[9:]))
            if deck and name.startswith(("song/", "playback/", "loop/")):
                deck.update(name, value, now)

    def level(self, index):
        """How much of a deck reaches the master: line fader and crossfader."""
        out = _num(self.mixer.get("turntable%d/lineFader" % index), 1.0)
        x = _num(self.mixer.get("crossfader"), 0.5)
        # Decks 1 and 2 on their usual sides; djay does not send the assignment.
        if index == 1 and x > 0.5:
            out *= 2 - 2 * x
        elif index == 2 and x < 0.5:
            out *= 2 * x
        return out

    def pick_master(self):
        """The deck with the track djay says is playing.

        If that is unclear, the audible deck, until it stops or is faded out.
        """
        live = [i for i in DECKS if self.decks[i].loaded and self.decks[i].playing
                and self.level(i) > AUDIBLE]
        named = [i for i in live if same_track(self.decks[i].identity, self.on_air)]
        chosen = self.master
        if len(named) == 1:
            chosen = named[0]
        elif self.master not in live:
            chosen = max(live, key=lambda i: (self.level(i), -i)) if live else 0
        if chosen != self.master:
            self.master = chosen
            self.mixer_changed = True
        return self.master

    def look_up(self):
        """Match the loaded tracks to the library. Again when the library changes."""
        version = self.library.version()
        self.on_air = self.library.now_playing()
        for deck in self.decks.values():
            if deck.early:
                self.recognise(deck)
                continue
            title, artist = deck.text("song/title"), deck.text("song/artist")
            wanted = (title, artist, deck.get("song/duration"), version)
            if not deck.loaded or not title:
                deck.looked_up = None
                if deck.track:
                    deck.track, deck.changed = None, True
            elif wanted != deck.looked_up:
                same_track = deck.looked_up and deck.looked_up[:3] == wanted[:3]
                found = self.library.find(*wanted[:3])
                if found is None and same_track:
                    found = deck.track              # e.g. the library was busy
                deck.looked_up = wanted
                if found != deck.track:
                    deck.track, deck.changed = found, True

    def recognise(self, deck):
        """Name a deck that was loaded before we listened.

        The history has the last track played on each deck. That may not be the
        one loaded now, so its BPM has to be the one we measure. It is then kept:
        djay does tell us when another track is loaded.
        """
        bpm = deck.measured[0]
        if deck.track or not bpm:
            return
        played = self.library.last_played().get(deck.index)
        found = self.library.find(*played) if played else None
        if found and abs(found["bpm"] / bpm - 1) < SAME_BPM \
                and deck.get("playback/time") <= found["duration"] + 1:
            deck.track, deck.changed = found, True

    def position(self, index):
        deck, phase = self.decks[index], 0.0
        master = self.decks.get(self.master)
        if master and master is not deck and deck.playing:
            phase = (deck.get("playback/phase") - master.get("playback/phase") + 0.5) % 1 - 0.5
        return {"e": deck.get("playback/time"), "p": phase}

    def patch(self, positions):
        """What changed since the last call; the playheads only when asked for."""
        self.pick_master()
        patch = {}
        changed = [d for d in self.decks.values() if d.changed]
        if changed:
            patch["decks"] = {str(d.index): d.snapshot() for d in changed}
        if self.mixer_changed or changed:
            master = self.decks.get(self.master)
            patch["mixer"] = {
                "master": {"masterDeck": self.master,
                           "bpm": master.base_bpm * master.tempo if master else 0,
                           "xfader": _num(self.mixer.get("crossfader"), 0.5)},
                "levels": {str(i): self.level(i) for i in DECKS}}
        if positions or changed:
            patch["pos"] = {str(i): self.position(i) for i in DECKS if self.decks[i].loaded}
        for deck in changed:
            deck.changed = False
        self.mixer_changed = False
        return patch


# -- the bridge ---------------------------------------------------------------------


def djay_running():
    try:
        return subprocess.run(["pgrep", "-x", "djay Pro"], stdout=subprocess.DEVNULL,
                              timeout=2).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class DjayBridge:
    """Speaks to the hub the way Traktor's QML bridge does, from inside the server."""

    def __init__(self, hub, port=OSC_PORT, library=None, running=djay_running):
        self.hub = hub
        self.running = running
        self.library = library
        self.state = Djay(library)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.bind(("127.0.0.1", port))
        except OSError:
            self.socket.close()
            raise
        self.socket.settimeout(0.02)
        self.port = self.socket.getsockname()[1]
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.connected = False
        self.warned = False

    def start(self):
        self.hub.set_source("djay", display_only=True)
        self.thread.start()
        return self

    def stop(self):
        self.stopping.set()
        if self.thread.is_alive():
            self.thread.join(1)
        self.socket.close()

    def _run(self):
        last_packet = None
        sent = positioned = beat = looked = checked = 0.0
        while not self.stopping.is_set():
            try:
                packet = self.socket.recv(65536)
                now = time.monotonic()
                if self._receive(packet, now):
                    last_packet = now
            except socket.timeout:
                now = time.monotonic()
            except OSError:
                break

            if last_packet is None:
                continue
            if now - last_packet > SILENCE and now - checked > SILENCE:
                checked = now
                if not self.running():
                    # Forget the decks: djay starts empty next time.
                    print("[djay] djay Pro has quit", flush=True)
                    self.connected, last_packet = False, None
                    self.state = Djay(self.library)
                    self._claim()
                    self._publish(positions=False)
                    continue
            if now - beat > HEARTBEAT:
                beat = now
                self._claim()
            if now - looked > LIBRARY_INTERVAL or self._new_track():
                looked = now
                self.state.look_up()
            if now - sent >= SNAPSHOT_INTERVAL:
                sent = now
                due = now - positioned >= POSITION_INTERVAL
                if due:
                    positioned = now
                self._publish(due)

    def _receive(self, packet, now):
        try:
            messages = parse_osc(packet)
        except ValueError as error:
            if not self.warned:
                self.warned = True
                print("[djay] ignored a packet: %s" % error, flush=True)
            return False
        ours = False
        for address, arguments in messages:
            if address.startswith("/djay/"):
                ours = True
                self.state.receive(address, arguments, now)
        if ours and not self.connected:
            self.connected = True
            print("[djay] receiving OSC from djay Pro", flush=True)
        return ours

    def _new_track(self):
        # The title is sent before or after the duration, so wait for both.
        return any(d.changed and d.loaded and d.values.get("song/title")
                   and d.get("song/duration") > 0 and d.looked_up is None
                   for d in self.state.decks.values())

    def _claim(self):
        # Returns at once: an "after" of -1 never waits for commands.
        self.hub.poll("main", INSTANCE, -1)

    def _publish(self, positions):
        patch = self.state.patch(positions)
        if patch:
            self.hub.apply_patch("main", INSTANCE, patch)
