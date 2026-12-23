"""Native UI, emote, timeline, wheel and optional local playback checks."""

import json
import sys
import tempfile
import time
from itertools import pairwise
from pathlib import Path

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QObject, QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

import echo
import emotes
from chat import Message, slang
from echo import DEFAULT, Player, Settings, Window, app, export
from overlay import DAN_RATES, Dan, MotionClock, layer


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
