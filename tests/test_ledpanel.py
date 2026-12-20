"""LED panel: deck choice, drawing, the serial protocol, and analysis on the Mac.

    python3 -m unittest discover tests
"""

import math
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import analyze  # noqa: E402
import ledpanel  # noqa: E402
import spectrum  # noqa: E402
import traktorpad  # noqa: E402
from simulator import Simulator  # noqa: E402


def state(master=1, levels=None, decks=None):
    decks = decks or {
        "1": {"loaded": True, "playing": True, "title": "One", "artist": "A"},
        "2": {"loaded": True, "playing": True, "title": "Two", "artist": "B"},
    }
    return {"decks": decks, "pos": {},
            "mixer": {"master": {"masterDeck": master},
                      "levels": levels or {"1": 1.0, "2": 0.0}}}


class DeckChoice(unittest.TestCase):
    def test_master_deck_when_audible(self):
        self.assertEqual(ledpanel.preferred_deck(state(master=1)), 1)

    def test_loudest_deck_when_master_is_silent(self):
        s = state(master=1, levels={"1": 0.0, "2": 0.8})
        self.assertEqual(ledpanel.preferred_deck(s), 2)

    def test_nothing_loaded(self):
        self.assertIsNone(ledpanel.preferred_deck(state(decks={"1": {"loaded": False}})))

    def test_a_switch_waits_for_the_hold(self):
        chooser = ledpanel.DeckChooser(hold=2.0)
        self.assertEqual(chooser.choose(state(master=1), 0.0), 1)
        crossfaded = state(master=2, levels={"1": 0.5, "2": 1.0})
        self.assertEqual(chooser.choose(crossfaded, 1.0), 1)
        self.assertEqual(chooser.choose(crossfaded, 2.5), 1)
        self.assertEqual(chooser.choose(crossfaded, 3.1), 2)

    def test_a_brief_flick_does_not_switch(self):
        chooser = ledpanel.DeckChooser(hold=2.0)
        chooser.choose(state(master=1), 0.0)
        chooser.choose(state(master=2, levels={"1": 0.0, "2": 1.0}), 1.0)
        chooser.choose(state(master=1), 2.0)
        self.assertEqual(chooser.choose(state(master=2, levels={"1": 0.0, "2": 1.0}), 3.5), 1)

    def test_unloading_the_shown_deck_switches_at_once(self):
        chooser = ledpanel.DeckChooser(hold=2.0)
        chooser.choose(state(master=1), 0.0)
        s = state(master=2, levels={"1": 0.0, "2": 1.0})
        s["decks"]["1"] = {"loaded": False}
        self.assertEqual(chooser.choose(s, 0.1), 2)

    def test_fixed_deck(self):
        self.assertEqual(ledpanel.DeckChooser(fixed=2).choose(state(master=1), 0), 2)


class Drawing(unittest.TestCase):
    def test_serpentine_columns_corners(self):
        order = ledpanel.led_order(32, 8)
        self.assertEqual(len(order), 256)
        self.assertEqual(order[0], (0, 0))
        self.assertEqual(order[7], (0, 7))
        self.assertEqual(order[8], (1, 7))
        self.assertEqual(order[255], (31, 0))
        self.assertEqual(len(set(order)), 256)

    def test_flip_and_other_layouts_cover_every_pixel(self):
        for layout in ledpanel.LAYOUTS:
            for flip in (False, True):
                self.assertEqual(len(set(ledpanel.led_order(32, 8, layout, flip))), 256)
        self.assertEqual(ledpanel.led_order(32, 8, flip=True)[0], (31, 7))

    def test_strip_order_follows_the_mapping(self):
        frame = ledpanel.Frame()
        frame.set(1, 7, (1, 2, 3))
        strip = ledpanel.to_strip(frame, ledpanel.led_order(32, 8))
        self.assertEqual(strip[8 * 3:8 * 3 + 3], b"\x01\x02\x03")

    def test_font_has_every_printable_ascii_glyph(self):
        for code in range(32, 127):
            self.assertEqual(len(ledpanel.FONT[chr(code)]), 5)

    def test_accents_fall_back_to_their_letter(self):
        self.assertEqual(ledpanel.plain_text("Őrült Bálint – Ünnep"), "Orult Balint - Unnep")
        self.assertEqual(ledpanel.text_columns("ő"), ledpanel.text_columns("o"))
        self.assertEqual(ledpanel.plain_text("東京"), "??")

    def test_artist_and_title_in_their_own_colours(self):
        columns, colors = ledpanel.title_text("Ab", "Cd", "Deck A")
        self.assertEqual(columns, ledpanel.text_columns("Ab - Cd"))
        self.assertEqual(len(colors), len(columns))
        artist = colors[:len(ledpanel.text_columns("Ab"))]
        title = colors[-len(ledpanel.text_columns("Cd")):]
        self.assertEqual(artist[0], ledpanel.hue_color(ledpanel.ARTIST_HUES[0]))
        self.assertEqual(title[-1], ledpanel.hue_color(ledpanel.TITLE_HUES[1]))
        self.assertTrue(set(artist).isdisjoint(title))
        self.assertTrue(all(min(c) == 0 for c in artist + title))     # saturated, never white
        self.assertEqual(ledpanel.title_text("", "", "Deck B")[0], ledpanel.text_columns("Deck B"))

    def test_waveform_view(self):
        deck = {"loaded": True, "playing": True, "length": 200.0, "baseBpm": 120.0,
                "gridOffset": 0, "_index": 1,
                "cues": [{"pos": 60.25, "type": 0, "length": 0}]}
        # A steady full-scale kick everywhere.
        wave = (150, bytes([255, 40, 10]) * (200 * 150))
        frame = ledpanel.Frame()
        ledpanel.draw_waveform(frame, deck, wave, 60.0)
        ledpanel.draw_progress(frame, deck, 60.0, 0.0)
        x = ledpanel.PLAYHEAD_COLUMN
        self.assertEqual(frame.get(x, 3), ledpanel.PLAYHEAD)
        self.assertEqual(frame.get(x + 1, 0), ledpanel.CUE_COLORS[0])   # hotcue just ahead
        red, green, blue = frame.get(x + 3, 6)
        self.assertGreater(red, green + blue)                            # bass is red
        lit = [frame.get(c, 7) != (0, 0, 0) for c in range(32)]
        self.assertEqual(lit.index(False), 10)                           # 60 s of 200 s

    def test_progress_bar_flashes_red_near_the_end(self):
        deck = {"loaded": True, "playing": True, "length": 100.0, "_index": 1}
        frames = []
        for now in (0.0, 0.3):
            frame = ledpanel.Frame()
            ledpanel.draw_progress(frame, deck, 90.0, now)
            frames.append(frame.get(28, 7))
        self.assertEqual(frames[0], ledpanel.ENDING)
        self.assertNotEqual(frames[0], frames[1])

    def test_playhead_moves_between_updates(self):
        deck = {"loaded": True, "playing": True, "tempo": 1.0, "length": 300}
        playhead = ledpanel.Playhead()
        playhead.update(deck, 10.0, 100.0)
        self.assertAlmostEqual(playhead.position(deck, 100.5), 10.5, places=3)
        deck["playing"] = False
        self.assertAlmostEqual(playhead.position(deck, 100.5), 10.0, places=3)


def write_wav(path, seconds, tone_hz, rate=22050):
    samples = array("h", (int(20000 * math.sin(2 * math.pi * tone_hz * i / rate))
                          for i in range(int(seconds * rate))))
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(samples.tobytes())


class Analysis(unittest.TestCase):
    def test_pack_round_trip(self):
        blob = analyze.pack(150, bytes(range(9)))
        self.assertEqual(blob[:4], struct.pack("<I", analyze.MAGIC))
        self.assertEqual(analyze.unpack(blob), (150, bytes(range(9))))
        self.assertIsNone(analyze.unpack(b"nope"))

    def test_bands_follow_the_frequency(self):
        rate = 22050
        for hz, band in ((60, 0), (8000, 2)):
            samples = array("h", (int(20000 * math.sin(2 * math.pi * hz * i / rate))
                                  for i in range(rate)))
            bps, data = analyze.unpack(analyze.analyze_samples(samples, rate))
            self.assertEqual(bps, 150)
            self.assertEqual(len(data), 150 * 3)
            middle = data[75 * 3:75 * 3 + 3]
            self.assertEqual(max(range(3), key=lambda b: middle[b]), band, (hz, list(middle)))

    @unittest.skipUnless(shutil.which("afconvert"), "needs macOS afconvert")
    def test_analyzer_fills_the_cache(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        audio = folder / "tone.wav"
        write_wav(audio, 2.0, 440)
        target = traktorpad.cache_file_for(audio, folder / "cache")
        analyzer = analyze.Analyzer(log=lambda *_: None)
        self.addCleanup(analyzer.stop)
        analyzer.request(audio, target)
        deadline = time.monotonic() + 20
        while not target.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        bps, data = analyze.unpack(target.read_bytes())
        self.assertEqual(len(data) // 3, 300)

    @unittest.skipUnless(shutil.which("afconvert"), "needs macOS afconvert")
    def test_unreadable_file_is_reported_once(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        audio = folder / "broken.mp3"
        audio.write_bytes(b"not audio at all" * 100)
        messages = []
        analyzer = analyze.Analyzer(log=messages.append)
        self.addCleanup(analyzer.stop)
        target = folder / "x.wave"
        analyzer.request(audio, target)
        deadline = time.monotonic() + 10
        while not messages and time.monotonic() < deadline:
            time.sleep(0.05)
        analyzer.request(audio, target)
        time.sleep(0.3)
        self.assertEqual(len(messages), 1)
        self.assertFalse(target.exists())


class FakeBoard(threading.Thread):
    """The sketch's protocol, on the other end of a pseudo-terminal."""

    def __init__(self, fd, size):
        super().__init__(daemon=True)
        self.fd = fd
        self.size = size
        self.frames = []
        self.stopping = False

    def run(self):
        buffer = b""
        while not self.stopping:
            try:
                buffer += os.read(self.fd, 4096)
            except BlockingIOError:
                time.sleep(0.005)
                continue
            except OSError:
                return
            while True:
                start = buffer.find(b"\xaa\x55")
                if start < 0 or len(buffer) < start + 3 + self.size:
                    break
                self.frames.append((buffer[start + 2], buffer[start + 3:start + 3 + self.size]))
                buffer = buffer[start + 3 + self.size:]
                os.write(self.fd, b"K")


class Serial(unittest.TestCase):
    def test_frames_reach_the_board_in_strip_order(self):
        import tty
        board_fd, host_fd = os.openpty()
        tty.setraw(board_fd)
        os.set_blocking(board_fd, False)
        host_name = os.ttyname(host_fd)
        board = FakeBoard(board_fd, 256 * 3)
        board.start()
        self.addCleanup(os.close, board_fd)
        self.addCleanup(setattr, board, "stopping", True)

        order = ledpanel.led_order(32, 8)
        out = ledpanel.SerialOut(host_name, order, brightness=0.5, log=lambda *_: None,
                                 settle=0)
        self.addCleanup(out.close)
        frame = ledpanel.Frame()
        frame.set(0, 7, (9, 8, 7))
        for _ in range(3):
            out.show(frame)
            time.sleep(0.05)
        frame.set(31, 0, (1, 1, 1))
        out.show(frame)
        deadline = time.monotonic() + 3
        while len(board.frames) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        for _ in range(3):
            out.show(None)                            # idle: nothing is sent
            time.sleep(0.05)
        self.assertEqual(len(board.frames), 2)        # the unchanged frame was not resent
        out.show(frame)                               # after idle, sent again at once
        deadline = time.monotonic() + 3
        while len(board.frames) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        os.close(host_fd)

        self.assertEqual(len(board.frames), 3)
        brightness, pixels = board.frames[-1]
        self.assertEqual(brightness, 128)
        self.assertEqual(pixels[7 * 3:7 * 3 + 3], b"\x09\x08\x07")
        self.assertEqual(pixels[255 * 3:], b"\x01\x01\x01")


class Capture:
    def __init__(self):
        self.frame = None

    def show(self, frame):
        self.frame = frame

    def close(self):
        pass


@unittest.skipUnless(shutil.which("afconvert"), "needs macOS afconvert")
class WithSimulator(unittest.TestCase):
    def test_title_then_waveform_for_the_master_deck(self):
        cache = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, cache, True)
        server = traktorpad.Server(("127.0.0.1", 0), cache_dir=cache)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        simulator = Simulator("http://127.0.0.1:%d" % server.server_address[1])
        simulator.start()
        self.addCleanup(simulator.stop)

        capture = Capture()
        analyzer = analyze.Analyzer(log=lambda *_: None)
        self.addCleanup(analyzer.stop)
        panel = ledpanel.LedPanel(server.hub, capture, cache, analyzer=analyzer,
                                  resolve=traktorpad.resolve_track_path,
                                  cache_file_for=traktorpad.cache_file_for,
                                  log=lambda *_: None, mode="waveform")
        panel.start()
        self.addCleanup(panel.stop)

        deadline = time.monotonic() + 5
        while panel.shown is None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIsNotNone(panel.shown)
        self.assertEqual(panel.shown[0], 1)                    # the master deck
        deck = server.hub.state["decks"]["1"]
        self.assertEqual(panel.shown[2], deck["title"])

        deadline = time.monotonic() + 60
        while not panel.waves and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(panel.waves, "the waveform was never analysed")
        panel.title_started -= 1000                            # skip the title
        time.sleep(0.2)
        frame = capture.frame
        column = [frame.get(ledpanel.PLAYHEAD_COLUMN, y) for y in range(7)]
        self.assertTrue(all(c in (ledpanel.PLAYHEAD, ledpanel.PLAYHEAD_DIM) for c in column))

    def test_spectrum_of_the_playing_deck(self):
        server = traktorpad.Server(("127.0.0.1", 0), cache_dir=tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, server.cache_dir, True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        simulator = Simulator("http://127.0.0.1:%d" % server.server_address[1])
        simulator.start()
        self.addCleanup(simulator.stop)

        capture = Capture()
        panel = ledpanel.LedPanel(server.hub, capture, server.cache_dir,
                                  resolve=traktorpad.resolve_track_path,
                                  log=lambda *_: None)
        panel.start()
        self.addCleanup(panel.stop)

        deadline = time.monotonic() + 30
        while not panel.audio.ready and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(panel.audio.ready, "the track was never decoded")
        panel.title_started -= 1000                            # skip the title
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            time.sleep(0.1)
            frame = capture.frame
            if frame and any(frame.get(x, y) != (0, 0, 0)
                             for x in range(32) for y in (0, 1, 6, 7)):
                break
        else:
            self.fail("no bars beyond the middle line")


class FakeHub:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"decks": {}, "pos": {}, "mixer": {}}
        self.online = False

    def bridges(self):
        return {"main": self.online}


class Idle(unittest.TestCase):
    def panel(self):
        hub = FakeHub()
        audio = spectrum.AudioCache(decode=lambda path: (tone(0, 0, 0.1), spectrum.RATE))
        return hub, ledpanel.LedPanel(hub, Capture(), tempfile.gettempdir(), audio=audio,
                                      log=lambda *_: None)

    def test_quiet_while_traktor_is_away(self):
        hub, panel = self.panel()
        self.assertIsNone(panel.render(10.0))

    def test_frames_while_a_deck_plays_and_quiet_soon_after_it_stops(self):
        hub, panel = self.panel()
        hub.online = True
        hub.state["decks"] = {"1": {"loaded": True, "playing": False, "title": "T"}}
        self.assertIsNone(panel.render(0.0))
        hub.state["decks"]["1"]["playing"] = True
        self.assertIsNotNone(panel.render(0.1))
        self.assertIsNotNone(panel.shown)                  # the title has started
        hub.state["decks"]["1"]["playing"] = False
        self.assertIsNotNone(panel.render(0.1 + ledpanel.IDLE_AFTER * 0.9))
        self.assertIsNone(panel.render(0.2 + ledpanel.IDLE_AFTER))
        self.assertIsNone(panel.shown)                     # title again on the next start


def tone(left_hz, right_hz, seconds=1.0, rate=spectrum.RATE):
    out = array("h")
    for i in range(int(seconds * rate)):
        t = i / rate
        out.append(int(32000 * math.sin(2 * math.pi * left_hz * t)) if left_hz else 0)
        out.append(int(32000 * math.sin(2 * math.pi * right_hz * t)) if right_hz else 0)
    return out


def band_of(analyser, hz):
    return next(i for i in range(len(analyser.bands))
                if analyser.edges[i] <= hz < analyser.edges[i + 1])


class Spectrum(unittest.TestCase):
    def setUp(self):
        self.analyser = spectrum.Spectrum()

    def test_fft_matches_the_definition(self):
        n = 16
        signal = [math.sin(i * 0.7) + 0.3 * math.cos(i * 2.1) for i in range(n)]
        re, im = list(signal), [0.0] * n
        spectrum.fft(re, im, spectrum._plan(n))
        for k in range(n):
            want = sum(x * complex(math.cos(-2 * math.pi * k * i / n),
                                   math.sin(-2 * math.pi * k * i / n))
                       for i, x in enumerate(signal))
            self.assertAlmostEqual(re[k], want.real, places=9)
            self.assertAlmostEqual(im[k], want.imag, places=9)

    def test_channels_are_kept_apart(self):
        left, right = self.analyser.analyse(tone(1000, 100), 0.5)
        self.assertEqual(left.index(max(left)), band_of(self.analyser, 1000))
        # In the bass a band is narrower than an FFT bin: allow its neighbour.
        self.assertLessEqual(abs(right.index(max(right)) - band_of(self.analyser, 100)), 1)
        self.assertGreater(max(left), -3)                  # a full-scale sine is ~0 dB
        self.assertLess(left[band_of(self.analyser, 100)], max(left) - 40)
        self.assertLess(right[band_of(self.analyser, 1000)], max(right) - 40)

    def test_silence_and_the_track_edges(self):
        left, right = self.analyser.analyse(tone(0, 0), 0.5)
        self.assertEqual(max(left + right), -120.0)
        # Before the start and past the end there is nothing to read, without errors.
        self.analyser.analyse(tone(440, 440), 0.0)
        self.analyser.analyse(tone(440, 440), 99.0)

    def test_bars_jump_up_and_fall_back(self):
        meter = spectrum.Meter()
        loud = ([0.0] * 32, [0.0] * 32)
        bars = meter.update(loud, 0.0)
        self.assertEqual(bars[0][5], 1.0)
        bars = meter.update(None, 0.2)
        self.assertAlmostEqual(bars[0][5], 1 - spectrum.FALL * 0.2)
        for i in range(30):
            bars = meter.update(None, 0.25 + i * 0.1)
        self.assertEqual(bars[1][5], 0.0)

    def test_drawing(self):
        silent = [[0.0] * 32] * 2
        frame = ledpanel.Frame()
        spectrum.draw_spectrum(frame, silent)
        for x in range(32):
            for y in range(8):
                lit = frame.get(x, y) != (0, 0, 0)
                self.assertEqual(lit, y in (3, 4), (x, y))    # only the middle line
        red, green, blue = frame.get(0, 3)
        self.assertGreater(red, green + blue)                 # bass end is red

        full = [[1.0] * 32] * 2
        frame = ledpanel.Frame()
        spectrum.draw_spectrum(frame, full)
        self.assertTrue(all(frame.get(x, y) != (0, 0, 0) for x in range(32) for y in range(8)))
        red, green, blue = frame.get(31, 0)
        self.assertGreater(blue, green)                        # treble end is violet

        # Left channel only: bars above the middle, nothing below it.
        one_side = [[1.0] * 32, [0.0] * 32]
        frame = ledpanel.Frame()
        spectrum.draw_spectrum(frame, one_side)
        self.assertNotEqual(frame.get(10, 0), (0, 0, 0))
        self.assertEqual(frame.get(10, 7), (0, 0, 0))

        frame = ledpanel.Frame()
        spectrum.draw_spectrum(frame, silent, ending=True)
        self.assertEqual(frame.get(20, 3), spectrum._scale(spectrum.ENDING, spectrum.BASELINE))


    def test_audio_cache_decodes_once_and_keeps_the_newest(self):
        calls = []

        def decode(path):
            calls.append(path)
            return tone(440, 440, 0.1), spectrum.RATE

        cache = spectrum.AudioCache(keep=2, decode=decode, log=lambda *_: None)
        for name in ("a", "b", "c"):
            path = Path("/x/" + name)
            self.assertIsNone(cache.get(path))
            deadline = time.monotonic() + 2
            while cache.get(path) is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(cache.get(path))
        self.assertEqual(len(calls), 3)
        self.assertEqual(list(cache.ready), [Path("/x/b"), Path("/x/c")])

    def test_audio_cache_reports_a_failure_once(self):
        logged = []

        def decode(path):
            raise RuntimeError("nope")

        cache = spectrum.AudioCache(decode=decode, log=logged.append)
        for _ in range(3):
            cache.get("/x/broken")
            time.sleep(0.05)
        self.assertEqual(len(logged), 1)

    def test_stereo_decode(self):
        if not shutil.which("afconvert"):
            self.skipTest("needs macOS afconvert")
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        path = os.path.join(directory, "mono.wav")
        with wave.open(path, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(44100)
            out.writeframes(array("h", [1000, -1000] * 2205).tobytes())
        samples, rate = analyze.decode(path, spectrum.RATE, 2)
        self.assertEqual(rate, spectrum.RATE)
        self.assertEqual(samples[0::2], samples[1::2])     # mono goes to both sides
        self.assertAlmostEqual(len(samples) / 2 / rate, 0.1, places=2)


if __name__ == "__main__":
    unittest.main()
