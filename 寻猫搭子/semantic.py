"""Local, offline image and Chinese text search for the patrol workbench."""
import hashlib
import re
import threading
import unicodedata
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image

ROOT = Path(__file__).resolve().parent / "models"
VERSION = "f26904860903e70e050b8f48255e5f48401816e9"
BASE = f"https://huggingface.co/Xenova/chinese-clip-vit-base-patch16/resolve/{VERSION}/"
FILES = {
    "clip-vocab.txt": ("vocab.txt", "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c"),
    "clip-fp16.onnx": ("onnx/model_fp16.onnx", "0fad978faa89b85fda53a83a4c202116a9eb87c8f9723fb4d85e4483efbce4b2"),
}
MEAN = np.array([.48145466, .4578275, .40821073], np.float32)
STD = np.array([.26862954, .26130258, .27577711], np.float32)


def valid(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def install():
    import subprocess
    ROOT.mkdir(exist_ok=True)
    for name, (suffix, digest) in FILES.items():
        dst = ROOT / name
        if not valid(dst, digest):
            part = ROOT / (name + ".part")
            subprocess.run(["curl", "-fL", "--retry", "2", "--max-time", "420",
                            "-o", str(part), BASE + suffix], check=True)
            if not valid(part, digest):
                raise RuntimeError(f"文件校验失败 {name}")
            part.replace(dst)
        print(name, "OK")


class Semantic:
    def __init__(self):
        if not all(valid(ROOT / k, v[1]) for k, v in FILES.items()):
            raise RuntimeError("请运行 semantic.py 安装中文检索模型")
        self.vocab = {t: i for i, t in enumerate((ROOT / "clip-vocab.txt").read_text().split("\n")[:-1])}
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.model = ort.InferenceSession(str(ROOT / "clip-fp16.onnx"), opts,
                                          providers=["CPUExecutionProvider"])
        self.lock = threading.Lock()

    def tokens(self, text):
        # BERT WordPiece, splitting Han characters and punctuation before subwords.
        result = []
        for word in re.findall(r"[a-z0-9]+|[^\s]", unicodedata.normalize("NFKC", text).lower()):
            pieces, start = [], 0
            while start < len(word):
                for end in range(len(word), start, -1):
                    part = ("" if not start else "##") + word[start:end]
                    if part in self.vocab:
                        pieces.append(self.vocab[part])
                        start = end
                        break
                else:
                    pieces = [self.vocab["[UNK]"]]
                    break
            result.extend(pieces)
        return [self.vocab["[CLS]"], *result[:50], self.vocab["[SEP]"]]

    def run(self, images, prompts):
        tokens = [self.tokens(t) for t in prompts]
        ids = np.zeros((len(tokens), max(map(len, tokens))), dtype=np.int64)
        for row, values in zip(ids, tokens):
            row[:len(values)] = values
        pixels = np.stack([np.asarray(im.resize((224, 224), Image.Resampling.BICUBIC),
                                      dtype=np.float32) for im in images])
        with self.lock:
            out = self.model.run(["image_embeds", "text_embeds"], {
                "input_ids": ids, "attention_mask": (ids != 0).astype(np.int64),
                "pixel_values": np.ascontiguousarray(((pixels / 255 - MEAN) / STD).transpose(0, 3, 1, 2)),
            })
        return tuple(x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8) for x in out)


if __name__ == "__main__":
    install()
