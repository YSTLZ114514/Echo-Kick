import atexit
import re
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
lock = threading.Lock()
proc = None
active = ""
endpoint = ""
key = ""


def close():
    global proc
    if proc and proc.poll() is None:
        proc.terminate()
        proc.wait(4)
    proc = None


atexit.register(close)


def start(model="7B"):
    global proc, endpoint, key, active
    with lock:
        if proc and proc.poll() is None:
            if active == model:
                return
            close()
        path = ROOT / "models" / ("HY7.gguf" if model == "7B" else "HY.gguf")
        if not path.exists():
            raise FileNotFoundError()
        active = model
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        key = secrets.token_hex(24)
        endpoint = f"http://127.0.0.1:{port}"
        cmd = [
            str(ROOT / "runtime/llama-server.exe"),
            "-m",
            str(path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--api-key",
            key,
            "-ngl",
            "99",
            "-np",
            "3",
            "-c",
            "4608",
            "-b",
            "512",
            "-ub",
            "256",
            "--no-webui",
        ]
        proc = subprocess.Popen(
            cmd,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with requests.Session() as client:
            client.trust_env = False
            for _ in range(280):
                if proc.poll() is not None:
                    raise RuntimeError("HY startup")
                try:
                    if client.get(endpoint + "/health", timeout=0.35).ok:
                        return
                except requests.RequestException:
                    pass
                time.sleep(0.1)
        close()
        raise TimeoutError()


def translate(text, ctx=(), chat=False, following="", style=1):
    hint = "游戏直播观众发言。" if chat else "游戏直播，主播对观众说话。"
    if ctx:
        hint += "前文：" + " ".join(list(ctx)[-4:])[-450:]
    if chat:
        hint += (
            " 仅翻译当前观众的短评，理解反讽与网络俚语，保留专有名词。"
            + ["忠实简洁。", "用自然中文口语。", "使用简短的中文弹幕风格。"][style]
        )
    if following:
        hint += " 后一句：" + following[:160]
    text = re.sub(r"(?i)^chat([,!?. ]|$)", r"Everyone\1", text)
    text = re.sub(r"(?i)\bthrowing (the|this) game\b", "deliberately losing the game", text)
    text = re.sub(r"(?i)\b(is|was) cracked (at|on)\b", r"\1 extremely skilled at", text)
    text = re.sub(
        r"(?i)\b(he|she|this guy|that guy|bro)(?: is|'s) cracked([.!?, ]*$)",
        r"\1 is an incredibly skilled player\2",
        text,
    )
    prompt = (
        hint + "\n参考上面的信息，把下面的文本翻译成简体中文，注意不需要翻译上文，也不要额外解释：\n" + text
    )
    with requests.Session() as client:
        client.trust_env = False
        r = client.post(
            endpoint + "/v1/chat/completions",
            headers={"Authorization": "Bearer " + key},
            json=dict(
                model="local",
                messages=[dict(role="user", content=prompt)],
                max_tokens=min(150, len(text) * 2 + 12),
                temperature=0.15,
                repeat_penalty=1.08,
            ),
            timeout=(0.4, 2.5),
        )
        r.raise_for_status()
        item = r.json()["choices"][0]
        zh = item["message"]["content"].strip()
        if not zh or item["finish_reason"] == "length":
            raise ValueError()
        return zh
