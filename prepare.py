"""Download a verified runtime. Default profile uses Whisper small.en + CPU Argos."""

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent
CACHE = BASE / ".downloads"
MODELS = BASE / "models"
GH = "https://github.com/ggml-org/llama.cpp/releases/download/b13345/"
HF = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")


def check(path, sha):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == sha


def download(url, target, sha):
    if check(target, sha):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    print("Downloading", target.name, flush=True)
    for attempt in range(4):
        try:
            offset = tmp.stat().st_size if tmp.exists() else 0
            with requests.get(
                url, headers={"Range": f"bytes={offset}-"} if offset else {}, stream=True, timeout=(12, 80)
            ) as r:
                if r.status_code == 416:
                    tmp.unlink(missing_ok=True)
                r.raise_for_status()
                with tmp.open("ab" if r.status_code == 206 and offset else "wb") as f:
                    for block in r.iter_content(1024 * 1024):
                        f.write(block)
            if not check(tmp, sha):
                tmp.unlink(missing_ok=True)
                raise ValueError("Checksum mismatch: " + target.name)
            tmp.replace(target)
            return target
        except (ValueError, OSError, requests.RequestException):
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def install_zip(archive, dest, strip=False):
    with zipfile.ZipFile(archive) as z:
        for src in z.infolist():
            if src.is_dir():
                continue
            path = Path(src.filename)
            if strip:
                path = Path(path.name)
            p = (dest / path).resolve()
            if not p.is_relative_to(dest.resolve()):
                raise ValueError("Invalid archive path")
            p.parent.mkdir(exist_ok=True, parents=True)
            with z.open(src) as rf, p.open("wb") as wf:
                shutil.copyfileobj(rf, wf)


def prepare(full=False):
    hf = {
        "small.en": "Systran/faster-whisper-small.en",
        "large-v3-turbo": "dropbox-dash/faster-whisper-large-v3-turbo",
    }
    jobs = []
    for rel, digest in json.loads((BASE / "whisper-hashes.json").read_text("utf-8-sig")).items():
        model, f = rel.split("/")
        if model == "small.en" or full:
            jobs.append((HF + "/" + hf[model] + "/resolve/main/" + f, MODELS / rel, digest))
    argos = CACHE / "en-zh.zip"
    jobs.append(
        (
            "https://argos-net.com/v1/translate-en_zh-1_9.argosmodel",
            argos,
            "433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab",
        )
    )
    if full:
        for size, name, digest in [
            ("1.8B", "HY", "4383ac0c3c8e476de98ff979c2a3f069f8c4fb385e7860cf2d28da896cc477c7"),
            ("7B", "HY7", "fc87637e4dd29547811a28170770c2ac17725fb7690b7c4aafa4f463c3e77568"),
        ]:
            repo = "HY-MT1.5-" + size
            jobs.append(
                (
                    HF + "/tencent/" + repo + "-GGUF/resolve/main/" + repo + "-Q4_K_M.gguf",
                    MODELS / (name + ".gguf"),
                    digest,
                )
            )
        for name, digest in [
            (
                "llama-b13345-bin-win-cuda-12.4-x64.zip",
                "3fdb7bd8187af8dd7982c9f932ab4436cfa84ef8572f1cd0adbde22d44226912",
            ),
            (
                "cudart-llama-bin-win-cuda-12.4-x64.zip",
                "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
            ),
        ]:
            jobs.append((GH + name, CACHE / name, digest))
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda x: download(*x), jobs))
    install_zip(argos, MODELS)
    if full:
        for url, f, _ in jobs[-2:]:
            install_zip(f, BASE / "runtime", True)
    print("Verified. Run Echo.cmd")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--full",
        action="store_true",
        help="Optional HY-MT models, CUDA runtime and Whisper large-v3-turbo. Review HY-License.txt first.",
    )
    prepare(parser.parse_args().full)
