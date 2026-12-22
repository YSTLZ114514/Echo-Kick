import collections
import re
import time

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QWidget


def fontof(n, bold=False, family="Microsoft YaHei UI"):
    f = QFont(family)
    f.setPixelSize(int(n))
    f.setBold(bold)
    return f


def pieces(parts, f, h, width=0):
    # Lay out literal text and emote slots. Image arrival never changes track width.
    fm = QFontMetrics(f)
    line = max(fm.height(), h) + 2
    x = y = 0
    runs = []
    for key, val in parts:
        if key:
            if width and x and x + h > width:
                x = 0
                y += line
            runs.append((x, y, key, val, h))
            x += h + 3
        else:
            for word in re.findall(r"[A-Za-z0-9_]+|\s+|.", val) if width else [val]:
                size = fm.horizontalAdvance(word)
                if width and size > width:
                    word = word[: max(1, int(len(word) * width / size))] + "…"
                    size = fm.horizontalAdvance(word)
                if width and x and x + size > width:
                    x = 0
                    y += line
                if x == 0 and not word.strip():
                    continue
                if runs and not runs[-1][2] and runs[-1][1] == y:
                    a, b, k, s, w = runs[-1]
                    runs[-1] = (a, b, k, s + word, w + size)
                else:
                    runs.append((x, y, "", word, size))
                x += size
    return runs, x, y + line, line


def drawparts(p, cache, layout, left, top, font, color, images=True, animate=True, outline=0):
    runs, _, _, line = layout
    p.setFont(font)
    fm = QFontMetrics(font)
    base = (line - fm.height()) // 2 + fm.ascent()
    for x, y, key, value, w in runs:
        x = int(left + x)
        y = int(top + y)
        if key:
            img = cache.image(key, animate) if images else None
            if img is not None:
                size = img.size().scaled(w, w, Qt.KeepAspectRatio)
                target = QRect(
                    x + (w - size.width()) // 2, y + (line - size.height()) // 2, size.width(), size.height()
                )
                p.drawImage(target, img)
            else:
                p.setPen(QColor(color))
                p.setFont(fontof(10, True))
                p.drawText(
                    QRect(x, y, w, line),
                    Qt.AlignCenter,
                    QFontMetrics(p.font()).elidedText(value, Qt.ElideRight, w),
                )
                p.setFont(font)
        else:
            if outline:
                p.setPen(QColor("#cd08090c"))
                for dx, dy in [(-outline, 0), (outline, 0), (0, -outline), (0, outline), (1, 2)]:
                    p.drawText(x + dx, y + base + dy, value)
            p.setPen(QColor(color))
            p.drawText(x, y + base, value)


def formatted(row, c, zh=True):
    parts = row.translated() if zh else row.parts
    if not c["images"]:
        return [("", f"[{s}]" if key else s) for key, s in parts]
    return parts


class SideDelegate(QStyledItemDelegate):
    def __init__(self, w):
        super().__init__(w)
        self.w = w
        self.layoutcache = {}

    def layout(self, r, wd):
        c = self.w.c
        key = (r.uid, id(r.parts), r.zh, r.source, wd, c["original"], c["images"], c["chatSize"])
        if key not in self.layoutcache:
            if len(self.layoutcache) > 350:
                self.layoutcache.clear()
            font = fontof(c["chatSize"])
            dims = pieces(formatted(r, c), font, c["chatSize"] + 10, wd - 30)
            orig = r.plain if c["original"] and r.zh and r.plain != r.zh else ""
            self.layoutcache[key] = (font, dims, orig, dims[2] + 39 + (20 if orig else 0))
        return self.layoutcache[key]

    def sizeHint(self, option, index):
        r = index.data(Qt.UserRole)
        if not r:
            return QSize(100, 28)
        wd = self.w.list.viewport().width()
        return QSize(wd, self.layout(r, wd)[-1])

    def paint(self, p, opt, index):
        r = index.data(Qt.UserRole)
        if not r:
            return
        p.save()
        p.setClipRect(opt.rect)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        c = self.w.c
        light = c["theme"] == "D"
        a = opt.rect
        if opt.state & (QStyle.State_MouseOver | QStyle.State_Selected):
            p.fillRect(a, QColor(75, 142, 236, 24))
        left = a.x() + 15
        top = a.y() + 6
        wd = a.width()
        f, layout, orig, _ = self.layout(r, wd)
        pal = (
            ["#8c479c", "#147365", "#af5a1e", "#245bab"]
            if light
            else ["#d7aeff", "#6eead0", "#ffbf83", "#8dbbff"]
        )
        p.setFont(fontof(12, True))
        p.setPen(QColor(pal[sum(map(ord, r.name)) % 4]))
        p.drawText(left, top + 14, QFontMetrics(p.font()).elidedText(r.name, Qt.ElideRight, wd - 107))
        p.setPen(QColor("#718096" if light else "#999ca9"))
        p.setFont(fontof(11))
        p.drawText(QRect(left, top, wd - 32, 18), Qt.AlignRight | Qt.AlignVCenter, r.source)
        if orig:
            p.setFont(fontof(13))
            p.drawText(left, top + 34, QFontMetrics(p.font()).elidedText(orig, Qt.ElideRight, wd - 32))
        drawparts(
            p,
            self.w.images,
            layout,
            left,
            top + 21 + (20 if orig else 0),
            f,
            "#192338" if light else "#f5f6f9",
            c["images"],
            c["animate"],
        )
        p.restore()


class Dan:
    def __init__(self):
        self.reset()

    def reset(self):
        self.tracks = []
        self.consumed = set()
        self.last = -1
        self.epoch = -1
        self.lost = 0
        self.pending = collections.deque(maxlen=100)
        self.key = None

    def update(self, rows, clock, epoch, c, rect, captionY):
        sig = tuple(
            c[k]
            for k in [
                "danSize",
                "speed",
                "density",
                "area",
                "name",
                "images",
                "danlang",
                "danfont",
                "chatDelay",
                "sync",
            ]
        ) + (rect.width(), rect.height())
        if self.epoch != epoch or self.key != sig or clock < self.last - 0.2 or clock > self.last + 2:
            self.reset()
            self.key = sig
            self.epoch = epoch
        self.last = clock
        if clock < 0:
            return
        fs = max(13, round(c["danSize"] * min(1.5, max(0.77, rect.width() / 1150))))
        h = round(fs * 1.52)
        gap = h + 9
        f = fontof(fs, True, c["danfont"])
        y0 = rect.y() + max(12, rect.height() * 0.055)
        if c["theme"] == "A" and rect.height() > 330:
            y0 = max(y0, 76)
        end = min(
            rect.y() + rect.height() * c["area"] / 100, captionY - 5 if c["avoid"] else rect.bottom() - 35
        )
        n = max(0, min(c["density"], int((end - y0) // gap)))
        velocity = rect.width() / max(3, c["speed"])
        for t in self.tracks:
            t["x"] = rect.right() - (clock - t["start"]) * velocity
        self.tracks = [t for t in self.tracks if t["x"] + t["len"] > rect.left() and t["lane"] < n]
        if len(self.consumed) > 4000:
            self.consumed.intersection_update(r.uid for r in rows)
        for r in rows:
            if r.uid in self.consumed:
                continue
            if not r.zh and r.plain and r.source == "排队" and time.monotonic() - r.arrived < 1.8:
                continue
            self.consumed.add(r.uid)
            if c["merge"]:
                prev = next(
                    (t for t in reversed(self.tracks) if t["raw"] == r.raw and t["x"] > rect.left() + 12),
                    None,
                )
                if prev:
                    prev["count"] += 1
                    continue
            if (
                c["filter"]
                and r.plain
                and re.fullmatch(r"[\W\d_]+", r.plain)
                and not any(k for k, s in r.parts)
                and not re.search("[\U00010000-\U0010ffff]", r.plain)
            ):
                continue
            self.pending.append((clock, r))
        while self.pending:
            t, r = self.pending[0]
            if clock - t > 1.35:
                self.pending.popleft()
                self.lost += 1
                continue
            lane = next(
                (
                    i
                    for i in range(n)
                    if all(
                        track["lane"] != i or track["x"] + track["len"] < rect.right() - 30
                        for track in self.tracks
                    )
                ),
                None,
            )
            if lane is None:
                break
            self.pending.popleft()
            parts = formatted(r, c, c["danlang"] != 2)
            if c["danlang"] == 1 and r.zh and r.zh != r.plain:
                parts = parts + [("", "  ·  " + r.plain)]
            if c["name"]:
                parts = [("", r.name + "  ")] + parts
            layout = pieces(parts, f, h)
            color = (
                c["danColor"]
                if not c["varColor"]
                else ["#ffffff", "#ffe39c", "#b8edff", "#f6c2ff"][sum(map(ord, r.name)) % 4]
            )
            self.tracks.append(
                dict(
                    x=rect.right(),
                    start=clock,
                    lane=lane,
                    len=layout[1] + (73 if c["merge"] else 0),
                    layout=layout,
                    font=f,
                    raw=r.raw,
                    count=1,
                    y=int(y0 + gap * lane),
                    color=color,
                    row=r,
                )
            )

    def draw(self, p, cache, c, rect):
        p.save()
        p.setClipRect(rect)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(c["alpha"] / 100)
        for t in self.tracks:
            drawparts(
                p,
                cache,
                t["layout"],
                t["x"],
                t["y"],
                t["font"],
                t["color"],
                c["images"],
                c["animate"],
                c["danStroke"],
            )
            if t["count"] > 1:
                p.setPen(QColor("white"))
                p.setFont(fontof(15, True))
                p.drawText(int(t["x"] + t["layout"][1] + 2), t["y"] + 22, "× " + str(t["count"]))
        p.restore()


class Screen(QWidget):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.img = None
        self.msg = "输入 KICK 频道名开始观看，或点击「试看」"
        self.caption = ""
        self.setMinimumSize(320, 180)
        self.setMouseTracking(True)
        self.videoRect = self.rect()
        self.tracks = Dan()
        self.captionY = 9999

    def mouseMoveEvent(self, e):
        self.w.reveal()

    def contextMenuEvent(self, e):
        for t in self.tracks.tracks:
            if t["x"] < e.pos().x() < t["x"] + t["len"] and t["y"] < e.pos().y() < t["y"] + t["layout"][2]:
                self.w.messageMenu(t["row"], e.globalPos())
                return

    def mouseDoubleClickEvent(self, e):
        self.w.full()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#080b10"))
        w, h = self.width(), self.height()
        self.captionY = h - 60
        self.videoRect = self.rect()
        if self.img is None:
            grad = QRadialGradient(w * 0.52, h * 0.35, max(w, h) * 0.74)
            grad.setColorAt(0, QColor("#252d43" if self.w.c["theme"] == "D" else "#39231e"))
            grad.setColorAt(1, QColor("#0a0d14"))
            p.fillRect(self.rect(), grad)
            p.setPen(QColor("#8ccbff" if self.w.c["theme"] == "D" else "#ffb374"))
            p.setFont(QFont("Segoe UI", 20, 700))
            p.drawText(self.rect().translated(0, -28), Qt.AlignCenter, "Echo  /  LIVE")
            p.setFont(QFont("Microsoft YaHei UI", 11))
            p.setPen(QColor("#aab7c6"))
            p.drawText(self.rect().translated(0, 22), Qt.AlignCenter, self.msg)
        else:
            r = QRect(QPoint(0, 0), self.img.size().scaled(self.size(), Qt.KeepAspectRatio))
            r.moveCenter(self.rect().center())
            self.videoRect = r
            p.drawImage(r, self.img)
        if self.w.c["dan"]:
            self.tracks.draw(p, self.w.images, self.w.c, self.videoRect)
        if self.caption:
            c = self.w.c
            font = QFont(c["font"])
            font.setBold(True)
            size = max(13, round(c["size"] * min(1.6, w / 1040)))
            while True:
                font.setPixelSize(size)
                fm = QFontMetrics(font)
                rows = []
                for s in self.caption.splitlines():
                    line = ""
                    for char in s:
                        if fm.horizontalAdvance(line + char) > w * 0.9:
                            rows.append(line)
                            line = ""
                        line += char
                    rows.append(line)
                if len(rows) <= 2 or size <= 14:
                    break
                size -= 2
            y = (
                self.videoRect.bottom()
                - self.videoRect.height() * c["bottom"] / 100
                - len(rows) * fm.height()
            )
            if self.w.overlay():
                y = min(y, h - 66 - len(rows) * fm.height())
            y = max(y, 6)
            self.captionY = y
            p.setRenderHint(QPainter.Antialiasing)
            for li, line in enumerate(rows):
                if c["lang"] == 1 and li and len(rows) == 2:
                    font.setPixelSize(max(13, int(size * 0.74)))
                    font.setBold(False)
                    fm = QFontMetrics(font)
                width = fm.horizontalAdvance(line)
                x = (w - width) / 2
                p.fillRect(
                    QRect(int(x) - 8, int(y), width + 16, fm.height()), QColor(0, 0, 0, round(c["bg"] * 2.55))
                )
                path = QPainterPath()
                path.addText(QPointF(x, y + fm.ascent()), font, line)
                if c["shadow"]:
                    p.fillPath(path.translated(2, 3), Qt.black)
                if c["stroke"]:
                    p.strokePath(
                        path, QPen(Qt.black, c["stroke"] * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                    )
                p.fillPath(path, QColor(c["color"]))
                y += fm.height()
        p.end()
