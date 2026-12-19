"""Local, offline image and Chinese text search for the patrol workbench."""
import re
import threading
import unicodedata
from .models import weights

import numpy as np
import onnxruntime as ort
from PIL import Image

MEAN = np.array([.48145466, .4578275, .40821073], np.float32)
STD = np.array([.26862954, .26130258, .27577711], np.float32)


class Semantic:
    def __init__(self):
        # U+2028 is itself a vocabulary token. Only LF separates entries.
        tokens = weights("clip-vocab.txt").read_text(encoding="utf-8").split("\n")[:-1]
        self.vocab = {t: i for i, t in enumerate(tokens)}
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.model = ort.InferenceSession(str(weights("clip-fp16.onnx")), opts,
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
