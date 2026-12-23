import copy
import json
import logging
import sys
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from emotes import Emotes
from engine import ROOT
from overlay import DAN_RATES, Screen, SideDelegate, drawparts, fontof, pieces
from player import Player, now
from sources import parse_source

CONF = ROOT / "settings.json"
DEFAULT = dict(
    src="https://kick.com/xqc",
    quality=1080,
    mt="7B",
    strong=True,
    context=True,
    chat=True,
    mode=1,
    delay=5,
    volume=55,
    asr="large-v3-turbo",
    device="auto",
    api=False,
    url="",
    model="",
    lang=0,
    size=32,
    offset=0,
    color="#ffffff",
    font="Microsoft YaHei UI",
    bg=55,
    bottom=9,
    stroke=2,
    shadow=True,
)


def stamp(t, ass=False):
    unit = 100 if ass else 1000
    s, f = divmod(max(0, round(t * unit)), unit)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h}:{m:02}:{s:02}.{f:02}" if ass else f"{h:02}:{m:02}:{s:02},{f:03}"


def lines(row, lang):
    return [row[3], row[3] + "\n" + row[2], row[2], ""][lang]


def export(rows, lang, fmt):
    out = []
    if fmt == "ass":
        out = [
            """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei UI,38,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,2,30,30,50,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"""
        ]
    for i, row in enumerate(rows):
        a, b = row[:2]
        if i + 1 < len(rows):
            b = min(b, rows[i + 1][0])
        if b <= a:
            continue
        text = lines(row, lang if lang != 3 else 0)
        if fmt == "srt":
            out.append(f"{i + 1}\n{stamp(a)} --> {stamp(b)}\n{text}\n")
        elif fmt == "ass":
            out.append(
                f"Dialogue: 0,{stamp(a, True)},{stamp(b, True)},Default,,0,0,0,,"
                + text.replace("{", "（").replace("}", "）").replace("\n", r"\N")
            )
        else:
            out.append(stamp(a)[:8] + "  " + text)
    return "\n".join(out) + "\n"


DEFAULT.update(
    key="",
    theme="D",
    dan=True,
    danFps=0,
    images=True,
    seven=True,
    animate=True,
    original=True,
    chatSize=15,
    danSize=20,
    danfont="Microsoft YaHei UI",
    speed=10,
    density=5,
    area=55,
    alpha=92,
    name=False,
    merge=True,
    danlang=0,
    danColor="#ffffff",
    varColor=False,
    danStroke=1,
    avoid=True,
    filter=False,
    sync=1,
    chatDelay=5,
    strict=True,
    level=2,
    look=1.2,
    jump=True,
    style=1,
    terms={},
    channels={},
    sidebar=312,
    geometrySize=[1270, 790],
    shortcuts={},
    hide=True,
)
ICONS = json.loads((ROOT / "icons.json").read_text("utf8"))


def icon(name, color):
    svg = QSvgRenderer(ICONS[name].replace("currentColor", color).encode())
    pix = QPixmap(48, 48)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    svg.render(p)
    p.end()
    ico = QIcon(pix)
    ico.addPixmap(pix, QIcon.Active)
    ico.addPixmap(pix, QIcon.Normal, QIcon.On)
    return ico


class WheelBlock(QObject):
    def eventFilter(self, w, e):
        if e.type() == QEvent.Wheel and isinstance(w, (QComboBox, QAbstractSpinBox, QSlider, QFontComboBox)):
            if isinstance(w, QComboBox) and w.view().isVisible():
                return False
            ancestor = w.parentWidget()
            while ancestor is not None and not isinstance(ancestor, QScrollArea):
                ancestor = ancestor.parentWidget()
            if ancestor is not None:
                bar = ancestor.verticalScrollBar()
                move = e.pixelDelta().y() or round(e.angleDelta().y() / 120 * 3 * max(15, bar.singleStep()))
                bar.setValue(bar.value() - move)
                e.accept()
            else:
                e.ignore()
            return True
        return False


def button(label, fn, image="", tip="", kind=""):
    b = QPushButton(label)
    b.setProperty("glyph", image)
    b.setProperty("kind", kind)
    b.clicked.connect(lambda checked=False: fn())
    b.setCursor(Qt.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    if image:
        b.setIconSize(QSize(19, 19))
    b.setFocusPolicy(Qt.NoFocus)
    return b


def box(widgets, vertical=False, margin=0, spacing=7, parent=None):
    v = parent if parent is not None else QWidget()
    layout = (QVBoxLayout if vertical else QHBoxLayout)(v)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(spacing)
    for x in widgets:
        if x is None:
            layout.addStretch()
        elif isinstance(x, tuple):
            layout.addWidget(*x)
        else:
            layout.addWidget(x)
    return v


def label(text, kind=""):
    q = QLabel(text)
    q.setTextFormat(Qt.PlainText)
    q.setObjectName(kind)
    return q


def painticons(w, theme):
    for b in w.findChildren(QPushButton):
        name = b.property("glyph")
        if not name:
            continue
        hot = b.property("active")
        col = (
            ("#2267b7" if theme == "D" else "#ffba80") if hot else ("#334460" if theme == "D" else "#ecedf3")
        )
        if b.property("kind") == "brand":
            col = "#1960af" if theme == "D" else "#ffb374"
        if b.property("kind") == "primary":
            col = "#ffffff" if theme == "D" else "#201913"
        b.setIcon(icon(name, col))


def style(theme):
    d = theme == "D"
    base, card, ink, dim, stroke, accent, hover, alt, inv = (
        ("#eff3f9", "#ffffff", "#172335", "#536780", "#dbe2ec", "#165cae", "#e5eefb", "#e8f1ff", "white")
        if d
        else (
            "#101115",
            "#191b22",
            "#f3f4fa",
            "#abb0c0",
            "#32343e",
            "#ffb87a",
            "#282b34",
            "#392c26",
            "#241610",
        )
    )
    return f"""
    QWidget {{font:14px 'Microsoft YaHei UI';color:{ink};background:transparent;selection-background-color:{accent};selection-color:{inv}}}
    QWidget#root,QDialog,QMessageBox,QInputDialog {{background:{base}}}
    QWidget#panel,QWidget#strip,QWidget#form,QMenu,QComboBox QAbstractItemView {{background:{card};border:1px solid {stroke};border-radius:10px}}
    QWidget#float {{background:rgba(16,17,21,222);border:1px solid #353638;border-radius:12px}}
    QLabel#brand {{font:bold 23px 'Segoe UI';color:{accent}}}
    QLabel#title {{font:bold 18px 'Microsoft YaHei UI'}}
    QLabel#muted,QLabel#status {{font-size:12px;color:{dim}}}
    QLabel#hint {{color:{accent};font-size:13px}}
    QLabel#live {{color:#ee5868;font:bold 12px 'Segoe UI'}}
    QLabel#hot {{font-size:14px;color:{accent};font-weight:600}}
    QLineEdit,QSpinBox,QDoubleSpinBox,QComboBox,QPlainTextEdit {{background:{card};border:1px solid {stroke};padding:6px 8px;border-radius:6px;min-height:19px}}
    QLineEdit:focus,QSpinBox:focus,QDoubleSpinBox:focus,QComboBox:focus {{border-color:{accent}}}
    QComboBox::drop-down {{border:0;width:19px}}
    QListWidget,QTextBrowser {{border:none;background:transparent;outline:none}}
    QListWidget::item:selected,QMenu::item:selected {{background:{alt};color:{accent};border-radius:6px}}
    QMenu::item {{padding:9px 19px}}
    QPushButton {{padding:7px 10px;border:1px solid transparent;border-radius:7px;min-height:19px}}
    QPushButton:hover {{background:{hover}}}
    QPushButton[kind="pill"] {{border-color:{stroke};background:{card};border-radius:9px}}
    QPushButton[active="true"] {{color:{accent};background:{alt};font-weight:600}}
    QPushButton[kind="nav"] {{text-align:left;padding:10px 12px}}
    QPushButton[kind="primary"] {{background:{accent};color:{inv};font-weight:600;padding:7px 14px}}
    QPushButton[kind="primary"]:hover {{background:{"#307ad0" if d else "#fda55d"}}}
    QPushButton[kind="brand"] {{font:bold 22px 'Segoe UI';padding:4px 8px}}
    QPushButton:disabled,QWidget:disabled {{color:#888f9e}}
    QSlider::groove:horizontal {{height:5px;background:{stroke};border-radius:2px}}
    QSlider::sub-page:horizontal {{background:{accent};border-radius:2px}}
    QSlider::handle:horizontal {{background:{accent};width:14px;border-radius:7px;margin:-5px 0}}
    QScrollArea {{border:0}}
    QScrollBar:vertical {{width:7px;border:0;background:transparent}}
    QScrollBar::handle:vertical {{background:{"#bac8d8" if d else "#494b55"};min-height:24px;border-radius:3px}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0}}
    QCheckBox {{spacing:9px}}
    QCheckBox::indicator {{width:17px;height:17px;border:1px solid {dim};border-radius:5px}}
    QCheckBox::indicator:checked {{background:{accent};border:3px solid {alt};width:13px;height:13px}}
    QSplitter::handle {{background:transparent}}
    """


LEVELS = ["极速 · 独立短句", "均衡 · 参考前文", "高质量 · 前后文", "深入 · 等待更完整语境", "自定义"]


def mark(b, on):
    b.setProperty("active", on)
    b.style().unpolish(b)
    b.style().polish(b)


class Preview(QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.emote = next(iter(dialog.w.images.cache), None)
        self.setFixedHeight(140)

    def paintEvent(self, e):
        c = self.dialog.draft
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        grad = QLinearGradient(0, 0, self.width(), 140)
        grad.setColorAt(0, QColor("#172735"))
        grad.setColorAt(1, QColor("#473632"))
        p.setBrush(grad)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(self.rect(), 10, 10)
        f = fontof(c["danSize"], True, c["danfont"])
        parts = [("", "这画面简直电影级  ")]
        cache = self.dialog.w.images
        if self.emote:
            parts.append((self.emote, "表情"))
        else:
            parts.append(("", "😂"))
        p.setOpacity(c["alpha"] / 100)
        drawparts(
            p,
            cache,
            pieces(parts, f, int(c["danSize"] * 1.45)),
            24,
            12,
            f,
            c["danColor"],
            c["images"],
            c["animate"],
            c["danStroke"],
        )
        p.setOpacity(1)
        s = lines([0, 0, "This looks like a movie.", "兄弟们，这画面跟电影一样。"], c["lang"])
        p.setFont(fontof(min(31, c["size"]), True, c["font"]))
        bounds = p.boundingRect(self.rect(), Qt.AlignCenter, s)
        bounds.moveCenter(QPoint(self.width() // 2, 96 - min(20, c["bottom"] // 2)))
        p.fillRect(bounds.adjusted(-7, 0, 7, 0), QColor(0, 0, 0, int(255 * c["bg"] / 100)))
        p.setPen(QColor(c["color"]))
        p.drawText(bounds, Qt.AlignCenter, s)
        p.end()


class Settings(QDialog):
    def __init__(self, w, index=0):
        super().__init__(w)
        self.w = w
        self.draft = copy.deepcopy(w.c)
        self.saved = copy.deepcopy(w.c)
        self.stack = []
        self.fields = {}
        self.rows = []
        self.preview = []
        self.setWindowTitle("Echo  ·  设置中心")
        self.resize(
            min(915, w.screen().availableGeometry().width() - 40),
            min(745, w.screen().availableGeometry().height() - 80),
        )
        self.setStyleSheet(style(w.c["theme"]))
        self.pages = QStackedWidget()
        self.buttons = []
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索设置")
        self.search.textChanged.connect(self.filter)
        left = box([label("Echo  /  设置", "title"), self.search], True, 12, 8)
        left.setFixedWidth(192)
        self.changedLabel = label("", "hint")
        self.title = label("", "title")
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(24)
        # Attach the empty stack first so populated pages never need reparenting.
        right = box([self.title, self.hint, (self.pages, 1)], True, 19)
        right.setObjectName("form")
        box([(box([left, (right, 1)]), 1)], True, 12, parent=self)

        def page(title, iconname, desc, preview=False):
            k = len(self.buttons)
            b = button(title, lambda: self.switch(k), iconname, "", "nav")
            self.buttons.append((b, desc))
            left.layout().addWidget(b)
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            inner = box([], True, 6, 6)
            self.body = inner.layout()
            self.body.setAlignment(Qt.AlignTop)
            if preview:
                pr = Preview(self)
                self.preview.append(pr)
                self.body.addWidget(pr)
            sc.setWidget(inner)
            self.pages.addWidget(sc)

        def add(k, title, opts=None, detail=""):
            v = self.draft[k]
            if isinstance(opts, list):
                ed = QComboBox()
                ed.addItems(opts)
                ed.setCurrentIndex(int(v))
                ed.currentIndexChanged.connect(lambda val: self.modify(k, val))
            elif isinstance(v, bool):
                ed = QCheckBox("开启")
                ed.setChecked(v)
                ed.toggled.connect(lambda val: self.modify(k, val))
            elif k in ("danfont", "font"):
                ed = QFontComboBox()
                ed.setCurrentFont(QFont(v))
                ed.currentFontChanged.connect(lambda f: self.modify(k, f.family()))
            elif isinstance(opts, tuple):
                low, high, step, suffix = opts
                ed = QDoubleSpinBox() if step < 1 else QSpinBox()
                if step < 1:
                    ed.setDecimals(1)
                ed.setRange(low, high)
                ed.setSingleStep(step)
                ed.setSuffix(suffix)
                ed.setValue(v)
                ed.setKeyboardTracking(False)
                ed.valueChanged.connect(lambda val: self.modify(k, val))
            else:
                ed = QLineEdit(str(v))
                ed.textEdited.connect(lambda val: self.modify(k, val))
                if k == "key":
                    ed.setEchoMode(QLineEdit.Password)
            ed.setMinimumWidth(172)
            ed.setMaximumWidth(265)
            lb = label(title)
            labels = [lb]
            if detail:
                # Showing an unparented label creates a temporary top-level window.
                hint = label(detail, "muted")
                hint.setWordWrap(True)
                labels.append(hint)
            row = box([(box(labels, True, 0, 2), 1), ed], False, 9)
            self.body.addWidget(row)
            self.fields[k] = (ed, lb, title, row)
            self.rows.append((k, title + detail, len(self.buttons) - 1))
            return ed

        page("外观与布局", "PanelsTopLeft", "主界面右上角也可以直接切换，播放和推理不会重启。")
        self.draft["layoutID"] = int(w.c["theme"] == "A")
        self.saved["layoutID"] = self.draft["layoutID"]
        add("layoutID", "观看布局", ["D  ·  原生桌面", "A  ·  沉浸影院"])
        add("hide", "影院自动隐藏控制栏", detail="鼠标静止 3 秒后收起，移动鼠标重新显示。")
        add("chat", "打开观众聊天")
        add("dan", "显示滚动弹幕")
        page("播放与延迟", "Clock3", "切换时保留播放。按语音片段统计近 120 秒耗时，另加 0.5 秒。")
        self.budget = label("", "hint")
        self.budget.setWordWrap(True)
        self.body.addWidget(self.budget)
        add("level", "翻译质量", LEVELS)
        add("mode", "延迟策略", ["自动跟随下限", "手动指定", "低延迟 · 不等后句"])
        add("delay", "期望附加延迟", (0, 30, 0.1, " s"), "下限更高时自动保护，不改变质量档。")
        self.delayBar = QSlider(Qt.Horizontal)
        self.delayBar.setRange(0, 300)
        self.delayBar.setValue(round(w.c["delay"] * 10))
        self.delayBar.valueChanged.connect(lambda x: self.fields["delay"][0].setValue(x / 10))
        self.body.addWidget(self.delayBar)
        self.body.addWidget(
            box(
                [
                    button(str(v) + "s", lambda v=v: self.preset(v), "", "", "pill")
                    for v in [2, 3, 5, 8, 10, 15, 30]
                ]
            )
        )
        add("strict", "严格保护", detail="开启用近期最大耗时，关闭用 P99。样本不足时保守估算。")
        add("jump", "缩短延迟时快速追赶", detail="开启可跳过部分内容，关闭使用缓慢变速。")
        add("look", "自定义等后句时长", (0, 3, 0.1, " s"))
        self.draft["qualityID"] = [1080, 720, 480, 360, 160].index(w.c["quality"])
        self.saved["qualityID"] = self.draft["qualityID"]
        add("qualityID", "清晰度 · 下次播放", ["1080p", "720p", "480p", "360p", "160p"])
        page("主播字幕", "Captions", "预览随编辑变化，应用后更新直播画面。", True)
        add("lang", "显示内容", ["中文", "中英双语", "英文", "关闭"])
        add("font", "字体")
        add("size", "字号", (14, 66, 1, " px"))
        add("offset", "字幕偏移", (-5000, 5000, 50, " ms"), "正值推迟字幕。")
        add("bg", "背景不透明度", (0, 100, 1, "%"))
        add("bottom", "距底部", (0, 70, 1, "%"))
        add("stroke", "描边", (0, 6, 1, " px"))
        add("shadow", "显示阴影")
        add("color", "文字颜色", detail="例如 #FFFFFF")
        page("弹幕与表情", "Smile", "仅叠加在本地画面上。表情图片按需从公开 CDN 下载。", True)
        add(
            "danFps",
            "弹幕刷新率",
            ["自动 · 跟随屏幕"] + [f"{hz} 帧/秒" for hz in DAN_RATES[1:]],
            "最高 240 帧/秒。只调流畅度，不改变滚动速度。",
        )
        add("images", "显示表情图片", detail="关闭后显示表情名称。")
        add("seven", "7TV 社区表情", detail="只匹配原始大小写的独立名称，频道词优先。")
        add("animate", "播放 GIF / WebP 动图")
        add("danlang", "弹幕语言", ["中文", "中英双语", "原文"])
        add("danfont", "弹幕字体")
        add("danSize", "字号", (12, 42, 1, " px"))
        add("alpha", "弹幕不透明度", (15, 100, 1, "%"))
        add("density", "最大轨道数", (1, 15, 1, " 行"))
        add("area", "画面顶部区域", (15, 100, 1, "%"))
        add("speed", "横穿屏幕用时", (4, 25, 1, " s"))
        add("danStroke", "描边", (0, 3, 1, " px"))
        add("danColor", "固定颜色")
        add("varColor", "多彩弹幕")
        add("merge", "合并相同弹幕")
        add("filter", "过滤纯标点与数字")
        add("avoid", "避开主播字幕")
        add("name", "显示用户名")
        page("观众聊天", "MessageSquareText", "设置同时控制侧栏和滚动弹幕的出现时间。实时模式可能剧透。")
        add("sync", "时间同步", ["实时接收", "跟随画面", "独立延迟"])
        add("chatDelay", "独立延迟", (0, 60, 0.5, " s"))
        add("original", "侧栏保留英文")
        add("chatSize", "聊天字号", (12, 24, 1, " px"))
        add("style", "短评语气", ["忠实", "自然口语", "中文弹幕"])
        self.terms = QPlainTextEdit()
        self.terms.setPlaceholderText("每行一个频道词条，例如\nno shot=不可能吧")
        self.terms.setPlainText("\n".join(k + "=" + v for k, v in w.c["terms"].items()))
        self.terms.textChanged.connect(
            lambda: self.modify(
                "terms",
                {
                    a.strip().casefold(): b.strip()
                    for line in self.terms.toPlainText().splitlines()
                    if "=" in line
                    for a, b in [line.split("=", 1)]
                    if a.strip() and b.strip()
                },
            )
        )
        self.body.addWidget(label("频道词库  ·  每行 英文=中文", "hint"))
        self.body.addWidget(self.terms)
        page("识别与翻译", "Languages", "模型、设备和接口配置下次播放生效。本地译文不会发回直播间。")
        self.models = sorted(x.name for x in (ROOT / "models").iterdir() if (x / "tokenizer.json").exists())
        for k, title, opts, idx in [
            (
                "asrID",
                "语音识别模型",
                self.models,
                self.models.index(w.c["asr"]) if w.c["asr"] in self.models else 0,
            ),
            ("devID", "识别设备", ["优先 NVIDIA", "仅 CPU"], int(w.c["device"] == "cpu")),
            (
                "mtID",
                "本地翻译模型",
                ["HY-MT 7B", "HY-MT 1.8B", "Argos 快速"],
                0 if w.c["strong"] and w.c["mt"] == "7B" else 1 if w.c["strong"] else 2,
            ),
        ]:
            self.draft[k] = idx
            self.saved[k] = idx
            add(k, title, opts)
        add("context", "上下文翻译")
        add("api", "使用外部接口", detail="启用时将主播英文台词和前文发往所填接口。")
        add("url", "接口地址（含 /v1）")
        add("model", "模型名")
        add("key", "密钥 · 仅本次运行")
        page("快捷键", "Keyboard", "填写组合键名称，例如 Ctrl+L。输入直播间地址时暂停播放器快捷键。")
        for tag, (title, seq) in w.keys.items():
            k = "key_" + tag
            self.saved[k] = self.draft[k] = w.c["shortcuts"].get(tag, seq)
            add(k, title, detail="例如 " + seq)
        left.layout().addStretch()
        left.layout().addWidget(label("Echo  2.0", "muted"))
        opts = box(
            [
                button("恢复本页默认", self.restore, "RotateCcw"),
                button("撤销", self.undo),
                self.changedLabel,
                None,
                button("取消", self.reject),
                button("应用", self.apply, "", "", "pill"),
                button("保存并关闭", self.save, "Check", "", "primary"),
            ],
            False,
            8,
        )
        self.layout().addWidget(opts)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self.switch(index)
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.stats)
        self.timer.start(500)
        self.stats()

    def preset(self, v):
        self.fields["mode"][0].setCurrentIndex(1)
        self.fields["delay"][0].setValue(v)

    def stats(self):
        if self.pages.currentIndex() != 1:
            return
        p = self.w.player
        c = self.draft
        low = (
            p.minimum
            if p and c["level"] == p.cfg["level"] and c["strict"] == p.cfg["strict"]
            else [1.8, 2.8, 3.2, 5.1, 3.2][c["level"]]
        )
        actual = max(0, p.edge - max(0, p.clock)) if p else 0
        target = low if c["mode"] != 1 else max(low, c["delay"])
        self.budget.setText(
            f"实际缓冲 {actual:.1f} s     保护下限 {low:.1f} s     生效目标 {min(30, target):.1f} s"
            + ("   · 超过缓冲上限" if low > 30 else "   · 校准中" if not p or p.warming else "")
        )

    def filter(self, s):
        for i, (b, _) in enumerate(self.buttons):
            b.setVisible(s in b.text() or any(s in title for k, title, j in self.rows if j == i))
        first = next((i for i, (b, _) in enumerate(self.buttons) if not b.isHidden()), None)
        if first is not None:
            self.switch(first)

    def switch(self, i):
        self.pages.setCurrentIndex(i)
        self.stats()
        self.title.setText(self.buttons[i][0].text())
        self.hint.setText(self.buttons[i][1])
        for j, (b, _) in enumerate(self.buttons):
            mark(b, i == j)
        painticons(self, self.w.c["theme"])

    def modify(self, k, v):
        if self.draft[k] == v:
            return
        self.stack.append((k, self.draft[k]))
        self.draft[k] = v
        self.refresh()

    def refresh(self):
        for k, (ed, lb, title, row) in self.fields.items():
            if k in ("url", "model", "key"):
                row.setVisible(self.draft["api"])
            if k == "look":
                row.setVisible(self.draft["level"] == 4)
            if k == "chatDelay":
                row.setVisible(self.draft["sync"] == 2)
            lb.setText(("●  " if self.draft[k] != self.saved[k] else "") + title)
        with QSignalBlocker(self.delayBar):
            self.delayBar.setValue(round(self.draft["delay"] * 10))
        self.changedLabel.setText("有未应用的修改" if self.saved != self.draft else "")
        for pr in self.preview:
            pr.update()
        self.stats()

    def setval(self, k, v):
        if k == "terms":
            with QSignalBlocker(self.terms):
                self.terms.setPlainText("\n".join(a + "=" + b for a, b in v.items()))
            self.draft[k] = v
            return
        ed = self.fields[k][0]
        with QSignalBlocker(ed):
            if isinstance(ed, QFontComboBox):
                ed.setCurrentFont(QFont(v))
            elif isinstance(ed, QComboBox):
                ed.setCurrentIndex(v)
            elif isinstance(ed, QCheckBox):
                ed.setChecked(v)
            elif isinstance(ed, QLineEdit):
                ed.setText(v)
            else:
                ed.setValue(v)
        self.draft[k] = v

    def undo(self):
        if self.stack:
            self.setval(*self.stack.pop())
            self.refresh()

    def restore(self):
        idx = self.pages.currentIndex()
        for k, t, i in self.rows:
            if i != idx:
                continue
            v = DEFAULT.get(
                k,
                {"asrID": self.models.index("large-v3-turbo") if "large-v3-turbo" in self.models else 0}.get(
                    k, 0
                ),
            )
            if k.startswith("key_"):
                v = self.w.keys[k[4:]][1]
            if self.draft[k] != v:
                self.stack.append((k, self.draft[k]))
                self.setval(k, v)
        self.refresh()

    def apply(self):
        c = self.draft
        if any(not QColor(c[k]).isValid() for k in ["color", "danColor"]):
            QMessageBox.warning(self, "颜色", "请输入有效颜色，例如 #FFFFFF")
            return False
        keys = {tag: QKeySequence(c["key_" + tag]).toString() for tag in self.w.keys}
        if len(set(keys.values())) != len(keys) or any(not x for x in keys.values()):
            QMessageBox.warning(self, "快捷键", "请使用有效、互不重复的快捷键")
            return False
        w = self.w
        prev = w.c.copy()
        w.c.update(
            {
                k: v
                for k, v in c.items()
                if k in DEFAULT
                and k not in ("theme", "asr", "mt", "strong", "device", "quality", "shortcuts")
            }
        )
        w.c.update(
            theme="A" if c["layoutID"] else "D",
            asr=self.models[c["asrID"]],
            device="cpu" if c["devID"] else "auto",
            mt="1.8B" if c["mtID"] == 1 else "7B",
            strong=c["mtID"] != 2,
            quality=[1080, 720, 480, 360, 160][c["qualityID"]],
            shortcuts=keys,
        )
        w.apply(prev)
        self.saved = copy.deepcopy(c)
        self.stack.clear()
        self.refresh()
        if prev["theme"] != w.c["theme"]:
            self.setStyleSheet(style(w.c["theme"]))
            self.switch(self.pages.currentIndex())
        return True

    def save(self):
        if self.apply():
            self.accept()

    def reject(self):
        if (
            self.saved != self.draft
            and QMessageBox.question(
                self, "取消更改", "放弃尚未应用的修改？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            != QMessageBox.Yes
        ):
            return
        super().reject()


class Window(QWidget):
    keys = {
        "toggleTheme": ("切换 A / D", "Ctrl+Shift+L"),
        "toggleDan": ("视频弹幕", "D"),
        "toggleChat": ("观众聊天", "T"),
        "toggleSub": ("主播字幕", "C"),
        "toggleHistory": ("字幕记录", "H"),
        "full": ("全屏", "F"),
        "pause": ("暂停 / 继续", "Space"),
        "mute": ("静音", "M"),
        "settings": ("设置", "Ctrl+,"),
        "delay": ("延迟与翻译", "Ctrl+L"),
    }

    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.c = copy.deepcopy(DEFAULT)
        if not (ROOT / "models/large-v3-turbo/model.bin").exists():
            self.c.update(asr="small.en", strong=False, version=3)
        try:
            self.c.update(json.loads(CONF.read_text("utf-8-sig")))
        except (OSError, ValueError):
            pass
        c = self.c
        if not isinstance(c["danFps"], int) or c["danFps"] not in range(len(DAN_RATES)):
            c["danFps"] = 0
        if not (ROOT / "models/large-v3-turbo/model.bin").exists() and c.get("asr") == "large-v3-turbo":
            c["asr"] = "small.en"
        if "version" not in c:
            c.update(quality=1080)
        c["version"] = 3
        self.setWindowTitle("Echo   ·   直播译幕")
        self.player = None
        self.pip = False
        self.rows = []
        self.pending = []
        self.demoRun = False
        self.lastLang = 1
        self.chatRev = None
        self.nextChat = 0
        self.nextStatus = 0
        self.channelName = self.name(c["src"])
        self.lastMouse = now()
        self.danRows = []
        self.danEpoch = -1
        self.page = 0
        self.hideBars = False
        self.settingsOpen = False
        self.lastAnimated = 0
        self.images = Emotes()
        self.resize(*c["geometrySize"])
        self.setMinimumSize(850, 520)
        self.root = QVBoxLayout(self)
        self.src = QLineEdit(c["src"])
        self.src.setMinimumWidth(90)
        self.src.setFocusPolicy(Qt.ClickFocus)
        self.src.setPlaceholderText("KICK 频道名或 Twitch / YouTube 直播链接")
        self.src.setToolTip("输入 xqc 看 KICK，或粘贴 twitch.tv/xqc、YouTube 直播链接")
        self.src.returnPressed.connect(self.toggle)
        self.src.textChanged.connect(self.share_visibility)
        self.go = button("开始观看", self.toggle, "Play", "", "primary")
        self.share = button("网页翻译", self.share_tab, "", "直连不可用时，在浏览器共享直播标签页和声音")
        self.demo = button("试看", lambda: self.begin(True), "MonitorPlay", "播放本地样片")
        self.a = button("A  影院", lambda: self.setTheme("A"), "Moon", "沉浸影院")
        self.d = button("D  桌面", lambda: self.setTheme("D"), "Sun", "原生桌面")
        self.gear = button("", self.settings, "Settings", "设置中心")
        self.logo = button("Echo", self.only, "AudioLines", "隐藏侧栏", "brand")
        self.logo.setIconSize(QSize(28, 28))
        self.top = box(
            [self.logo, (self.src, 1), self.go, self.share, self.demo, self.d, self.a, self.gear], False, 5, 7
        )
        self.share_visibility(self.src.text())
        self.view = Screen(self)
        self.view.setFocusPolicy(Qt.ClickFocus)
        self.view.setObjectName("screen")
        self.view.installEventFilter(self)
        self.top.setMouseTracking(True)
        self.canvas = QWidget()
        self.col = QVBoxLayout(self.canvas)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.col.setSpacing(8)
        self.col.addWidget(self.view, 1)
        navs = [
            ("观看", "MonitorPlay", self.only),
            ("聊天", "MessageSquareText", self.toggleChat),
            ("历史", "History", self.toggleHistory),
            ("延迟", "Clock3", self.delay),
            ("弹幕", "Smile", lambda: self.settings(3)),
            ("设置", "Settings", self.settings),
        ]
        navbuttons = []
        for text, glyph, fn in navs:
            if text == "设置":
                navbuttons.append(None)
            nb = button(text, fn, glyph, text)
            nb.setFixedWidth(80)
            nb.setMinimumHeight(43)
            navbuttons.append(nb)
        self.rail = box(navbuttons, True, 0, 6)
        self.chatButton = button("观众聊天", lambda: self.showSide(0), "MessageSquareText")
        self.histButton = button("字幕记录", lambda: self.showSide(1), "History")
        self.chatTitle = label("等待聊天", "muted")
        self.chatTitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.list = QListWidget()
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setItemDelegate(SideDelegate(self))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.contextChat)
        self.list.itemDoubleClicked.connect(lambda i: self.messageMenu(i.data(Qt.UserRole), QCursor.pos()))
        self.find = QLineEdit()
        self.find.setPlaceholderText("搜索中英文字幕")
        self.history = QListWidget()
        self.history.setWordWrap(True)
        self.history.setSpacing(6)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self.historyMenu)
        self.find.textChanged.connect(self.searchHistory)
        self.stack = QStackedWidget()
        self.stack.addWidget(
            box(
                [
                    box(
                        [
                            (self.chatTitle, 1),
                            button("", lambda: self.settings(4), "SlidersHorizontal", "聊天设置"),
                        ],
                        False,
                        5,
                    ),
                    (self.list, 1),
                    box(
                        [
                            button("弹幕与表情", lambda: self.settings(3), "Smile"),
                            None,
                            button("词库", lambda: self.settings(4), "BookOpenText"),
                        ],
                        False,
                        3,
                    ),
                ],
                True,
                2,
                0,
            )
        )
        self.stack.addWidget(
            box([self.find, (self.history, 1), button("导出字幕", self.save, "Download")], True, 8)
        )
        self.side = box(
            [
                box(
                    [self.chatButton, self.histButton, None, button("", self.closeSide, "X", "收起")],
                    False,
                    6,
                    1,
                ),
                (self.stack, 1),
            ],
            True,
            0,
            0,
        )
        self.side.setMinimumWidth(288)
        self.side.setMaximumWidth(550)
        self.side.setObjectName("panel")
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(9)
        self.split.addWidget(self.canvas)
        self.split.addWidget(self.side)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setSizes([self.width() - 120 - c["sidebar"], c["sidebar"]])
        self.split.splitterMoved.connect(lambda *_: self.list.doItemsLayout())
        self.body = box([self.rail, (self.split, 1)], False, 0, 7)
        self.pauseBtn = button("", self.pause, "Pause", "暂停 / 继续")
        self.muteBtn = button("", self.mute, "Volume2", "静音")
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(c["volume"])
        self.vol.setFixedWidth(80)
        self.vol.valueChanged.connect(self.volume)
        self.delayBtn = button("5.0 s", self.delay, "Clock3", "调节附加延迟和翻译质量")
        self.danBtn = button("弹幕", self.toggleDan, "MessagesSquare", "滚动弹幕")
        self.subBtn = button("", self.toggleSub, "Captions", "切换主播字幕")
        self.chatBtn = button("", self.toggleChat, "MessageSquareText", "观众聊天")
        self.live = label("Echo", "live")
        self.live.setContentsMargins(9, 0, 6, 0)
        self.nameTag = label(self.channelName[:14], "hot")
        self.pipBtn = button("", self.mini, "PictureInPicture2", "小窗")
        self.fullBtn = button("", self.full, "Maximize", "全屏")
        self.control = box(
            [
                self.pauseBtn,
                self.muteBtn,
                self.vol,
                self.live,
                self.nameTag,
                None,
                self.delayBtn,
                self.danBtn,
                self.subBtn,
                self.chatBtn,
                button("", lambda: self.settings(2), "SlidersHorizontal", "字幕样式"),
                self.pipBtn,
                self.fullBtn,
            ],
            False,
            7,
            2,
        )
        self.info = label("本地翻译   ·   输入 KICK 频道名，或粘贴 Twitch / YouTube 直播链接", "status")
        self.root.addWidget(self.top)
        self.root.addWidget(self.body, 1)
        self.root.addWidget(self.info)
        self.bind()
        self.setTheme(c["theme"], False)
        self.view.setFocus()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)
        self.cursor = QCursor.pos()

    @staticmethod
    def name(src):
        try:
            return parse_source(src).key
        except ValueError:
            return ""

    def bind(self):
        for old in getattr(self, "shortcuts", []):
            old.setEnabled(False)
            old.deleteLater()
        self.shortcuts = []
        for name, (_, key) in self.keys.items():
            s = QShortcut(QKeySequence(self.c["shortcuts"].get(name, key)), self)
            s.activated.connect(getattr(self, name))
            self.shortcuts.append(s)

    def config(self):
        if not self.pip and not self.isFullScreen() and not self.isMaximized():
            self.c["geometrySize"] = [self.width(), self.height()]
        if self.side.isVisible():
            self.c["sidebar"] = self.side.width()
        c = self.c
        c["volume"] = self.vol.value()
        c["src"] = self.src.text().strip()
        if self.channelName:
            c["channels"][self.channelName] = {
                k: copy.deepcopy(c[k])
                for k in ["terms", "style", "delay", "mode", "level", "lang", "size", "sync", "filter"]
            }
        data = {k: v for k, v in c.items() if k != "key"}
        if self.name(c["src"]) != self.channelName:
            data["terms"] = {}
            data.update(c["channels"].get(self.name(c["src"]), {}))
        if "?" in data["url"]:
            data["url"] = ""
        try:
            src = parse_source(data["src"])
            data["src"] = src.url if src.kind in ("kick", "youtube", "twitch") else DEFAULT["src"]
        except ValueError:
            data["src"] = DEFAULT["src"]
        tmp = CONF.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
            tmp.replace(CONF)
        except OSError:
            self.info.setText("保存设置失败，请检查目录写入权限。")

    def overlay(self):
        return self.c["theme"] == "A" or self.isFullScreen()

    def toggleTheme(self):
        self.setTheme("D" if self.c["theme"] == "A" else "A")

    def setTheme(self, t, persist=True):
        self.c["theme"] = t
        self.setStyleSheet(style(t))
        self.setWindowIcon(icon("AudioLines", "#367dd4" if t == "D" else "#ffaf72"))
        self.chrome()
        if persist:
            self.config()

    def chrome(self):
        floating = self.overlay()
        self.top.hide()
        self.control.hide()
        if floating:
            self.top.setParent(self.view)
            self.control.setParent(self.view)
            self.top.setObjectName("float")
            self.control.setObjectName("float")
            self.top.setStyleSheet(style("A"))
            self.control.setStyleSheet(style("A"))
        else:
            self.top.setParent(self)
            self.control.setParent(self.canvas)
            self.top.setObjectName("header")
            self.control.setObjectName("strip")
            self.top.setStyleSheet("")
            self.control.setStyleSheet("")
            self.src.show()
            self.logo.show()
            self.root.insertWidget(0, self.top)
            self.col.addWidget(self.control)
        self.root.setContentsMargins(*([0] * 4 if floating else [12, 7, 12, 8]))
        self.root.setSpacing(0 if floating else 7)
        self.rail.setVisible(not floating and not self.pip)
        self.info.setVisible(not floating and not self.pip)
        if self.page == 0:
            self.stack.setCurrentIndex(0)
        self.side.setVisible((self.c["chat"] or self.page == 1) and not self.pip and not self.isFullScreen())
        self.setMinimumSize(*((280, 158) if self.pip else (850, 520)))
        if self.pip:
            self.top.hide()
            self.control.hide()
        if not floating:
            self.demo.show()
        self.showBars()
        self.icons()
        QTimer.singleShot(0, self.place)

    def icons(self):
        mark(self.a, self.c["theme"] == "A")
        mark(self.d, self.c["theme"] == "D")
        mark(self.chatButton, self.page == 0)
        mark(self.histButton, self.page == 1)
        mark(self.danBtn, self.c["dan"])
        mark(self.chatBtn, self.c["chat"] and self.page == 0)
        mark(self.subBtn, self.c["lang"] != 3)
        self.pauseBtn.setProperty("glyph", "Play" if self.player and self.player.paused else "Pause")
        self.fullBtn.setProperty("glyph", "Minimize" if self.isFullScreen() else "Maximize")
        self.go.setProperty("glyph", "Square" if self.player else "Play")
        self.muteBtn.setProperty("glyph", "VolumeX" if self.vol.value() == 0 else "Volume2")
        self.delayBtn.setText(f"{self.player.target if self.player else self.c['delay']:.1f} s")
        painticons(self, self.c["theme"])
        if self.overlay():
            painticons(self.top, "A")
            painticons(self.control, "A")

    def place(self):
        w, h = self.view.width(), self.view.height()
        self.nameTag.setVisible(w > 760)
        self.chatBtn.setVisible(w > 475)
        self.subBtn.setVisible(w > 420)
        self.vol.setVisible(w > 640)
        self.live.setVisible(w > 585)
        self.danBtn.setText("弹幕" if w > 680 else "")
        self.pipBtn.setVisible(w > 540)
        if not self.overlay():
            return
        self.demo.setVisible(w > 760 and not self.player)
        self.src.setVisible(w > 700 or not self.player)
        self.logo.setVisible(w > 600)
        self.go.setText("停止" if self.player else "开始观看")
        self.top.setGeometry(14, 12, max(200, w - 28), 54)
        self.control.setGeometry(12, h - 66, max(200, w - 24), 54)

    def reveal(self):
        if self.settingsOpen:
            return
        self.lastMouse = now()
        if self.hideBars:
            self.showBars()

    def showBars(self):
        self.lastMouse = now()
        if self.pip:
            return
        self.hideBars = False
        self.top.show()
        self.control.show()
        self.place()

    def eventFilter(self, obj, e):
        if obj == self.view and e.type() == QEvent.Resize:
            if hasattr(self, "control"):
                self.place()
        return False

    def volume(self, v):
        self.c["volume"] = v
        if self.player:
            self.player.volume = v / 100
        self.muteBtn.setIcon(icon("Volume2" if v else "VolumeX", "#edf1fc" if self.overlay() else "#344665"))

    def mute(self):
        if self.vol.value():
            self.recover = self.vol.value()
            self.vol.setValue(0)
        else:
            self.vol.setValue(getattr(self, "recover", 45))

    def pause(self):
        if not self.player:
            return
        self.player.paused = not self.player.paused
        self.icons()
        self.reveal()

    def only(self):
        self.closeSide()

    def closeSide(self):
        self.page = 0
        self.stack.setCurrentIndex(0)
        self.c["chat"] = False
        self.side.hide()
        self.icons()

    def showSide(self, i):
        self.page = i
        self.stack.setCurrentIndex(i)
        if not i:
            self.c["chat"] = True
        self.side.show()
        self.icons()
        self.chatRev = None
        QTimer.singleShot(0, self.list.doItemsLayout)

    def toggleChat(self):
        if self.page == 0 and self.side.isVisible():
            self.closeSide()
        else:
            self.showSide(0)

    def toggleHistory(self):
        if self.page == 1 and self.side.isVisible():
            if self.c["chat"]:
                self.showSide(0)
            else:
                self.closeSide()
        else:
            self.showSide(1)

    def toggleDan(self):
        self.c["dan"] = not self.c["dan"]
        self.view.clearDan()
        self.view.update()
        self.icons()
        self.nextChat = 0

    def toggleSub(self):
        if self.c["lang"] != 3:
            self.lastLang = self.c["lang"]
            self.c["lang"] = 3
        else:
            self.c["lang"] = self.lastLang
        self.view.update()
        self.icons()

    def mini(self):
        if self.isFullScreen():
            self.full()
        if not self.pip:
            self.old = self.geometry()
        self.pip = not self.pip
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.pip)
        self.chrome()
        self.showNormal()
        if self.pip:
            self.resize(560, 315)
        else:
            self.setGeometry(self.old)

    def full(self):
        if self.pip:
            return self.mini()
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        self.chrome()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_F11 or (e.key() == Qt.Key_Escape and (self.isFullScreen() or self.pip)):
            self.full()
        else:
            super().keyPressEvent(e)

    def delay(self):
        self.settings(1)

    def settings(self, index=0):
        if self.settingsOpen:
            return
        self.settingsOpen = True
        try:
            dialog = Settings(self, index)
            if self.testAttribute(Qt.WA_DontShowOnScreen):
                dialog.setAttribute(Qt.WA_DontShowOnScreen)
            dialog.exec()
            dialog.deleteLater()
        finally:
            self.settingsOpen = False
            self.lastMouse = now()
            self.cursor = QCursor.pos()

    def apply(self, prev):
        c = self.c
        p = self.player
        if prev["theme"] != c["theme"]:
            self.setTheme(c["theme"], False)
        else:
            self.side.setVisible((c["chat"] or self.page == 1) and not self.pip and not self.isFullScreen())
            self.icons()
            if not c["hide"]:
                self.showBars()
        if prev["shortcuts"] != c["shortcuts"]:
            self.bind()
        self.list.itemDelegate().layoutcache.clear()
        self.chatRev = None
        if prev["dan"] != c["dan"]:
            self.view.clearDan()
        self.nextChat = 0
        self.view.nextAdmission = 0
        if p:
            changes = {
                k: c[k]
                for k in [
                    "mode",
                    "level",
                    "strict",
                    "context",
                    "look",
                    "delay",
                    "jump",
                    "style",
                    "terms",
                    "seven",
                ]
            }
            p.retarget(**changes)
            if prev["seven"] != c["seven"]:
                p.chat.refresh_parts()
            p.chat.revision += 1
        self.config()
        self.view.update()

    def contextChat(self, pos):
        it = self.list.itemAt(pos)
        if it:
            self.messageMenu(it.data(Qt.UserRole), self.list.viewport().mapToGlobal(pos))

    def messageMenu(self, row, pt):
        m = QMenu(self)
        m.addAction("复制原文", lambda: QApplication.clipboard().setText(row.raw))
        m.addAction("复制译文", lambda: QApplication.clipboard().setText(row.readable(True)))

        def redo():
            if self.player:
                self.player.chat.submit(row, True)

        def term():
            v, ok = QInputDialog.getText(
                self,
                "频道词库",
                "仅在当前频道优先使用这条译法，留空移除。\n" + row.plain[:100],
                text=row.zh,
            )
            if ok:
                k = row.plain.casefold()
                if v.strip():
                    self.c["terms"][k] = v.strip()
                else:
                    self.c["terms"].pop(k, None)
                if self.player:
                    self.player.cfg["terms"] = self.c["terms"]
                    self.player.chat.submit(row)
                self.config()

        if row.plain:
            m.addAction("重新翻译", redo)
            m.addAction("纠正译文并保存到频道词库", term)

        def detail():
            expl = {
                "cooked": "赛局中经常表示“完了”，食物语境则表示“熟了”。",
                "cinema": "对画面的赞美，也可能是 7TV 表情或字面意义上的电影院。",
                "absolute cinema": "常用于感叹名场面，也可能是反讽。",
                "let him cook": "给他机会发挥，做饭场景要按字面理解。",
                "no shot": "常用来表示难以置信。",
            }.get(row.raw.strip().casefold(), "")
            msg = QMessageBox(self)
            msg.setTextFormat(Qt.PlainText)
            msg.setWindowTitle("弹幕详情")
            msg.setText(
                row.name
                + "\n"
                + row.readable()
                + "\n"
                + row.readable(True)
                + "\n"
                + expl
                + "\n来源 · "
                + row.source
            )
            msg.exec()

        m.addAction("查看原文与释义", detail)
        m.exec(pt)
        m.deleteLater()

    def historyMenu(self, pos):
        it = self.history.itemAt(pos)
        if it:
            QApplication.clipboard().setText(it.text())

    def searchHistory(self, text):
        for i in range(self.history.count()):
            it = self.history.item(i)
            it.setHidden(text.casefold() not in it.text().casefold())

    def toggle(self):
        if self.player:
            self.end()
        else:
            self.begin(False)

    def share_visibility(self, text):
        try:
            self.share.setVisible(parse_source(text).kind in ("twitch", "youtube"))
        except ValueError:
            self.share.hide()

    def share_tab(self):
        if self.player:
            self.end()
        self.begin(False, browser=True)

    def begin(self, demo, browser=False):
        if self.player:
            return
        c = self.c
        try:
            source = parse_source("demo" if demo else self.src.text())
            if browser and source.kind not in ("youtube", "twitch"):
                raise ValueError("请先粘贴 YouTube 或 Twitch 直播链接")
        except ValueError as exc:
            self.view.msg = str(exc)
            self.info.setText(str(exc))
            self.view.update()
            return
        if not demo:
            new = source.key
            if new != self.channelName:
                self.config()
                self.channelName = new
                c["terms"] = {}
                c.update(copy.deepcopy(c["channels"].get(new, {})))
        self.config()
        cfg = copy.deepcopy(c)
        cfg["src"] = source.url
        cfg["browser"] = browser
        self.share.setVisible(not browser and source.kind in ("twitch", "youtube"))
        self.demoRun = demo
        self.danRows = []
        self.nextChat = 0
        self.chatRev = None
        self.list.clear()
        self.rows.clear()
        self.history.clear()
        self.pending.clear()
        self.nameTag.setText(source.name[:14])
        self.nameTag.setToolTip(source.label + " · " + source.name)
        self.go.setText("停止")
        self.demo.setEnabled(False)
        self.src.setEnabled(False)
        self.player = Player(cfg)
        self.view.clearDan()
        self.player.start()
        self.icons()
        self.showBars()

    def end(self):
        if self.player:
            self.player.stop.set()
        self.player = None
        self.go.setText("开始观看")
        self.demo.setEnabled(True)
        self.src.setEnabled(True)
        self.share_visibility(self.src.text())
        self.live.setText("Echo")
        self.view.img = None
        self.view.caption = ""
        self.view.msg = "已停止播放"
        self.view.clearDan()
        self.info.setText("已停止  ·  字幕记录仍可导出")
        self.view.update()
        self.showBars()
        self.icons()

    def populate(self, p):
        chat = p.chat
        self.danEpoch = p.epoch
        rows = list(chat.rows)
        t = now()
        c = self.c
        if c["sync"] == 1:
            rows = [r for r in rows if r.epoch == p.epoch and r.pts <= p.clock]
        elif c["sync"] == 2:
            rows = [r for r in rows if r.arrived + c["chatDelay"] <= t]
        self.visibleRows = rows[-160:]
        if c["dan"]:
            self.danRows = [
                r
                for r in self.visibleRows
                if (
                    p.clock - r.pts
                    if c["sync"] == 1
                    else t - r.arrived - (c["chatDelay"] if c["sync"] == 2 else 0)
                )
                < 2.8
            ][-45:]
        else:
            self.danRows = []
        if not self.side.isVisible() or self.page:
            return
        self.chatTitle.setText(
            f"{chat.status}  ·  " + ["实时", "跟随画面", str(c["chatDelay"]) + " s"][c["sync"]]
        )
        self.chatTitle.setToolTip(
            f"快速翻译 {chat.fast}　过载 {chat.drops}　合并 {chat.merged}　待译 {chat.jobs.qsize()}　轨道过期 {self.view.tracks.lost}"
        )
        key = (chat.revision, len(rows), rows[-1].uid if rows else "", self.list.width())
        if self.chatRev == key:
            return
        self.chatRev = key
        scroll = self.list.verticalScrollBar()
        follow = scroll.maximum() - scroll.value() < 35
        before = scroll.value()
        existing = {self.list.item(i).data(Qt.UserRole).uid for i in range(self.list.count())}
        needed = {r.uid for r in self.visibleRows}
        self.list.setUpdatesEnabled(False)
        for i in reversed(range(self.list.count())):
            if self.list.item(i).data(Qt.UserRole).uid not in needed:
                self.list.takeItem(i)
        for r in self.visibleRows:
            if r.uid in existing:
                continue
            it = QListWidgetItem()
            it.setData(Qt.UserRole, r)
            self.list.addItem(it)
        self.list.doItemsLayout()
        if follow:
            self.list.scrollToBottom()
        else:
            scroll.setValue(before)
        self.list.setUpdatesEnabled(True)

    def tick(self):
        t0 = now()
        p = self.player
        if self.overlay() and not self.pip and not self.settingsOpen:
            pos = QCursor.pos()
            if pos != self.cursor and self.rect().contains(self.mapFromGlobal(pos)):
                if self.hideBars:
                    self.reveal()
                self.lastMouse = t0
            self.cursor = pos
            if (
                p
                and p.frame is not None
                and self.c["hide"]
                and t0 - self.lastMouse > 3
                and not self.hideBars
                and not self.control.underMouse()
                and not self.top.underMouse()
            ):
                self.top.hide()
                self.control.hide()
                self.hideBars = True
        if not p:
            return
        self.images.poll()
        if t0 >= self.nextChat:
            self.populate(p)
            self.nextChat = t0 + 0.135
        if self.side.isVisible() and self.page == 0 and t0 - self.lastAnimated > 0.055:
            self.list.viewport().update()
            self.lastAnimated = t0
        if p.terminal:
            self.end()
            self.view.msg = p.status
            self.info.setText(p.status)
            self.view.update()
            return
        if p.status == "演示结束":
            self.end()
            self.view.msg = "演示结束 · 点击开始观看连接直播间"
            return
        t = p.base + p.clock - self.c["offset"] / 1000
        while not p.results.empty():
            self.pending.append(p.results.get())
        while p.clock >= 0 and self.pending and self.pending[0][0] <= t:
            r = self.pending.pop(0)
            self.rows.append(r)
            it = QListWidgetItem(stamp(r[0])[:8] + "   " + r[3] + "\n" + r[2])
            it.setHidden(False)
            self.history.addItem(it)
            it.setHidden(self.find.text().casefold() not in it.text().casefold())
            if self.history.count() > 1800:
                self.history.takeItem(0)
            self.history.scrollToBottom()
        cap = ""
        if self.rows and self.rows[-1][0] <= t < self.rows[-1][1]:
            cap = lines(self.rows[-1], self.c["lang"])
        self.view.syncDan(now())
        if self.view.img is not p.frame or cap != self.view.caption or self.view.msg != p.status:
            self.view.img = p.frame
            self.view.caption = cap
            self.view.msg = p.status
            self.view.update()
        if t0 > self.nextStatus:
            self.nextStatus = t0 + 0.4
            self.share.setVisible(
                p.source.kind in ("twitch", "youtube") and not p.cfg.get("browser") and p.frame is None
            )
            buffered = max(0, p.edge - max(0, p.clock))
            self.live.setText(
                "暂停"
                if p.paused
                else "DEMO"
                if self.demoRun
                else "● " + p.source.label
                if p.clock >= 0
                else p.source.label
            )
            self.delayBtn.setText(f"{p.target:.1f} s")
            desc = f"{p.status}    ·    {p.ai}    ·    缓冲 {buffered:.1f} s    目标 {p.target:.1f} s    下限 {p.minimum:.1f} s    ·    识别 {p.asr_ms} ms    翻译 {p.mt_ms} ms"
            if p.minimum > 30:
                desc += "    · 超过 30 秒，字幕可能迟到"
            self.info.setText(desc)
            self.delayBtn.setToolTip(desc + "\n点击调整延迟和翻译质量")

    def closeEvent(self, e):
        self.config()
        self.end()
        self.images.closed.set()
        e.accept()

    def save(self):
        if not self.rows:
            return QMessageBox.information(self, "字幕", "还没有已播放的字幕。")
        path, kind = QFileDialog.getSaveFileName(
            self, "导出本次字幕", "Echo", "SRT (*.srt);;ASS (*.ass);;TXT (*.txt)"
        )
        if path:
            try:
                Path(path).write_text(export(self.rows, self.c["lang"], kind[:3].lower()), "utf-8-sig")
            except OSError as e:
                QMessageBox.warning(self, "保存失败", str(e))


def app():
    a = QApplication(sys.argv)
    a.setStyle("Fusion")
    a.filter = WheelBlock(a)
    a.installEventFilter(a.filter)
    a.setStyleSheet(style("D"))

    def focus(old, new):
        for window in a.topLevelWidgets():
            if isinstance(window, Window):
                for sc in getattr(window, "shortcuts", []):
                    sc.setEnabled(not isinstance(new, (QLineEdit, QPlainTextEdit, QAbstractSpinBox)))

    a.focusChanged.connect(focus)
    return a


if __name__ == "__main__":
    logging.basicConfig(filename=ROOT / "player.log", encoding="utf8", level=logging.WARNING)
    sys.excepthook = lambda typ, val, tb: logging.error("GUI error", exc_info=(typ, val, tb))
    a = app()
    w = Window()
    w.show()
    sys.exit(a.exec())
