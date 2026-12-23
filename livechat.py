"""Read-only Twitch IRC and public YouTube live chat."""

import random
import re
import time
import uuid

import websocket


def twitch_message(line, channel):
    tags, _, rest = line.partition(" ")
    if not tags.startswith("@"):
        return
    match = re.fullmatch(r":([^! ]+)!\S+ PRIVMSG #(\w+) :(.*)", rest)
    if not match or match[2].lower() != channel:
        return
    fields = dict(t.split("=", 1) for t in tags[1:].split(";") if "=" in t)
    text = match[3][:800]
    native = []
    for group in fields.get("emotes", "").split("/"):
        code, _, positions = group.partition(":")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", code):
            continue
        for pos in positions.split(","):
            if not re.fullmatch(r"\d{1,4}-\d{1,4}", pos):
                continue
            a, b = map(int, pos.split("-"))
            if 0 <= a <= b < len(text):
                native.append((a, b + 1, "t" + code, text[a : b + 1]))
    sent = fields.get("tmi-sent-ts", "")
    return dict(
        id=fields.get("id") or uuid.uuid4().hex,
        type="message",
        content=text,
        sender={"username": (fields.get("display-name") or match[1]).replace(r"\s", " ")},
        timestamp=int(sent) / 1000 if re.fullmatch(r"\d{13}", sent) else None,
        native=sorted(native),
        room=fields.get("room-id", ""),
    )


def youtube_message(item, now):
    sent = item.get("ts") or now
    if not now - 15 <= sent <= now + 10:
        return
    text = item.get("text") or ""
    codes = dict.fromkeys(item.get("emotes") or ())
    for code in codes:
        if code and code not in text:
            text += " " + code
    native = []
    if codes:
        names = "|".join(re.escape(name) for name in sorted(filter(None, codes), key=len, reverse=True))
        if names:
            native = [(m.start(), m.end(), "name", m[0]) for m in re.finditer(names, text)]
    return dict(
        id=item.get("id") or f"{sent}-{item.get('author')}-{text}",
        type="message",
        sender={"username": item.get("author") or "观众"},
        content=text,
        timestamp=sent,
        native=native,
    )


def twitch(chat, channel):
    sock = websocket.create_connection("wss://irc-ws.chat.twitch.tv:443", timeout=8)
    try:
        sock.settimeout(1)
        for command in (
            "CAP REQ :twitch.tv/tags twitch.tv/commands",
            "NICK justinfan" + str(random.randrange(10000, 99999)),
            "JOIN #" + channel,
        ):
            sock.send(command + "\r\n")
        last = time.monotonic()
        while chat.active(channel):
            try:
                packet = sock.recv()
            except websocket.WebSocketTimeoutException:
                if time.monotonic() - last > 360:
                    raise TimeoutError()
                continue
            if not packet:
                raise ConnectionError()
            last = time.monotonic()
            for line in packet.split("\r\n"):
                if line.startswith("PING "):
                    sock.send("PONG " + line[5:] + "\r\n")
                elif line.startswith((":tmi.twitch.tv RECONNECT", ":tmi.twitch.tv NOTICE * ")):
                    raise ConnectionError()
                elif " PRIVMSG " not in line and (" ROOMSTATE " in line or " 366 " in line):
                    chat.status = "实时聊天"
                elif " PRIVMSG " in line:
                    m = twitch_message(line, channel)
                    if not m:
                        continue
                    chat.status = "实时聊天"
                    if not chat.p.uid and re.fullmatch(r"\d{1,20}", m["room"]):
                        chat.p.uid = m["room"]
                        chat.p.spawn(chat.lookup, chat.p.uid)
                    chat.add(m)
    finally:
        sock.close(timeout=0.3)


def youtube(chat, channel):
    from clypso_chat import Hub

    with Hub(details=True) as hub:
        name = hub.join("youtube:" + channel)
        while chat.active(channel):
            status = hub.status(name)
            if status["connected"]:
                chat.status = "实时聊天"
            elif status.get("last_error"):
                chat.status = "暂无公开聊天 · 自动重试"
            for item in hub.messages(name):
                m = youtube_message(item, time.time())
                if m and chat.active(channel):
                    chat.add(m)
            if not status["running"]:
                raise ConnectionError()
            chat.p.stop.wait(0.25)


def serve(chat, platform):
    reader = twitch if platform == "twitch" else youtube
    backoff = 1
    while not chat.p.stop.is_set():
        if not chat.enabled:
            chat.p.stop.wait(0.5)
            continue
        channel = chat.p.channel
        chat.status = "连接聊天室"
        start = time.monotonic()
        try:
            reader(chat, channel)
        except Exception:
            if time.monotonic() - start > 30:
                backoff = 1
            chat.status = "聊天重连中"
            chat.p.stop.wait(backoff)
            backoff = min(30, backoff * 2)
