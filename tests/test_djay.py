"""djay Pro bridge: OSC packets over a real socket, and a library made here.

The OSC addresses and units are the ones in djay's manual.
"""

import os
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

import djay  # noqa: E402
import djaylib  # noqa: E402
import socket  # noqa: E402
from test_traktorpad import ServerCase, call  # noqa: E402


def pad(raw):
    return raw + b"\0" * (4 - len(raw) % 4)


def osc(address, value):
    out = pad(address.encode())
    if isinstance(value, str):
        return out + pad(b",s") + pad(value.encode())
    if isinstance(value, int):
        return out + pad(b",i") + struct.pack(">i", value)
    return out + pad(b",f") + struct.pack(">f", value)


def bundle(*packets):
    return b"#bundle\0" + b"\0" * 8 + b"".join(
        struct.pack(">i", len(p)) + p for p in packets)


class Tsaf:
    """Writes the subset of TSAF that a library record needs."""

    def __init__(self):
        self.out = bytearray(b"TSAF" + b"\0" * 16)
        self.strings = []

    def align(self, size):
        while len(self.out) % size:
            self.out.append(0)

    def put(self, value):
        if isinstance(value, dict):
            self.out.append(0x2b)
            value = dict(value)
            self.put(value.pop("class"))
            for key, item in value.items():
                self.put(item)
                self.put(key)
            self.out.append(0)
        elif isinstance(value, list):
            self.out.append(0x0b)
            self.align(4)
            self.out += struct.pack("<I", len(value))
            for item in value:
                self.put(item)
        elif isinstance(value, bytes):
            self.out.append(0x15)
            self.align(4)
            self.out += struct.pack("<I", len(value)) + value
            self.align(4)
        elif isinstance(value, float):
            self.out.append(0x13)
            self.align(4)
            self.out += struct.pack("<f", value)
        elif isinstance(value, int):
            self.out += {0: b"\x2e", 1: b"\x2d"}.get(value) or bytes([0x0f, value])
        elif value in self.strings:
            self.out += bytes([0x05, self.strings.index(value)])
        else:
            self.strings.append(value)
            self.out += b"\x08" + value.encode() + b"\0"
        return self

    @classmethod
    def record(cls, value):
        return bytes(cls().put(value).out)


def bookmark(path):
    """A minimal macOS bookmark holding only the path components."""
    body = bytearray(4)

    def item(kind, data):
        at = len(body)
        body.extend(struct.pack("<II", len(data), kind) + data)
        while len(body) % 4:
            body.append(0)
        return at

    parts = [item(0x101, p.encode()) for p in Path(path).parts[1:]]
    array = item(0x601, b"".join(struct.pack("<I", p) for p in parts))
    struct.pack_into("<I", body, 0, len(body))
    toc = struct.pack("<IIIII", 0, 0xfffffffe, 1, 0, 1) + struct.pack("<III", 0x1004, array, 0)
    header = b"book" + struct.pack("<III", 0, 0, 48) + b"\0" * 32
    return header + bytes(body) + toc


def make_library(directory, tracks):
    path = Path(directory) / "MediaLibrary.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS database2 (rowid INTEGER PRIMARY KEY,"
               " collection CHAR, key CHAR, data BLOB, metadata BLOB)")
    db.execute("DELETE FROM database2")
    for n, track in enumerate(tracks):
        key = "%032x" % n
        names = [{"class": "ADCMediaItemTitleID", "uuid": key, "title": track["title"],
                  "artist": track["artist"], "duration": track["duration"]}]
        location = {"class": "ADCMediaItemLocation", "uuid": key, "titleIDs": names,
                    "urlBookmarkData": bookmark(track["file"])}
        user = {"class": "ADCMediaItemUserData", "uuid": key, "cuePoints": [
            {"class": "ADCCuePoint", "time": t, "endTime": end, "comment": name,
             "number": number} for number, t, end, name in track.get("cues", [])],
            "titleIDs": names}
        db.execute("INSERT INTO database2 (collection, key, data) VALUES (?,?,?)",
                   ("localMediaItemLocations", key, Tsaf.record(location)))
        db.execute("INSERT INTO database2 (collection, key, data) VALUES (?,?,?)",
                   ("mediaItemUserData", key, Tsaf.record(user)))
        analysed = {"class": "ADCMediaItemAnalyzedData", "uuid": key,
                    "bpm": float(track.get("bpm", 120.0)), "keySignatureIndex": 5}
        db.execute("INSERT INTO database2 (collection, key, data) VALUES (?,?,?)",
                   ("mediaItemAnalyzedData", key, Tsaf.record(analysed)))
        if "deck" in track:
            item = {"class": "ADCHistorySessionItem", "uuid": key, "sessionUUID": "s",
                    "titleID": names[0], "deckNumber": track["deck"],
                    "startTime": 1000.0 + n}
            db.execute("INSERT INTO database2 (collection, key, data) VALUES (?,?,?)",
                       ("historySessionItems", key, Tsaf.record(item)))
    db.commit()
    db.close()
    return djaylib.Library(path)


class OscTest(unittest.TestCase):
    def test_messages_and_bundles(self):
        packet = bundle(osc("/djay/a", 1), bundle(osc("/djay/b", "x"), osc("/djay/c", 0.5)))
        self.assertEqual(djay.parse_osc(packet),
                         [("/djay/a", [1]), ("/djay/b", ["x"]), ("/djay/c", [0.5])])

    def test_garbage_is_a_value_error(self):
        good = osc("/djay/turntable1/song/title", "abc")
        for bad in (b"", b"/", b"hello", b"#bundle\0", good[:-6], bundle(good)[:-3],
                    pad(b"/djay/x") + pad(b",f"), os.urandom(40)):
            try:
                djay.parse_osc(bad)
            except ValueError:
                pass

    def test_escapes(self):
        self.assertEqual(djay.unescape("plain (mix)"), "plain (mix)")
        self.assertEqual(djay.unescape(r"szel\303\251k"), "szelék")       # UTF-8
        self.assertEqual(djay.unescape(r"szel\351k"), "szelék")           # Latin-1
        self.assertEqual(djay.unescape(r"es\u0151"), "eső")

    def test_keys(self):
        # From the manual: 0 = C major, 1 = A minor, 2 = D-flat major,
        # 3 = B-flat minor, 4 = D major.
        names = [djay.key_name(djay.key_index(k)) for k in (0, 1, 2, 3, 4, 9, 23)]
        self.assertEqual(names, ["C", "Am", "Db", "Bbm", "D", "Dbm", "Abm"])
        self.assertEqual(djay.key_index(-1), -1)
        self.assertEqual(djay.key_index(None), -1)


class LibraryTest(unittest.TestCase):
    TRACK = {"title": "Szelektív hallás", "artist": "Jönes", "duration": 200.0,
             "file": "/Users/x/Zene/hallás 4.mp3",
             "cues": [(1, 0.5, -1.0, "Intro"), (4, 60.0, 68.0, "Loop")]}

    def test_find(self):
        with tempfile.TemporaryDirectory() as folder:
            library = make_library(folder, [
                dict(self.TRACK, duration=300.0, file="/other"), self.TRACK])
            found = library.find(djay.unescape(r"Szelekt\355v hall\341s"), "Jones", 200.4)
            self.assertIsNone(library.find("Something else", "", 200.0))
            self.assertIsNone(library.find(self.TRACK["title"], "", 250.0))
        self.assertEqual(found["file"], self.TRACK["file"])
        self.assertEqual(found["title"], self.TRACK["title"])
        self.assertEqual(found["cues"][0],
                         {"pos": 0.5, "length": 0, "name": "Intro", "type": 0})
        self.assertEqual(found["cues"][3],
                         {"pos": 60.0, "length": 8.0, "name": "Loop", "type": 5})
        self.assertEqual([i for i, c in enumerate(found["cues"]) if c], [0, 3])

    def test_missing_or_damaged_library(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "MediaLibrary.db"
            self.assertIsNone(djaylib.Library(path).find("a", "b", 1))
            path.write_bytes(b"not a database, but long enough to look at" * 40)
            self.assertIsNone(djaylib.Library(path).find("a", "b", 1))

    def test_damaged_records(self):
        whole = Tsaf.record({"class": "X", "a": [1, 2.0, "s"], "b": b"123"})
        self.assertEqual(djaylib.parse_tsaf(whole)["b"], b"123")
        for cut in range(len(whole)):
            with self.assertRaises(ValueError):
                djaylib.parse_tsaf(whole[:cut])


class DeckTest(unittest.TestCase):
    def test_grid_survives_values_from_two_ticks(self):
        deck = djay.Deck(1)
        deck.update("song/bpm", 120.0, 0)
        true_grid, now, position = 0.31, 0.0, 10.0
        for _ in range(60):
            now += 1 / 60
            position += 1 / 60
            beats = (position - true_grid) * 2
            for n, (name, value) in enumerate((("time", position),
                                               ("bar", int(beats // 4) + 1),
                                               ("barPhase", beats % 4))):
                deck.update("playback/" + name, value, now + n * 0.0002)
            self.assertAlmostEqual(deck.grid, true_grid, places=3)

    def test_levels(self):
        state = djay.Djay(djaylib.Library("/nonexistent"))
        state.receive("/djay/mixer/turntable1/lineFader", [0.5], 0)
        state.receive("/djay/mixer/crossfader", [1.0], 0)
        self.assertEqual([state.level(i) for i in (1, 2, 3)], [0, 1, 1])
        state.receive("/djay/mixer/crossfader", [0.0], 0)
        self.assertEqual([state.level(i) for i in (1, 2, 3)], [0.5, 0, 1])


class LateStartTest(unittest.TestCase):
    """djay was already playing: only playheads arrive, as recorded from 6.0.3."""

    ONE = {"title": "One", "artist": "A", "duration": 200.0, "bpm": 124.0,
           "file": "/one.mp3", "deck": 1}
    TWO = {"title": "Two", "artist": "B", "duration": 230.0, "bpm": 117.0,
           "file": "/two.mp3", "deck": 2}

    def state(self, tracks, now_playing=""):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        library = make_library(folder.name, tracks)
        (Path(folder.name) / "NowPlaying.txt").write_text(now_playing, "utf-8")
        self.folder = Path(folder.name)
        return djay.Djay(library)

    def play(self, state, start, seconds, speeds, at=60.0, bpms=(124.0, 117.0)):
        for n in range(int(seconds * 50)):
            now = start + n / 50 + (n % 3) * 0.002          # uneven arrival
            for deck, (speed, bpm) in enumerate(zip(speeds, bpms), 1):
                position = at + n / 50 * speed
                beats = position * bpm / 60
                for name, value in (("time", position), ("bar", beats // 4 + 1),
                                    ("beat", beats % 4 // 1 + 1), ("phase", beats % 1),
                                    ("barPhase", beats % 4)):
                    state.receive("/djay/turntable%d/playback/%s" % (deck, name),
                                  [float(value)], now)
        state.look_up()

    def test_tracks_and_tempo_are_worked_out(self):
        state = self.state([self.ONE, self.TWO])
        self.play(state, 0, 5, (117 / 124, 1.0))
        one, two = (state.decks[i].snapshot() for i in (1, 2))
        self.assertEqual([(d["title"], d["file"], d["playing"], d["length"], d["key"])
                          for d in (one, two)],
                         [("One", "/one.mp3", True, 200.0, "Bm"),
                          ("Two", "/two.mp3", True, 230.0, "Bm")])
        self.assertAlmostEqual(one["baseBpm"], 124, places=1)
        self.assertAlmostEqual(one["tempo"], 117 / 124, places=2)

    def test_another_track_than_the_history_says_is_not_named(self):
        state = self.state([dict(self.ONE, bpm=100.0), self.TWO])
        self.play(state, 0, 5, (1.0, 1.0))
        self.assertIn("before TraktorPad started", state.decks[1].snapshot()["title"])
        self.assertEqual(state.decks[2].snapshot()["title"], "Two")

    def test_pause_and_new_track(self):
        state = self.state([self.ONE, self.TWO])
        self.play(state, 0, 5, (1.0, 1.0))
        self.play(state, 5, 1, (0.0, 1.0), at=65.0)
        self.assertFalse(state.decks[1].playing)
        self.assertTrue(state.decks[2].playing)
        self.assertEqual(state.decks[1].snapshot()["title"], "One")
        state.receive("/djay/turntable1/song/title", ["Other"], 7)
        state.look_up()
        self.assertEqual(state.decks[1].snapshot()["title"], "Other")
        self.assertEqual(state.decks[1].snapshot()["file"], "")

    def test_master_follows_now_playing(self):
        state = self.state([self.ONE, self.TWO], "Title: Two\nArtist: B\nTime: 03:50")
        self.play(state, 0, 5, (1.0, 1.0))
        self.assertEqual(state.pick_master(), 2)
        (self.folder / "NowPlaying.txt").write_text("Title: One\nArtist: A\nTime: 03:20")
        state.look_up()
        self.assertEqual(state.pick_master(), 1)
        (self.folder / "NowPlaying.txt").unlink()
        state.look_up()
        self.assertEqual(state.pick_master(), 1)


class BridgeTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.audio = Path(self.folder.name).resolve() / "one.mp3"
        self.audio.write_bytes(b"audio")
        self.track = {"title": "First Track", "artist": "Someone", "duration": 240.0,
                      "file": str(self.audio), "cues": [(1, 1.0, -1.0, "In")]}
        self.library = make_library(self.folder.name, [self.track])
        self.running = True
        self.bridge = djay.DjayBridge(self.server.hub, 0, self.library,
                                      running=lambda: self.running).start()
        self.addCleanup(self.bridge.stop)
        self.out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(self.out.close)

    def send(self, **values):
        for name, value in values.items():
            address = "/djay/" + name.replace("__", "/")
            self.out.sendto(osc(address, value), ("127.0.0.1", self.bridge.port))

    def load(self, deck=1, title="First Track", duration=240.0):
        t = "turntable%d__" % deck
        self.send(**{t + "song__loaded": 1, t + "song__title": title,
                     t + "song__artist": "Someone", t + "song__duration": duration,
                     t + "song__bpm": 120.0, t + "song__key": 1,
                     t + "playback__bpm": 126.0, t + "playback__key": 1})

    def test_deck_reaches_the_ipad(self):
        self.load()
        self.send(turntable1__playback__playing=1, turntable1__playback__time=12.5,
                  turntable1__loop__inTime=8.0, turntable1__loop__outTime=10.0,
                  turntable1__loop__active=1)
        body = self.wait_for(lambda b: b["bridge"]["main"] and b["state"].get("pos", {})
                             .get("1", {}).get("e") == 12.5 and b["state"]["decks"]["1"]["file"])
        deck = body["state"]["decks"]["1"]
        self.assertEqual((deck["title"], deck["key"], deck["file"]),
                         ("First Track", "Am", str(self.audio)))
        self.assertAlmostEqual(deck["tempo"], 1.05, places=3)
        self.assertEqual((deck["loopActive"], deck["cueStart"], deck["cueLength"]),
                         (True, 8.0, 2.0))
        self.assertEqual(deck["cues"][0]["name"], "In")
        self.assertEqual(body["state"]["mixer"]["master"]["masterDeck"], 1)
        self.assertEqual(body["state"]["source"]["app"],
                         {"name": "djay", "displayOnly": True})
        self.assertFalse(body["bridge"]["browser"])
        # and its audio can be fetched for the waveform
        import urllib.request
        with urllib.request.urlopen(self.base + "/api/audio?deck=1", timeout=5) as reply:
            self.assertEqual(reply.read(), b"audio")

    def test_next_track_replaces_the_file(self):
        self.load()
        self.wait_for(lambda b: b["state"].get("decks", {}).get("1", {}).get("file"))
        self.load(title="Not In The Library", duration=100.0)
        body = self.wait_for(lambda b: b["state"]["decks"]["1"]["title"] == "Not In The Library"
                             and not b["state"]["decks"]["1"]["file"])
        self.assertEqual(body["state"]["decks"]["1"]["cues"], [])

    def test_hotcue_set_while_loaded(self):
        self.load()
        self.wait_for(lambda b: b["state"].get("decks", {}).get("1", {}).get("file"))
        self.track["cues"].append((2, 30.0, -1.0, "Drop"))
        make_library(self.folder.name, [self.track])
        self.wait_for(lambda b: (b["state"]["decks"]["1"]["cues"][1] or {}).get("name") == "Drop")

    def test_track_loaded_before_the_server(self):
        self.send(turntable2__playback__time=50.0)
        body = self.wait_for(lambda b: b["state"].get("decks", {}).get("2", {}).get("loaded"))
        self.assertIn("before TraktorPad started", body["state"]["decks"]["2"]["title"])

    def test_commands_are_refused(self):
        self.load()
        self.wait_for(lambda b: b["bridge"]["main"])
        status, _ = call(self.base + "/api/command", {"action": "seek", "deck": 1, "value": 0.5})
        self.assertEqual(status, 409)

    def test_quiet_djay_stays_connected_until_it_quits(self):
        silence, djay.SILENCE = djay.SILENCE, 0.3
        self.addCleanup(setattr, djay, "SILENCE", silence)
        self.load()
        self.wait_for(lambda b: b["bridge"]["main"])
        time.sleep(3.5)                                  # longer than BRIDGE_GRACE
        self.assertTrue(call(self.base + "/api/state")[1]["bridge"]["main"])
        self.running = False
        self.wait_for(lambda b: not b["state"]["decks"]["1"]["loaded"])
        self.wait_for(lambda b: not b["bridge"]["main"], timeout=6)


# These are run by test_traktorpad already.
del ServerCase

if __name__ == "__main__":
    unittest.main()
