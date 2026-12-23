import collections
import dataclasses
import json
import queue
import re
import threading
import time
import uuid
from datetime import datetime

import requests
import websocket

import emotes
import hy
import livechat


def connect():
    r = requests.post(
        "https://web.kick.com/api/v1/realtime/connection",
        json=dict(
            client=dict(id=str(uuid.uuid4()), type="web"),
            capabilities=dict(accepted_providers=[dict(provider="pusher")]),
        ),
        timeout=6,
    )
    r.raise_for_status()
    cfg = r.json()["data"]["connections"][0]["credentials"]
    url = "wss://ws-{}.pusher.com/app/{}?protocol=7&client=js&version=8.4.0&flash=false".format(
        cfg["cluster"], cfg["app_key"]
    )
    return websocket.create_connection(url, timeout=6, origin="https://kick.com")


def simple(s):
    key = s.strip(" !?.").casefold()
    words = {
        "w": "赢麻了",
        "l": "拉了",
        "lol": "哈哈",
        "lmao": "笑死我了",
        "lmfao": "笑死了",
        "gg": "打得好",
        "wtf": "什么鬼",
        "bruh": "不是吧兄弟",
        "fr": "确实",
        "cap": "瞎说",
        "no cap": "真没骗你",
        "based": "说得好",
        "copium": "自我安慰",
        "goat": "史上最佳",
        "mid": "一般般",
        "ez": "太轻松了",
        "f": "致敬",
        "kekw": "笑死",
        "omegalul": "笑死",
        "pog": "太强了",
        "xdd": "笑死",
        "classic": "经典",
    }
    if key in words:
        return words[key]
    if not re.search("[A-Za-z]{2}", re.sub(r"https?://\S+|@\S+", "", s)):
        return s
    return None


@dataclasses.dataclass
class Message:
    uid: str
    name: str
    raw: str
    parts: list
    epoch: int
    pts: float
    arrived: float
    zh: str = ""
    source: str = "排队"
    plain: str = ""
    native: list | None = None

    def translated(self):
        pictures = [pair for pair in self.parts if pair[0]]
        if not self.zh or self.zh == self.plain:
            return self.parts
        # Preserve leading and trailing emote runs. Embedded reactions follow the translated clause.
        first = next(
            (i for i, item in enumerate(self.parts) if not item[0] and item[1].strip()), len(self.parts)
        )
        prefix = [pair for pair in self.parts[:first] if pair[0]]
        return prefix + [("", self.zh)] + pictures[len(prefix) :]

    def readable(self, zh=False):
        return "".join(
            (" [" + s + "] " if k else s) for k, s in (self.translated() if zh else self.parts)
        ).strip()


def slang(text, ctx, style=1):
    key = text.lower().strip(" !?.,")

    def has(expr):
        return re.search(r"\b(?:" + expr + r")\b", ctx, re.I)

    if key in ("cooked", "we are cooked", "we're cooked", "he's cooked", "bro is cooked"):
        food = has("kitchen|dinner|steak|raw|meat|food|oven|chicken|pasta")
        lost = has("lost|dead|crash\\w*|eliminated|no time|over|ruined|doomed|lose|failed|dying")
        if food and not lost:
            return "熟了"
        if lost and not food:
            return ["完了", "这下完了", "寄了"][style]
        if not food and not has("lap|dinner"):
            return "完了"
        if not food or lost:
            return text + "（可能是“完了”）"
    if key in ("cinema", "absolute cinema", "pure cinema"):
        if has("theater|tickets?|showtime|popcorn|venue|going to the movies"):
            return "电影院"
        if has("graphics|lighting|reflections|scenery|visuals|texture\\w*|shot|looks|quality|resolution"):
            return "这画面简直电影级"
        return "这画面太有电影感了" if key == "cinema" else "妥妥的电影名场面"
    if key == "let him cook":
        return "让他下厨吧" if has("kitchen|dinner|food|chef|meal|pasta") else "先让他发挥"
    if key in ("i'm dead", "im dead") and not has("respawn|hp|health|revive|killed|died"):
        return "笑死我了"
    if key == "no shot" and not has("gun|shooting|weapon"):
        return "不可能吧"
    if key in ("bro is washed", "he's washed", "he is washed"):
        return "他已经不行了"
    if key == "coin pusher game":
        return "推币机游戏"
    if key == "we are so back":
        return "又行了兄弟们"
    return simple(text)


class Chat:
    def __init__(self, p):
        self.p = p
        self.status = "等待聊天"
        self.rows = collections.deque(maxlen=2500)
        self.jobs = queue.Queue(80)
        self.cache = collections.OrderedDict()
        self.waiters = {}
        self.lock = threading.Lock()
        self.revision = self.count = self.fast = self.drops = self.merged = 0
        self.enabled = True
        self.sevens = {}
        self.seen = collections.deque(maxlen=3000)
        self.latencies = collections.deque(maxlen=250)

    def lookup(self, uid):
        if not uid:
            return
        self.sevens = emotes.catalogue(uid, self.p.source.kind)
        self.refresh_parts()

    def refresh_parts(self):
        for row in list(self.rows):
            parts = emotes.tokenize(row.raw, self.sevens if self.p.cfg.get("seven", True) else {}, row.native)
            if row.parts != parts:
                row.parts = parts
                row.plain = self.text(parts)
                row.zh = ""
                row.source = "排队"
                if not row.plain:
                    row.source = "表情"
                else:
                    self.submit(row)
        self.revision += 1

    def active(self, channel):
        return self.enabled and not self.p.stop.is_set() and self.p.channel == channel

    def run(self, channel):
        for _ in range(2):
            self.p.spawn(self.worker)
        if self.p.source.kind in ("twitch", "youtube"):
            return livechat.serve(self, self.p.source.kind)
        if getattr(self.p, "uid", None):
            self.p.spawn(self.lookup, self.p.uid)
        while not self.p.stop.is_set():
            if not self.enabled:
                self.p.stop.wait(0.5)
                continue
            sock = None
            try:
                self.status = "连接聊天室"
                sock = connect()
                sock.settimeout(1)
                sock.send(
                    json.dumps(dict(event="pusher:subscribe", data=dict(channel=f"chatrooms.{channel}.v2")))
                )
                last = ping = time.monotonic()
                while self.enabled and not self.p.stop.is_set():
                    try:
                        msg = json.loads(sock.recv())
                    except websocket.WebSocketTimeoutException:
                        if time.monotonic() - last > 65:
                            raise TimeoutError()
                        if time.monotonic() - ping > 25:
                            sock.send(json.dumps(dict(event="pusher:ping", data={})))
                            ping = time.monotonic()
                        continue
                    last = time.monotonic()
                    ev = msg["event"]
                    if ev == "pusher:error":
                        raise RuntimeError()
                    if ev == "pusher:ping":
                        sock.send(json.dumps(dict(event="pusher:pong", data={})))
                    if ev == "pusher_internal:subscription_succeeded":
                        self.status = "实时聊天"
                    if ev.endswith("ChatMessageEvent"):
                        self.add(json.loads(msg["data"]))
            except Exception:
                self.status = "聊天重连 · 暂用快照"
                try:
                    r = requests.get(f"https://kick.com/api/v2/channels/{channel}/messages", timeout=4)
                    r.raise_for_status()
                    for m in reversed(r.json()["data"]["messages"][:8]):
                        self.add(m)
                except Exception:
                    pass
                self.p.stop.wait(12)
            finally:
                if sock:
                    sock.close(timeout=0.3)

    @staticmethod
    def text(parts):
        return " ".join(s.strip() for k, s in parts if not k and s.strip())

    def add(self, m):
        uid = str(m["id"])
        if uid in self.seen or m.get("type") != "message":
            return
        self.seen.append(uid)
        raw = (m.get("content") or "")[:800]
        if not raw.strip():
            return
        p = self.p
        parts = emotes.tokenize(raw, self.sevens if p.cfg.get("seven", True) else {}, m.get("native"))
        plain = self.text(parts)
        ts = time.monotonic()
        age = 0
        try:
            age = max(
                0,
                min(
                    60,
                    time.time()
                    - (
                        m.get("timestamp")
                        or datetime.fromisoformat(m["created_at"].replace("Z", "+00:00")).timestamp()
                    ),
                ),
            )
        except (KeyError, ValueError, AttributeError):
            pass
        row = Message(
            uid,
            m["sender"]["username"],
            raw,
            parts,
            max(1, p.epoch),
            max(0, p.edge - age),
            ts - age,
            plain=plain,
            native=m.get("native"),
        )
        self.rows.append(row)
        self.revision += 1
        if not plain:
            row.source = "表情"
            return
        self.submit(row)

    def submit(self, row, redo=False):
        p = self.p
        plain = row.plain
        if not plain:
            return
        ctx = [en for ep, t, en in list(p.speech) if ep == row.epoch and row.pts - 22 <= t <= row.pts][-4:]
        style = p.cfg.get("style", 1)
        manual = p.cfg.get("terms", {}).get(plain.casefold())
        direct = manual or slang(plain, " ".join(ctx), style)
        if direct and not redo:
            row.zh = direct
            row.source = "频道词库" if manual else "短语"
            self.revision += 1
            return
        key = (plain, tuple(ctx), style)
        with self.lock:
            if not redo and key in self.cache:
                row.zh = self.cache[key]
                row.source = "缓存"
                self.revision += 1
                return
            if key in self.waiters:
                if len(self.waiters[key]) < 240:
                    self.waiters[key].append(row)
                else:
                    row.source = "聚合 · 原文"
                self.merged += 1
                return
            if self.jobs.full():
                try:
                    old, _, _ = self.jobs.get_nowait()
                    for r in self.waiters.pop(old, []):
                        r.source = "过载 · 原文"
                        self.drops += 1
                except queue.Empty:
                    pass
            self.waiters[key] = [row]
            self.jobs.put_nowait((key, row, redo))

    def worker(self):
        while not self.p.stop.is_set():
            try:
                key, r, redo = self.jobs.get(timeout=0.3)
            except queue.Empty:
                continue
            s, context, style = key
            zh = ""
            kind = "HY " + hy.active
            p = self.p
            wait = time.monotonic() - r.arrived
            try:
                if p.hy and (redo or wait < max(2, p.target - 0.45)) and len(s) < 320:
                    try:
                        zh = hy.translate(s, context, chat=True, style=style)
                    except Exception:
                        pass
                if not zh:
                    self.fast += 1
                    kind = "快速翻译"
                    zh = p.engine.translate(s)
            except Exception:
                pass
            with self.lock:
                for row in self.waiters.pop(key, []):
                    if row.plain != s:
                        continue
                    row.zh = zh or s
                    row.source = kind if zh else "原文"
                if zh and kind.startswith("HY"):
                    self.cache[key] = zh
                    if len(self.cache) > 1500:
                        self.cache.popitem(last=False)
            self.latencies.append(time.monotonic() - r.arrived)
            self.count += 1
            self.revision += 1
