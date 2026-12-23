"""One-shot, in-memory media stream from a tab chosen by the viewer."""

import queue
import secrets
import threading
import time
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import av


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        s = self.server.tab
        if self.path != "/" or self.headers.get("Host") != s.host or s.closed():
            return self.reply(404)
        self.reply(200, s.page)

    def do_POST(self):
        s = self.server.tab
        if (
            self.headers.get("Host") != s.host
            or self.headers.get("Origin") != s.origin
            or self.headers.get("X-Echo") != s.key
            or s.closed()
        ):
            return self.reply(403)
        if self.path == "/active":
            return self.reply(204)
        if self.path == "/stop":
            s.done.set()
            return self.reply(204)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.reply(400)
        if self.path != "/media" or not 0 < size <= 4 * 1024 * 1024:
            return self.reply(400)
        self.connection.settimeout(5)
        block = self.rfile.read(size)
        if len(block) != size:
            return self.reply(400)
        try:
            s.blocks.put(block, timeout=1)
        except queue.Full:
            s.done.set()
            return self.reply(429)
        s.started.set()
        self.reply(204)


class Tab:
    def __init__(self, stop, quality):
        self.stop = stop
        self.started = threading.Event()
        self.done = threading.Event()
        self.blocks = queue.Queue(16)
        self.pending = b""
        self.key = secrets.token_urlsafe(32)
        self.page = (
            Path(__file__)
            .with_name("share.html")
            .read_bytes()
            .replace(b"__HEIGHT__", str(int(quality)).encode())
        )
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.tab = self
        self.host = "127.0.0.1:" + str(self.http.server_port)
        self.origin = "http://" + self.host
        self.url = self.origin + "/#" + self.key

    def __enter__(self):
        self.thread = threading.Thread(target=self.http.serve_forever, args=(0.1,), daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(1)

    def closed(self):
        return self.stop.is_set() or self.done.is_set()

    def read(self, n):
        until = time.monotonic() + 12
        while not self.pending and not self.stop.is_set():
            try:
                self.pending = self.blocks.get(timeout=0.15)
            except queue.Empty:
                if self.done.is_set() or time.monotonic() > until:
                    return b""
        if self.stop.is_set():
            return b""
        data, self.pending = self.pending[:n], self.pending[n:]
        return data


@contextmanager
def open_tab(player):
    with Tab(player.stop, player.cfg["quality"]) as tab:
        if player.stop.is_set():
            raise InterruptedError()
        if not webbrowser.open(tab.url, new=2):
            raise OSError("browser")
        player.status = "请在浏览器选择直播标签页，并共享标签页音频"
        deadline = time.monotonic() + 240
        while not tab.started.wait(0.15):
            if tab.closed() or time.monotonic() > deadline:
                raise TimeoutError()
        player.status = "正在接收网页画面和声音"
        with av.open(
            tab, format="webm", options={"analyzeduration": "1000000", "probesize": "1048576"}
        ) as stream:
            if not stream.streams.video or not stream.streams.audio:
                raise ValueError("missing track")
            yield stream
