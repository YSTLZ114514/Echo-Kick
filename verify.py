"""Native UI, emote, timeline, wheel and optional local playback checks."""

import io
import json
import sys
import tempfile
import threading
import time
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

import av
import requests
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QObject, QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

import echo
import emotes
from chat import Message, slang
from echo import DEFAULT, Player, Settings, Window, app, export
from livechat import twitch_message, youtube_message
from overlay import DAN_RATES, Dan, MotionClock, layer
from sources import Offline, UseBrowser, parse_source, twitch_stream, youtube_format
from tabshare import Tab


def check_settings_windows(a, w):
    opened = []

    class Watch(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
                opened.append(type(obj))
            return False

    def close_dialog():
        for dialog in w.findChildren(Settings):
            if dialog.isVisible():
                dialog.reject()

    watch = Watch()
    a.installEventFilter(watch)
    try:
        for theme, page in [("D", 2), ("A", 3), ("D", 1)]:
            w.setTheme(theme, False)
            a.processEvents()
            opened.clear()
            QTimer.singleShot(30, close_dialog)
            w.settings(page)
            assert opened == [Settings], opened
            assert not w.settingsOpen and w.control.isVisible()
    finally:
        a.removeEventFilter(watch)
    print("Settings opened without transient windows in both layouts")


def check_motion():
    # 1024-sample audio packets at 48 kHz versus 240 Hz display ticks.
    clock = MotionClock()
    positions = [
        clock.sample(int(i * 48000 / 240 / 1024) * 1024 / 48000, 1, True, i / 240)[0] for i in range(481)
    ]
    assert all(0.95 / 240 <= b - a <= 1.05 / 240 for a, b in pairwise(positions))
    assert abs(positions[-1] - 2) < 0.03
    assert clock.sample(2, 1, False, 2.01)[0] == positions[-1]
    assert clock.sample(2, 1, False, 8)[0] == positions[-1]
    assert clock.sample(2.02, 1, True, 8.02)[0] == positions[-1]
    assert clock.sample(14, 1, True, 8.05) == (14, True)
    assert clock.sample(0, 2, True, 8.06) == (0, True)
    frozen = clock.sample(0, 2, True, 8.2)[0]
    assert clock.sample(0, 2, True, 8.3)[0] == frozen

    # Inspect actual pixels: just passing fractional x to Qt can still round it.
    rect = QRect(0, 0, 480, 270)
    dan = Dan()
    row = Message("1", "test", "Hello", [("", "Hello")], 1, 0, 0, "你好")
    dan.update([row], 0, 1, DEFAULT, rect, 240)
    for scale in (1, 1.25):
        images = []
        for i in range(4):
            dan.advance(8 + i / 240, rect)
            image = layer(200, 80, scale)
            with QPainter(image) as painter:
                dan.draw(painter, None, DEFAULT, rect)
            images.append(bytes(image.constBits()))
        assert len(set(images)) == 4
    print("Smooth motion, clock discontinuities, pause and fractional pixel rendering ok")


def check_platforms(w):
    video = "Aa9_cb-DE42"
    src = parse_source("https://m.youtube.com/watch?si=extra&v=" + video + "&t=23")
    assert src.video == video and src.url == "https://www.youtube.com/watch?v=" + video
    assert parse_source("youtu.be/" + video + "?si=extra") == parse_source("youtube.com/live/" + video) == src
    assert parse_source("youtube.com/@ABC/live").key == "youtube:@abc"
    assert parse_source("youtube.com/channel/UCAbCD/live").name == "channel/UCAbCD"
    assert src.key != parse_source("youtu.be/" + video.lower()).key
    assert parse_source("xqc").key == "xqc" and parse_source("twitch.tv/XQc").key == "twitch:xqc"
    assert parse_source("twitch:xQc") == parse_source("https://www.twitch.tv/xqc?ref=abc")
    for wrong in ["", "youtube.com/watch?v=abc", "https://twitch.tv/videos/123", "file:///demo.mp4"]:
        try:
            parse_source(wrong)
        except ValueError:
            continue
        raise AssertionError(wrong)
    assert twitch_stream({"720p30": 1, "720p60": 2, "audio_only": 3, "best": 4}, 720) == 2
    try:
        twitch_stream({}, 720)
    except Offline:
        pass
    else:
        raise AssertionError("offline")
    fmt = dict(
        url="https://media.invalid/live", height=480, protocol="m3u8_native", acodec="aac", vcodec="avc"
    )
    muted = dict(fmt, height=1080, acodec="none")
    assert youtube_format([muted, dict(fmt, has_drm=True), fmt], 1080) == fmt
    try:
        youtube_format([muted], 1080)
    except UseBrowser:
        pass
    else:
        raise AssertionError("missing audio")
    with patch.object(Player, "start"):
        w.c["terms"] = {"gg": "老频道"}
        w.src.setText("twitch.tv/XQC")
        assert not w.share.isHidden()
        w.begin(False)
        assert not w.c["terms"]
        prev = w.c.copy()
        w.c.update(terms={"gg": "新频道"}, delay=9)
        w.apply(prev)
        p = w.player
        p.edge = 12
        p.epoch = 1
        p.clock = 5
        line = (
            "@display-name=Tester;emotes=25:3-7;id=tx;room-id=20;tmi-sent-ts="
            + str(int(time.time() * 1000))
            + " :test!user@test PRIVMSG #xqc :gg Kappa"
        )
        msg = twitch_message(line, "xqc")
        assert twitch_message(line, "wrong") is None
        p.chat.add(msg)
        p.chat.add(msg)
        assert len(p.chat.rows) == 1
        r = p.chat.rows[0]
        assert r.zh == "新频道" and r.translated()[-1] == ("t25", "Kappa")
        p.cfg["seven"] = False
        p.chat.refresh_parts()
        assert r.parts[-1] == ("t25", "Kappa")
        w.populate(p)
        assert not w.visibleRows
        p.clock = 12
        w.populate(p)
        assert w.visibleRows == [r]
        w.view.tracks.update(w.visibleRows, 12, 1, w.c, QRect(0, 0, 900, 520), 460)
        assert w.view.tracks.tracks
        w.end()
        w.src.setText("youtu.be/" + video + "?si=discard")
        w.share.click()
        assert w.player.cfg["browser"] and w.player.source.video == video and not w.c["terms"]
        data = json.loads(echo.CONF.read_text("utf8"))
        assert data["src"] == src.url and data["channels"]["twitch:xqc"]["delay"] == 9
        t = time.time()
        item = dict(id="m", author="Test", text="gg :wave:", ts=t - 1, emotes=[":wave:"])
        assert youtube_message(item, t + 120) is None
        p = w.player
        p.edge = 10
        p.epoch = 1
        p.clock = 9.2
        p.chat.add(youtube_message(item, t))
        r = p.chat.rows[-1]
        assert abs(r.pts - 9) < 0.2 and r.zh == "打得好" and r.translated()[-1] == ("name", ":wave:")
        w.populate(p)
        assert w.visibleRows == [r]
        w.end()
        w.src.setText("xqc")
        w.begin(False)
        assert w.c["terms"] == {"gg": "老频道"}
        w.end()
        w.c["terms"] = {}
        w.src.setText("https://media.invalid/live.m3u8?signature=discard")
        w.config()
        assert "discard" not in echo.CONF.read_text("utf8")
        w.src.setText(DEFAULT["src"])
        w.config()
    print("Platform URLs, preferences, quality, emotes, chat timing and fallback ok")


def check_tab():
    payload = io.BytesIO()
    with av.open(payload, "w", format="webm", options={"live": "1"}) as mux:
        video = mux.add_stream("libvpx", rate=12)
        video.width, video.height, video.pix_fmt = 160, 90, "yuv420p"
        audio = mux.add_stream("libopus", rate=48000)
        audio.layout = "stereo"
        for i in range(6):
            frame = av.VideoFrame(160, 90, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            frame.pts = i
            mux.mux(video.encode(frame))
            sound = av.AudioFrame(format="s16", layout="stereo", samples=4000)
            sound.planes[0].update(bytes(sound.planes[0].buffer_size))
            sound.sample_rate = 48000
            sound.pts = i * 4000
            mux.mux(audio.encode(sound))
        mux.mux(video.encode(None))
        mux.mux(audio.encode(None))
    with Tab(threading.Event(), 480) as tab, requests.Session() as client:
        client.trust_env = False
        page = client.get(tab.origin, timeout=2).content
        assert tab.key.encode() not in page and b"__HEIGHT__" not in page
        headers = {"X-Echo": tab.key, "Origin": tab.origin}
        assert client.post(tab.origin + "/media", data=b"bad", timeout=2).status_code == 403
        for part in [payload.getvalue()[:91], payload.getvalue()[91:]]:
            client.post(tab.origin + "/media", headers=headers, data=part, timeout=2).raise_for_status()
        client.post(tab.origin + "/stop", headers=headers, timeout=2).raise_for_status()
        with av.open(tab, format="webm") as container:
            decoded = {type(frame) for frame in container.decode()}
            assert av.VideoFrame in decoded and av.AudioFrame in decoded
        assert tab.read(5) == b""
    print("Tab media ingestion, audio/video decoding and shutdown ok")


def run():
    temp = tempfile.TemporaryDirectory()
    echo.CONF = Path(temp.name) / "settings.json"
    a = app()
    w = Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    a.processEvents()
    assert w.c["theme"] == "D"
    w.vol.setValue(0)
    w.c["chat"] = True
    fake = Player(w.c.copy())
    fake.epoch = 1
    fake.edge = 10
    fake.clock = 5
    w.player = fake
    assert w.control.isVisible()
    for _ in range(3):
        w.a.click()
        a.processEvents()
        assert w.control.parent() == w.view and w.player is fake and w.c["theme"] == "A"
        w.d.click()
        a.processEvents()
        assert w.control.parent() == w.canvas and w.player is fake and w.c["theme"] == "D"
    print("Layouts ok")
    check_settings_windows(a, w)
    check_motion()
    w.settingsTest = Settings(w, 1)
    s = w.settingsTest
    s.setAttribute(Qt.WA_DontShowOnScreen)
    s.show()
    a.processEvents()

    def wheel(obj):
        obj.setFocus()
        pos = QPointF(6, 6)
        e = QWheelEvent(
            pos,
            QPointF(obj.mapToGlobal(QPoint(6, 6))),
            QPoint(),
            QPoint(0, -120),
            Qt.NoButton,
            Qt.NoModifier,
            Qt.ScrollUpdate,
            False,
        )
        QApplication.sendEvent(obj, e)
        a.processEvents()

    s.resize(840, 525)
    s.switch(3)
    a.processEvents()
    sb = s.pages.currentWidget().verticalScrollBar()
    sb.setValue(0)
    wheel(s.fields["danSize"][0])
    assert sb.value() > 0 and s.draft["danSize"] == DEFAULT["danSize"]
    wheel(s.fields["danFps"][0])
    assert s.draft["danFps"] == 0
    s.fields["danFps"][0].setCurrentIndex(DAN_RATES.index(120))
    assert s.apply() and DAN_RATES[w.c["danFps"]] == 120
    assert w.c["speed"] == DEFAULT["speed"] and w.player is fake
    s.switch(1)
    orig = s.draft.copy()
    for k in ["level", "delay", "font", "mtID", "size"]:
        wheel(s.fields[k][0])
    wheel(s.delayBar)
    assert orig == s.draft
    s.preset(15)
    assert s.draft["delay"] == 15
    s.apply()
    assert fake.target == 15 and w.player is fake
    s.preset(2)
    s.fields["level"][0].setCurrentIndex(0)
    s.apply()
    assert fake.target == 2
    s.fields["level"][0].setCurrentIndex(3)
    s.apply()
    assert fake.target >= 5 and fake.cfg["level"] == 3
    s.fields["images"][0].click()
    assert not s.draft["images"]
    s.undo()
    assert s.draft["images"]
    s.preset(5)
    s.fields["level"][0].setCurrentIndex(2)
    s.apply()
    s.reject()
    print("Settings, delay, wheel and undo ok")
    assert emotes.tokenize("[emote:123:test] hi Aware 😂", {"Aware": "ABC"}) == [
        ("k123", "test"),
        ("", " hi "),
        ("7ABC", "Aware"),
        ("", " 😂"),
    ]
    assert slang("Cooked", "the race is over") != "煮熟了"
    assert slang("Cooked", "how is the steak?") == "熟了"
    assert slang("Cinema", "tickets for the theater") == "电影院"
    assert "电影级" in slang("Cinema", "look at the graphics")
    image = QImage(36, 36, QImage.Format_RGB32)
    image.fill(QColor("green"))
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    image.save(buf, "PNG")
    w.images.cache["k123"] = emotes.decode(bytes(buf.data()))
    fake.chat.add(dict(id="1", sender={"username": "test"}, content="[emote:123:test]", type="message"))
    assert fake.chat.jobs.empty() and fake.chat.rows[-1].source == "表情"
    w.populate(fake)
    assert not w.visibleRows
    fake.clock = 10
    w.populate(fake)
    assert len(w.visibleRows) == 1
    w.view.tracks.update(w.visibleRows, 10, 1, w.c, QRect(0, 0, 900, 520), 460)
    assert len(w.view.tracks.tracks) == 1
    w.toggleChat()
    assert fake.chat.enabled
    w.a.click()
    w.mini()
    a.processEvents()
    w.mini()
    w.d.click()
    assert w.player is fake and not w.pip
    w.end()
    w.c["chat"] = True
    w.c["theme"] = "D"
    w.config()
    print("Emote, context, sync, mini-player and independent overlay ok")
    check_platforms(w)
    check_tab()
    if "--demo" in sys.argv:
        if "--cpu" in sys.argv:
            w.c.update(device="cpu", asr="small.en", strong=False)
        w.begin(True)
        p = w.player
        t = time.monotonic()
        while w.player and time.monotonic() - t < 65:
            a.processEvents()
            time.sleep(0.01)
        print("Demo", len(w.rows), "captions", p.ai)
        assert w.rows and not w.player
        for ext in ["ass", "srt", "txt"]:
            assert export(w.rows, 0, ext)
        target = Path(temp.name) / "captions.srt"
        origDialog = echo.QFileDialog

        class Export:
            @staticmethod
            def getSaveFileName(*args):
                return str(target), "SRT (*.srt)"

        echo.QFileDialog = Export
        try:
            w.save()
        finally:
            echo.QFileDialog = origDialog
        assert "-->" in target.read_text("utf-8-sig")
    w.close()
    a.processEvents()
    assert json.loads(echo.CONF.read_text("utf8"))["theme"] == "D"
    temp.cleanup()
    print("PASS")


if __name__ == "__main__":
    run()
