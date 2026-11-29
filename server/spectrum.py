"""A stereo spectrum analyser for the LED panel, in the style of an old hi-fi preamp.

Traktor does not hand its audio to anyone, so the spectrum is computed from the
track file itself: the file is decoded to stereo once, in the background, and
every frame takes an FFT of the audio just behind the playhead.

    rows 0-3   left channel, bars growing up from the middle
    rows 4-7   right channel, bars growing down from the middle

32 bands from bass (left, red) to treble (right, violet), with bars that jump up
and fall back. The two middle rows never go dark: they are the "horizontal
line", and they flash red in the last seconds of the track.

Pure standard library: a 2048-point FFT in Python takes under 2 ms.
"""

import math
import threading
from pathlib import Path

import analyze

RATE = 32000                # decode rate: bands up to 16 kHz
FFT_SIZE = 2048             # 64 ms window, 15.6 Hz per bin
BANDS = 32
LOW_HZ = 32
HIGH_HZ = 16000
TILT_DB_PER_OCTAVE = 2.0    # lift the treble so a typical mix looks level
RANGE_DB = 30.0             # the height of a bar
CEILING_FALL_DB = 2.0       # per second: the auto gain follows a quiet passage
CEILING_MIN_DB = -45.0
FALL = 2.5                  # bar heights per second
BASELINE = 0.12             # brightness of the middle rows in silence
KEEP_TRACKS = 2             # decoded tracks kept in memory (~40 MB each)


# ---------------------------------------------------------------------------
# FFT


def _plan(n):
    bits = n.bit_length() - 1
    swaps = []
    for i in range(n):
        j = int(format(i, "0%db" % bits)[::-1], 2)
        if i < j:
            swaps.append((i, j))
    stages = []
    size = 2
    while size <= n:
        half = size // 2
        twiddles = [(math.cos(2 * math.pi * k / size), -math.sin(2 * math.pi * k / size))
                    for k in range(half)]
        stages.append((size, half, twiddles))
        size *= 2
    return swaps, stages


def fft(re, im, plan):
    """In-place radix-2 FFT of re + j*im (lists of floats, power-of-two length)."""
    swaps, stages = plan
    n = len(re)
    for i, j in swaps:
        re[i], re[j] = re[j], re[i]
        im[i], im[j] = im[j], im[i]
    for size, half, twiddles in stages:
        for k in range(half):
            wr, wi = twiddles[k]
            for a in range(k, n, size):
                b = a + half
                xr = re[b]
                xi = im[b]
                tr = wr * xr - wi * xi
                ti = wr * xi + wi * xr
                ar = re[a]
                ai = im[a]
                re[b] = ar - tr
                im[b] = ai - ti
                re[a] = ar + tr
                im[a] = ai + ti


class Spectrum:
    """Band levels (dB, full-scale sine = 0) of both channels at a point in the track."""

    def __init__(self, rate=RATE, size=FFT_SIZE, bands=BANDS, low=LOW_HZ, high=HIGH_HZ):
        self.rate = rate
        self.size = size
        self.plan = _plan(size)
        self.window = [0.5 - 0.5 * math.cos(2 * math.pi * i / size) for i in range(size)]
        # A Hann-windowed full-scale sine peaks at 32768 * size / 4.
        self.reference = (32768 * size / 4) ** 2
        bin_hz = rate / size
        high = min(high, rate / 2 * 0.98)
        edges = [low * (high / low) ** (i / bands) for i in range(bands + 1)]
        self.edges = edges
        self.bands = []         # (first bin, last bin + 1, gain) per band
        for i in range(bands):
            first = max(1, int(math.ceil(edges[i] / bin_hz)))
            last = int(math.ceil(edges[i + 1] / bin_hz))
            if last <= first:
                # Narrower than a bin (the bass): use the bin nearest its centre.
                first = max(1, int(round(math.sqrt(edges[i] * edges[i + 1]) / bin_hz)))
                last = first + 1
            centre = math.sqrt(edges[i] * edges[i + 1])
            tilt = TILT_DB_PER_OCTAVE * math.log2(centre / 1000)
            self.bands.append((first, last, 10 ** (tilt / 10) / self.reference))

    def analyse(self, samples, position):
        """samples: interleaved stereo int16 array at self.rate; position in seconds.

        Returns (left, right): lists of band levels in dB.
        """
        n = self.size
        frames = len(samples) // 2
        end = int(position * self.rate)
        start = end - n
        lo = max(0, start)
        hi = min(frames, end)
        re = [0.0] * n
        im = [0.0] * n
        if hi > lo:
            window = self.window
            offset = lo - start
            left = samples[2 * lo:2 * hi:2]
            right = samples[2 * lo + 1:2 * hi:2]
            for i in range(hi - lo):
                w = window[offset + i]
                re[offset + i] = left[i] * w
                im[offset + i] = right[i] * w
        fft(re, im, self.plan)

        # Both channels from one complex FFT: left went in as the real part, right
        # as the imaginary part, and X[k], conj(X[n-k]) separate them again.
        half = n // 2
        power_l = [0.0] * half
        power_r = [0.0] * half
        for k in range(1, half):
            ar, ai = re[k], im[k]
            br, bi = re[n - k], im[n - k]
            lr = ar + br
            li = ai - bi
            rr = ai + bi
            ri = br - ar
            power_l[k] = (lr * lr + li * li) * 0.25
            power_r[k] = (rr * rr + ri * ri) * 0.25

        out_l = []
        out_r = []
        for first, last, gain in self.bands:
            pl = sum(power_l[first:last]) * gain
            pr = sum(power_r[first:last]) * gain
            out_l.append(10 * math.log10(pl) if pl > 1e-12 else -120.0)
            out_r.append(10 * math.log10(pr) if pr > 1e-12 else -120.0)
        return out_l, out_r


# ---------------------------------------------------------------------------
# Meter ballistics


class Meter:
    """Turns band levels into bar heights (0..1) that jump up and fall back."""

    def __init__(self, bands=BANDS):
        self.bars = [[0.0] * bands, [0.0] * bands]
        self.ceiling = CEILING_MIN_DB
        self.last = None

    def update(self, levels, now):
        """levels: (left, right) dB lists, or None for silence."""
        dt = 0.0 if self.last is None else max(0.0, min(now - self.last, 0.5))
        self.last = now
        if levels:
            loudest = max(max(levels[0]), max(levels[1]))
            self.ceiling = max(loudest, self.ceiling - CEILING_FALL_DB * dt, CEILING_MIN_DB)
        floor = self.ceiling - RANGE_DB
        for side in (0, 1):
            bars = self.bars[side]
            for i in range(len(bars)):
                target = 0.0
                if levels:
                    target = min(1.0, max(0.0, (levels[side][i] - floor) / RANGE_DB))
                if target >= bars[i]:
                    bars[i] = target
                else:
                    bars[i] = max(target, bars[i] - FALL * dt)
        return self.bars


# ---------------------------------------------------------------------------
# Drawing


def rainbow(position):
    """Fully saturated colour from red (0) through the rainbow to violet (1)."""
    h = position * 0.8 * 6
    i = int(h) % 6
    f = h - int(h)
    q = int(255 * (1 - f))
    t = int(255 * f)
    return [(255, t, 0), (q, 255, 0), (0, 255, t), (0, q, 255), (t, 0, 255), (255, 0, q)][i]


def _scale(color, k):
    return tuple(int(c * k) for c in color)


ENDING = (255, 0, 0)


def draw_spectrum(frame, bars, ending=False):
    """Left channel above the middle, right below; `ending` turns the middle line red."""
    half = frame.height // 2
    count = len(bars[0])
    for x in range(min(frame.width, count)):
        hue = x / max(1, count - 1)
        for side in (0, 1):
            level = bars[side][x] * half
            for segment in range(half):
                y = half - 1 - segment if side == 0 else half + segment
                # The outer segments lean a little further round the rainbow.
                color = rainbow(min(1.0, hue + segment * 0.05))
                lit = min(1.0, max(0.0, level - segment))
                if segment == 0:
                    lit = max(lit, BASELINE)
                    if ending:
                        color = ENDING
                if lit > 0:
                    frame.set(x, y, _scale(color, lit))


# ---------------------------------------------------------------------------
# Decoded audio


class AudioCache:
    """Decodes tracks to stereo in the background and keeps the last few in memory."""

    def __init__(self, rate=RATE, keep=KEEP_TRACKS, log=print, decode=None):
        self.rate = rate
        self.keep = keep
        self.log = log
        self.decode = decode or (lambda path: analyze.decode(path, rate, 2))
        self.lock = threading.Lock()
        self.ready = {}             # path -> interleaved int16 array, oldest first
        self.loading = set()
        self.failed = set()

    def get(self, path):
        """The decoded samples, or None while they are being decoded (or never will be)."""
        if path is None:
            return None
        path = Path(path)
        with self.lock:
            samples = self.ready.get(path)
            if samples is not None:
                self.ready[path] = self.ready.pop(path)     # most recently used last
                return samples
            if path in self.loading or path in self.failed:
                return None
            self.loading.add(path)
        threading.Thread(target=self._load, args=(path,), daemon=True).start()
        return None

    def _load(self, path):
        try:
            samples, rate = self.decode(path)
            if rate != self.rate:
                raise RuntimeError("decoded at %d Hz instead of %d" % (rate, self.rate))
            with self.lock:
                self.ready[path] = samples
                while len(self.ready) > self.keep:
                    self.ready.pop(next(iter(self.ready)))
        except Exception as error:      # noqa: BLE001 - the panel must keep running
            with self.lock:
                self.failed.add(path)
            self.log("[led] no spectrum for %s: %s" % (path.name, error))
        finally:
            with self.lock:
                self.loading.discard(path)
