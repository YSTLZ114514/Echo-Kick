"""Public channel identifiers and live media adapters. Never persist resolved media URLs."""

import logging
import re
from contextlib import closing, contextmanager
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

import av
import m3u8
import requests

from engine import ROOT


class Offline(Exception):
    pass


class UseBrowser(Exception):
    pass


@dataclass(frozen=True)
class Source:
    kind: str
    name: str
    url: str
    video: str = ""

    @property
    def key(self):
        if self.kind == "kick":
            return self.name.lower()[:28]
        return self.kind + ":" + self.name

    @property
    def label(self):
        return {"kick": "KICK", "twitch": "Twitch", "youtube": "YouTube", "hls": "HLS", "demo": "DEMO"}[
            self.kind
        ]


def parse_source(text):
    text = text.strip()
    if text == "demo":
        return Source("demo", "本地样片", "demo")
    explicit = "://" in text
    if re.fullmatch(r"[a-zA-Z0-9_-]+", text):
        text = "https://kick.com/" + text
    elif text.lower().startswith("twitch:") and "://" not in text:
        text = "https://www.twitch.tv/" + text[7:]
    elif "://" not in text:
        text = "https://" + text
    u = urlparse(text)
    if u.scheme not in ("https", "http") or not u.hostname or u.username is not None or "\\" in text:
        raise ValueError("请输入频道名或直播链接")
    host = u.hostname.removeprefix("www.").removeprefix("m.")
    parts = [unquote(s) for s in u.path.strip("/").split("/") if s]
    head = parts[0] if parts else ""
    if host == "kick.com" and re.fullmatch(r"[a-zA-Z0-9_-]+", head):
        return Source("kick", head.lower(), "https://kick.com/" + head.lower())
    if host == "twitch.tv":
        if (
            len(parts) != 1
            or head.lower() in ("videos", "directory", "downloads", "settings", "search", "clips")
            or not re.fullmatch(r"[a-zA-Z0-9_]{1,25}", head)
        ):
            raise ValueError("请粘贴 Twitch 直播间链接，例如 twitch.tv/xqc")
        return Source("twitch", head.lower(), "https://www.twitch.tv/" + head.lower())
    if host in ("youtube.com", "youtu.be", "music.youtube.com"):
        base = "https://www.youtube.com/"
        if host == "youtu.be":
            vid = head
        elif head == "watch":
            vid = parse_qs(u.query).get("v", [""])[0]
        elif len(parts) == 2 and head in ("live", "embed", "shorts"):
            vid = parts[1]
        elif re.fullmatch(r"@[\w.-]{1,100}", head) and parts[1:] in ([], ["live"]):
            return Source("youtube", head.casefold(), base + head + "/live")
        elif (
            head in ("channel", "user", "c")
            and len(parts) in (2, 3)
            and parts[2:] in ([], ["live"])
            and re.fullmatch(r"[\w.-]{1,100}", parts[1])
        ):
            return Source("youtube", head + "/" + parts[1], base + head + "/" + parts[1] + "/live")
        else:
            vid = ""
        if re.fullmatch("[a-zA-Z0-9_-]{11}", vid):
            return Source("youtube", vid, base + "watch?v=" + vid, vid)
        raise ValueError("请粘贴 YouTube 直播链接或频道的 /live 地址")
    if host != "kick.com" and explicit and u.path:
        return Source("hls", host, text)
    raise ValueError("请输入 KICK 频道名、Twitch 或 YouTube 直播链接")


def resolve(src, quality, callback=None):
    source = parse_source(src)
    if source.kind == "demo":
        return str(ROOT / "demo.mp4")
    src = source.url
    if source.kind == "kick":
        r = requests.get("https://kick.com/api/v2/channels/" + source.name, timeout=10)
        r.raise_for_status()
        data = r.json()
        if "livestream" not in data:
            raise ValueError()
        if callback and data.get("chatroom"):
            callback(int(data["chatroom"]["id"]), data.get("user_id"))
        if not data["livestream"]:
            raise Offline()
        src = data["playback_url"]
    with requests.get(src, timeout=10, stream=True) as r:
        r.raise_for_status()
        data = bytearray()
        for block in r.iter_content(8192):
            data.extend(block)
            if len(data) > 4 * 1024 * 1024 or (
                len(data) > 16 and not data.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"#EXTM3U")
            ):
                raise ValueError("not a playlist")
        playlist = data.decode("utf-8-sig")
        if not playlist.lstrip().startswith("#EXTM3U"):
            raise ValueError("not a playlist")
        items = [p for p in m3u8.loads(playlist, uri=r.url).playlists if p.stream_info.resolution]
    if not items:
        return src
    return min(items, key=lambda p: abs(p.stream_info.resolution[1] - quality)).absolute_uri


def twitch_stream(streams, quality):
    candidates = []
    for label, stream in streams.items():
        match = re.fullmatch(r"(\d+)p(\d+)?(?:_alt\d*)?", label)
        if match:
            candidates.append(((abs(int(match[1]) - quality), -int(match[2] or 0)), stream))
    if candidates:
        return min(candidates, key=lambda item: item[0])[1]
    if streams.get("best"):
        return streams["best"]
    raise Offline()


def youtube_format(formats, quality):
    valid = [
        f
        for f in formats
        if "m3u8" in f.get("protocol", "")
        and f.get("height")
        and all(f.get(k) and f[k] != "none" for k in ("acodec", "vcodec"))
        and f.get("url", "").startswith("https://")
        and not f.get("has_drm")
    ]
    if not valid:
        raise UseBrowser("没有可直连的音视频流")
    return min(valid, key=lambda f: (abs(f["height"] - quality), -(f.get("fps") or 0)))


class Quiet:
    def debug(self, *args):
        pass

    warning = error = debug


def youtube_info(source):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    try:
        with YoutubeDL(
            dict(
                logger=Quiet(),
                quiet=True,
                socket_timeout=9,
                retries=1,
                extractor_retries=1,
                noplaylist=True,
                skip_download=True,
            )
        ) as ydl:
            info = ydl.extract_info(source.url, download=False)
    except DownloadError as exc:
        if "not live" in str(exc).lower() or "will begin" in str(exc).lower():
            raise Offline() from None
        raise UseBrowser("YouTube 直连不可用") from None
    if not info or not info.get("is_live"):
        if info and info.get("live_status") == "is_upcoming":
            raise Offline()
        raise UseBrowser("当前链接没有正在进行的直播")
    return info


class Reader:
    def __init__(self, reader, stop):
        self.stream = reader
        self.stop = stop

    def read(self, n):
        return b"" if self.stop.is_set() else self.stream.read(n)


@contextmanager
def open_media(source, quality, subscribe, stop):
    if source.kind == "twitch":
        from streamlink import Streamlink

        logging.getLogger("streamlink").setLevel(logging.CRITICAL)
        session = Streamlink()
        session.set_option("http-timeout", 10)
        session.set_option("stream-timeout", 12)
        with closing(session.http):
            chosen = twitch_stream(session.streams(source.url), quality)
            if stop.is_set():
                raise InterruptedError()
            with closing(chosen.open()) as stream:
                with av.open(Reader(stream, stop), timeout=(14, 12)) as container:
                    subscribe(source.name)
                    yield container
        return
    options = {"live_start_index": "-2"}
    if source.kind == "youtube":
        info = youtube_info(source)
        chosen = youtube_format(info["formats"], quality)
        uri = chosen["url"]
        options["user_agent"] = chosen.get("http_headers", {}).get("User-Agent", "Mozilla/5.0")
    else:
        uri = resolve(source.url, quality, subscribe)
    if stop.is_set():
        raise InterruptedError()
    with av.open(uri, timeout=(14, 12), options={} if source.kind == "demo" else options) as container:
        if source.kind == "youtube":
            if not container.streams.video or not container.streams.audio:
                raise UseBrowser("直播流缺少画面或声音")
            subscribe(info["id"])
        yield container
