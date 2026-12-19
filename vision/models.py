"""Fetch on explicit request. Inference only opens verified local files."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess

ROOT = Path(os.environ.get("C30D_MODELS", Path(__file__).parent / "models"))
CAT = "https://huggingface.co/RicePasteM/MeowID-Base/resolve/main/artifacts/MeowID-Base/"
CLIP = "https://huggingface.co/Xenova/chinese-clip-vit-base-patch16/resolve/f26904860903e70e050b8f48255e5f48401816e9/"
FILES = {
    "ecpose.onnx": ("cat", CAT + "ecpose.onnx", "aed358530fd8d0769c1dad678272c169dc3ba12c3c54b2979ead24eefd758d67"),
    "meowid_base.onnx": ("cat", CAT + "meowid_base.onnx", "16bc4ab78aba82b531326ca7be5623d0fcbbabccd4fc89afd32adaaf2b316edd"),
    "clip-vocab.txt": ("clip", CLIP + "vocab.txt", "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c"),
    "clip-fp16.onnx": ("clip", CLIP + "onnx/model_fp16.onnx", "0fad978faa89b85fda53a83a4c202116a9eb87c8f9723fb4d85e4483efbce4b2"),
}

def valid(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest

def weights(name, download=False):
    group, url, digest = FILES[name]
    path = ROOT / name
    if valid(path, digest):
        return path
    if not download:
        raise RuntimeError(f"{name} 缺失或校验失败，请执行 python -m vision.models {group}")
    ROOT.mkdir(exist_ok=True, parents=True)
    part = ROOT / (name + ".part")
    subprocess.run(["curl", "-fL", "--retry", "3", "-o", str(part), url], check=True)
    if not valid(part, digest):
        raise RuntimeError(f"{name} SHA-256 不匹配")
    part.replace(path)
    return path

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=["cat", "clip", "all"])
    group = parser.parse_args().group
    for name, (kind, _, _) in FILES.items():
        if group in (kind, "all"):
            print(weights(name, download=True))
