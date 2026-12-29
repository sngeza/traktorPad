"""Read-only access to djay Pro's media library.

djay's OSC output has no file path and no hotcues, and says nothing about a
track that was loaded before we listened. All of that is in the library,
~/Music/djay/djay Media Library.djayMediaLibrary/MediaLibrary.db: a SQLite
database (YapDatabase) whose records are blobs in Algoriddim's own "TSAF"
format. The format is undocumented; what is here was worked out from the
library of djay Pro 6.0.3. Anything it does not understand raises ValueError
and the track is shown without a waveform or hotcues.

The database is opened read-only. djay may be running and writing to it.
"""

import re
import sqlite3
import struct
import unicodedata
from pathlib import Path
from urllib.parse import quote

LIBRARY = Path.home() / "Music" / "djay" / "djay Media Library.djayMediaLibrary" / "MediaLibrary.db"

MAX_CUES = 8
# djay rounds durations differently in OSC and in the library.
DURATION_TOLERANCE = 1.0


# -- TSAF records -------------------------------------------------------------


def parse_tsaf(blob):
    """Decode one record into dicts, lists and scalars."""
    try:
        if blob[:4] != b"TSAF":
            raise ValueError("not a TSAF record")
        return _Tsaf(blob).value()
    except (IndexError, struct.error, RecursionError) as error:
        raise ValueError("damaged TSAF record: %s" % error)


class _Tsaf:
    """Tag-value stream. Objects are (value, key) pairs, value first.

    Strings are stored once and referred to by their order of appearance.
    Numbers and counts are aligned to their own size within the record.
    """

    def __init__(self, blob):
        self.blob = blob
        self.at = 0x14                  # after the header
        self.strings = []

    def number(self, code, size):
        self.at = (self.at + size - 1) // size * size
        result = struct.unpack_from("<" + code, self.blob, self.at)[0]
        self.at += size
        return result

    def byte(self):
        self.at += 1
        return self.blob[self.at - 1]

    def value(self):
        start = self.at
        tag = self.byte()
        if tag == 0x00:                                     # nil
            return None
        if tag == 0x02:                                     # an earlier object
            self.byte()
            return None
        if tag == 0x05:                                     # an earlier string
            return self.strings[self.byte()]
        if tag == 0x08:
            end = self.blob.index(b"\0", self.at)
            text = self.blob[self.at:end].decode("utf-8", "replace")
            self.at = end + 1
            self.strings.append(text)
            return text
        if tag in (0x0a, 0x0b, 0x0c, 0x1a):                 # arrays and sets
            return [self.value() for _ in range(self.number("I", 4))]
        if tag == 0x0d:
            return True
        if tag == 0x0e:
            return False
        if tag == 0x0f:
            return self.byte()
        if tag == 0x13:
            return self.number("f", 4)
        if tag == 0x15:                                     # data, padded to 4
            size = self.number("I", 4)
            data = self.blob[self.at:self.at + size]
            self.at += (size + 3) // 4 * 4
            return data
        if tag == 0x21:                                     # URL and its base
            text = self.value()
            self.value()
            return text
        if tag == 0x2b:
            entry = {"class": self.value()}
            while self.blob[self.at] != 0:
                item = self.value()
                entry[self.value()] = item
            self.at += 1
            return entry
        if tag == 0x2d:
            return 1
        if tag == 0x2e:
            return 0
        if tag == 0x30:                                     # date
            return self.number("d", 8)
        raise ValueError("unknown TSAF tag 0x%02x at 0x%x" % (tag, start))


def bookmark_path(data):
    """The path inside a macOS bookmark, as it was when the bookmark was made."""
    try:
        if data[:4] != b"book":
            return None
        base = struct.unpack_from("<I", data, 12)[0]

        def item(offset):
            size = struct.unpack_from("<I", data, base + offset)[0]
            start = base + offset + 8
            return data[start:start + size]

        toc = base + struct.unpack_from("<I", data, base)[0]
        for n in range(struct.unpack_from("<I", data, toc + 16)[0]):
            key, offset = struct.unpack_from("<II", data, toc + 20 + 12 * n)
            if key == 0x1004:                               # path components
                parts = struct.iter_unpack("<I", item(offset))
                return "/" + "/".join(item(p[0]).decode("utf-8") for p in parts)
    except (struct.error, UnicodeDecodeError, IndexError):
        pass
    return None


def hotcues(user_data):
    """djay's cue points as the eight slots the iPad draws."""
    slots = [None] * MAX_CUES
    for cue in (user_data or {}).get("cuePoints") or []:
        if not isinstance(cue, dict):
            continue
        number, time = cue.get("number"), cue.get("time")
        if not isinstance(number, int) or not 1 <= number <= MAX_CUES:
            continue
        if not isinstance(time, (int, float)) or time < 0:
            continue
        end = cue.get("endTime")
        length = end - time if isinstance(end, (int, float)) and end > time else 0
        slots[number - 1] = {"pos": time, "length": length,
                             "name": cue.get("comment") or "",
                             "type": 5 if length else 0}
    return slots


# -- lookups --------------------------------------------------------------------


def _fold(text):
    """Letters and digits only, without accents: enough to match a title."""
    plain = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in plain.lower() if c.isascii() and c.isalnum())


def same_track(a, b):
    """Two (title, artist, duration), whichever part of djay they came from."""
    return bool(a and b) and _fold(a[0]) == _fold(b[0]) and _fold(a[1]) == _fold(b[1]) \
        and (not a[2] or not b[2] or abs(a[2] - b[2]) <= DURATION_TOLERANCE)


class Library:
    def __init__(self, path=LIBRARY):
        self.path = Path(path)

    def now_playing(self):
        """(title, artist, duration) from the NowPlaying.txt djay keeps, or None."""
        try:
            text = (self.path.parent / "NowPlaying.txt").read_text("utf-8", "replace")
        except OSError:
            return None
        fields = dict(re.findall(r"^(Title|Artist|Time): *(.*)$", text, re.M))
        if not fields.get("Title"):
            return None
        seconds = 0
        for part in re.findall(r"\d+", fields.get("Time", "")):
            seconds = seconds * 60 + int(part)
        return fields["Title"], fields.get("Artist", ""), seconds

    def last_played(self):
        """{deck: (title, artist, duration)}: the last track started on each deck
        in djay's current session."""
        items = []
        for (data,) in self._query("SELECT data FROM database2"
                                   " WHERE collection = 'historySessionItems'"):
            try:
                item = parse_tsaf(data)
            except ValueError:
                continue
            if isinstance(item.get("startTime"), (int, float)) \
                    and isinstance(item.get("titleID"), dict):
                items.append(item)
        items.sort(key=lambda item: item["startTime"])
        return {item.get("deckNumber"): (item["titleID"].get("title") or "",
                                         item["titleID"].get("artist") or "",
                                         item["titleID"].get("duration") or 0)
                for item in items if item.get("sessionUUID") == items[-1].get("sessionUUID")}

    def version(self):
        """Changes whenever djay writes to the library."""
        stamps = []
        for name in (self.path, Path(str(self.path) + "-wal")):
            try:
                stat = name.stat()
                stamps.append((stat.st_mtime_ns, stat.st_size))
            except OSError:
                stamps.append(None)
        return tuple(stamps)

    def find(self, title, artist, duration):
        """{"title", "artist", "duration", "bpm", "key", "file", "cues"} of a
        track, or None if not found. The key is in djay's numbering."""
        if not title:
            return None
        # Let SQLite discard almost everything, on a part of the title that is
        # spelled the same whatever happened to its accents.
        probe = max(re.findall(r"[ -\[\]-~]+", title), key=len, default="")
        rows = self._query(
            "SELECT key, data FROM database2 WHERE collection = 'localMediaItemLocations'"
            " AND instr(data, CAST(? AS BLOB)) > 0", (probe,))
        best = None
        for key, data in rows:
            try:
                record = parse_tsaf(data)
            except ValueError:
                continue
            for name in record.get("titleIDs") or []:
                if not isinstance(name, dict) or _fold(name.get("title")) != _fold(title):
                    continue
                if duration and abs((name.get("duration") or 0) - duration) > DURATION_TOLERANCE:
                    continue
                same_artist = _fold(name.get("artist")) == _fold(artist)
                if best is None or same_artist and not best[0]:
                    best = (same_artist, key, name, record)
        if best is None:
            return None
        _, key, name, record = best
        analysis = self._record("mediaItemAnalyzedData", key)
        return {"title": name.get("title") or title,
                "artist": name.get("artist") or artist or "",
                "duration": name.get("duration") or 0,
                "bpm": analysis.get("bpm") or 0,
                "key": analysis.get("keySignatureIndex"),
                "file": bookmark_path(record.get("urlBookmarkData") or b"") or "",
                "cues": hotcues(self._record("mediaItemUserData", key))}

    def _record(self, collection, key):
        rows = self._query("SELECT data FROM database2 WHERE collection = ? AND key = ?",
                           (collection, key))
        try:
            return parse_tsaf(rows[0][0]) if rows else {}
        except ValueError:
            return {}

    def _query(self, sql, arguments=()):
        if not self.path.is_file():
            return []
        try:
            db = sqlite3.connect("file:%s?mode=ro" % quote(str(self.path)), uri=True, timeout=0.5)
        except sqlite3.Error:
            return []
        try:
            return db.execute(sql, arguments).fetchall()
        except sqlite3.Error:
            return []
        finally:
            db.close()
