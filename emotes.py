"""KICK / Twitch / 7TV. No web content is rendered as HTML. Decode off the GUI thread."""

import bisect
import collections
import os
import queue
import re
import threading
import time
from pathlib import Path

import requests
from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QImageReader

TOKEN = re.compile(r"\[emote:(\d{1,16}):([^\]\r\n]{1,100})\]")


def tokenize(raw, sevens, native=None):
    parts = []

    def words(s):
        for w in re.split(r"(\s+)", s):
            if not w:
                continue
            e = sevens.get(w)
            if e:
                parts.append(("7" + e, w))
            elif parts and not parts[-1][0]:
                parts[-1] = ("", parts[-1][1] + w)
            else:
                parts.append(("", w))

    start = 0
    if native is None:
        native = [(m.start(), m.end(), "k" + m[1], m[2]) for m in TOKEN.finditer(raw)]
    for left, right, key, name in native:
        if not start <= left < right <= len(raw):
            continue
        words(raw[start:left])
        parts.append((key, name))
        start = right
    words(raw[start:])
    return parts


def catalogue(uid, platform="kick"):
    if platform not in ("kick", "twitch"):
        return {}
    result = {}
    for path in ["emote-sets/global", f"users/{platform}/" + str(int(uid))]:
        try:
            r = requests.get("https://7tv.io/v3/" + path, timeout=(3, 6))
            r.raise_for_status()
            data = r.json()
            for em in (data.get("emote_set") or data).get("emotes", []):
                if re.fullmatch("[a-zA-Z0-9]{10,40}", em["id"]) and len(em["name"]) <= 80:
                    result[em["name"]] = em["id"]
        except (ValueError, KeyError, requests.RequestException, TypeError):
            pass
    return result


def decode(data):
    buf = QBuffer()
    buf.setData(data)
    buf.open(QIODevice.ReadOnly)
    r = QImageReader(buf)
    if bytes(r.format()) not in (b"gif", b"png", b"webp", b"jpeg"):
        raise ValueError("format")
    size = r.size()
    if not size.isValid() or size.width() * size.height() > 1024 * 1024:
        raise ValueError("size")
    frames = []
    ends = []
    elapsed = 0
    used = 0
    for _ in range(140):
        im = r.read()
        if im.isNull():
            break
        if im.width() > 96 or im.height() > 64:
            im = im.scaled(QSize(96, 64), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        used += im.sizeInBytes()
        frames.append(im)
        elapsed += max(25, r.nextImageDelay())
        ends.append(elapsed)
        if not r.supportsAnimation() or not r.canRead():
            break
    if not frames:
        raise ValueError("empty")
    return frames, ends, used


class Emotes:
    def __init__(self):
        self.cache = collections.OrderedDict()
        self.bytes = 0
        self.todo = queue.Queue(100)
        self.done = queue.Queue(12)
        self.busy = set()
        self.fail = {}
        self.revision = 0
        self.folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EchoLive" / "Emotes"
        self.lasttrim = 0
        self.closed = threading.Event()
        for _ in range(3):
            threading.Thread(target=self.worker, daemon=True).start()

    def trim(self):
        if time.monotonic() - self.lasttrim < 300:
            return
        self.lasttrim = time.monotonic()
        try:
            entries = sorted(self.folder.glob("*.img"), key=lambda p: p.stat().st_mtime, reverse=True)
            total = 0
            for f in entries:
                total += f.stat().st_size
                if total > 96 * 1024 * 1024:
                    f.unlink(missing_ok=True)
        except OSError:
            pass

    def load(self, key):
        if not re.fullmatch(r"k\d{1,16}|7[A-Za-z0-9]{10,40}|t[A-Za-z0-9_-]{1,80}", key):
            raise ValueError("bad ID")
        file = self.folder / (key + ".img")
        try:
            if time.time() - file.stat().st_mtime < 14 * 86400:
                return decode(file.read_bytes())
        except (OSError, ValueError):
            pass
        url = (
            "https://files.kick.com/emotes/" + key[1:] + "/fullsize"
            if key[0] == "k"
            else "https://static-cdn.jtvnw.net/emoticons/v2/" + key[1:] + "/default/dark/2.0"
            if key[0] == "t"
            else "https://cdn.7tv.app/emote/" + key[1:] + "/2x.webp"
        )
        data = bytearray()
        with requests.get(url, stream=True, timeout=(3, 4)) as resp:
            resp.raise_for_status()
            for part in resp.iter_content(32768):
                data.extend(part)
                if len(data) > 2500000:
                    raise ValueError("large emote")
        result = decode(bytes(data))
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
            self.trim()
        except OSError:
            pass
        return result

    def worker(self):
        while not self.closed.is_set():
            try:
                key = self.todo.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                r = self.load(key)
            except Exception:
                r = None
            self.done.put((key, r))

    def poll(self):
        while True:
            try:
                k, r = self.done.get_nowait()
            except queue.Empty:
                break
            self.busy.discard(k)
            if not r:
                if len(self.fail) > 500:
                    self.fail.clear()
                self.fail[k] = time.monotonic() + 45
                continue
            self.bytes += r[-1]
            self.cache[k] = r
            self.revision += 1
            while self.bytes > 64 * 1024 * 1024 or len(self.cache) > 450:
                self.bytes -= self.cache.popitem(last=False)[1][-1]

    def image(self, key, animate=True):
        if key in self.cache:
            self.cache.move_to_end(key)
            frames, ends, _ = self.cache[key]
            i = bisect.bisect(ends, int(time.monotonic() * 1000) % ends[-1]) if animate else 0
            return frames[i]
        if key not in self.busy and self.fail.get(key, 0) < time.monotonic():
            try:
                self.todo.put_nowait(key)
            except queue.Full:
                return
            self.busy.add(key)
