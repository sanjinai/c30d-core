"""YOLO label filtering, MeowID cat retrieval and Chinese CLIP search."""
import argparse
from collections import deque
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

from .cats import Matcher, decode
from .semantic import Semantic


def snapshot(url):
    # The original 18765 /frame and MaixCAM2 /snap use the same metadata.
    req = Request(url, headers={"X-Preview": "1", "X-After": "-1"})
    with urlopen(req, timeout=6) as res:
        if res.headers.get_content_type() != "image/jpeg" or not res.headers.get("X-Result"):
            raise ValueError("需要包含 X-Result 检测框的相机 JPEG")
        w, h, _, boxes = json.loads(res.headers["X-Result"])[:4]
        frame = int(res.headers["X-Frame"])
        raw = res.read(6_000_001)
        if len(raw) > 6_000_000:
            raise ValueError("相机 JPEG 超过 6 MB")
        image = decode(raw)
    if w <= 0 or h <= 0:
        raise ValueError("无效的相机尺寸")
    result = []
    for label, score, x, y, bw, bh in boxes[:40]:
        if not (0.4 <= score <= 1 and bw > 0 and bh > 0 and x < w and y < h and x+bw > 0 and y+bh > 0):
            continue
        x1, y1 = round(max(0, x/w)*image.width), round(max(0, y/h)*image.height)
        x2, y2 = round(min(1, (x+bw)/w)*image.width), round(min(1, (y+bh)/h)*image.height)
        if x2 > x1 and y2 > y1:
            result.append([label, score, x1, y1, x2-x1, y2-y1])
    return frame, image, sorted(result, key=lambda b: -b[1])


def compare(model, target, reference, image, boxes):
    """18788 compares the whole image and up to four YOLO crops."""
    crops, rects = [image], [None]
    for _, _, x, y, w, h in boxes:
        if min(w, h) < 36:
            continue
        rect = [x, y, min(x+w, image.width), min(y+h, image.height)]
        crops.append(image.crop(rect))
        rects.append(rect)
        if len(crops) == 5:
            break
    prompts = [f"一张{target}的照片", target, "普通的背景", "空旷的地面", "建筑物和街道"]
    images, texts = model.run(crops, prompts)
    if reference is not None:
        scores = images @ reference
        i = int(scores.argmax())
        possible, route = scores[i] >= .81, "image"
    else:
        related = images @ texts.T
        scores = related[:, :2].mean(axis=1)
        i = int(scores.argmax())
        possible = scores[i] >= .29 and scores[i] > related[i, 2:].max() + .015
        route = "text"
    return dict(state="possible" if possible else "weak", score=round(float(scores[i]), 3),
                route=route, rect=rects[i])


class Search:
    def __init__(self, target="", ref=None, label=None):
        self.target, self.label = target.strip(), label
        self.recent = deque(maxlen=3)
        if label:
            return
        if not (self.target or ref):
            raise ValueError("请指定类别、文字或参考图")
        photo = decode(Path(ref).read_bytes()) if ref else None
        if photo and "猫" in self.target:
            self.model = Matcher()
            self.cat = self.model.ref(photo)[0]
        else:
            self.model = Semantic()
            self.cat = None
            self.reference = self.model.run([photo], ["照片"])[0][0] if photo else None

    def inspect(self, image, boxes=(), live=False):
        if self.label:
            hits = [b for b in boxes if b[0] == self.label and b[1] >= .45]
            return dict(label=self.label, count=len(hits), boxes=hits)
        if self.cat is None:
            return compare(self.model, self.target, self.reference, image, boxes)
        result = self.model.query(image, self.cat, boxes)
        if live:
            self.recent.append(result["state"] == "possible")
            if self.recent[-1] and sum(self.recent) < 2:
                result["state"] = "uncertain"
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", help="相机 YOLO 类别，如 person 或 cat")
    parser.add_argument("--target", default="", help="物品描述，或用 猫 指定猫脸比对")
    parser.add_argument("--ref", type=Path, help="参考照片")
    parser.add_argument("--camera", help="MaixCAM2 /snap 或本机工作台 /frame 的完整地址")
    parser.add_argument("--live", action="store_true", help="连续取帧，Ctrl+C 退出")
    parser.add_argument("photos", type=Path, nargs="*")
    args = parser.parse_args()
    if bool(args.camera) == bool(args.photos):
        parser.error("请选择 --camera 或一组现场照片")
    if args.live and not args.camera:
        parser.error("--live 需要 --camera")
    if args.label and (not args.camera or args.ref or args.target):
        parser.error("--label 仅与 --camera 搭配使用")
    if not (args.target.strip() or args.ref or args.label):
        parser.error("请提供 --target、--ref 或 --label")
    search = Search(args.target, args.ref, args.label)
    for path in args.photos:
        match = search.inspect(decode(path.read_bytes()))
        print(json.dumps(dict(photo=str(path), **match), ensure_ascii=False))
    previous = None
    while args.camera:
        start = time.monotonic()
        frame, image, boxes = snapshot(args.camera)
        if frame != previous:
            result = search.inspect(image, boxes, args.live)
            print(json.dumps(dict(frame=frame, **result), ensure_ascii=False), flush=True)
            previous = frame
        if not args.live:
            break
        interval = .55 if args.ref and "猫" in args.target else .2
        time.sleep(max(0, interval - (time.monotonic() - start)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
