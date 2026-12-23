import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BIN = Path(sys.prefix) / "Lib/site-packages/nvidia/cublas/bin"
if BIN.exists():
    _dll = os.add_dll_directory(str(BIN))
    os.environ["PATH"] = str(BIN) + os.pathsep + os.environ["PATH"]
import ctranslate2 as ct
import sentencepiece as sp
from faster_whisper import WhisperModel


class Engine:
    def __init__(self, model="small.en", device="auto"):
        # Native Windows model loaders can misread non-ASCII absolute paths.
        # The launchers set the working directory to the application directory.
        models = Path("models") if Path.cwd() == ROOT else ROOT / "models"
        base = models / "translate-en_zh-1_9"
        self.tok = sp.SentencePieceProcessor(model_proto=(base / "sentencepiece.model").read_bytes())
        self.mt = ct.Translator(str(base / "model"), device="cpu", compute_type="int8", intra_threads=4)
        self.device = "cuda" if device != "cpu" and ct.get_cuda_device_count() else "cpu"
        self.asr = WhisperModel(
            str(models / model),
            device=self.device,
            compute_type="int8_float16" if self.device == "cuda" else "int8",
            cpu_threads=5,
        )

    def translate(self, text):
        text = re.sub(r"(?i)\b(?:live[ -]?)?stream\b", "live broadcast", text)
        text = re.sub(r"(?i)^((?:hey|hello|yo|okay|hi)[, ]+)chat\b", r"\1everyone", text)
        out = self.mt.translate_batch(
            [self.tok.encode(text, out_type=str)], beam_size=3, max_decoding_length=120
        )[0]
        return "".join(out.hypotheses[0]).replace("▁", " ").strip().replace("现场直播", "直播")

    def recognize(self, x):
        seg, _ = self.asr.transcribe(
            x, language="en", beam_size=2, condition_on_previous_text=False, word_timestamps=True
        )
        return [(s.start, s.end, s.text.strip()) for s in seg if s.text.strip()]
