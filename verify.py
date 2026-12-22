"""Native UI, emote, timeline, wheel and optional local playback checks."""

import json
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QWheelEvent
from PySide6.QtWidgets import QApplication

import echo
import emotes
from chat import slang
from echo import DEFAULT, Player, Settings, Window, app, export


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
