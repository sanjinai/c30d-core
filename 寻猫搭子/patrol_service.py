"""Patrol APIs. No serial writes, remote model calls or autonomous actuation."""
import re
import numpy as np
import secrets
import threading
import time
from collections import OrderedDict
from patrol import intent, route
from semantic import Semantic

class Patrol:
    def __init__(self, cat, decode, upload):
        self.cat, self.decode, self.upload = cat, decode, upload
        self.jobs = OrderedDict()
        self.guard = threading.RLock()
        try:
            self.visual = Semantic()
        except (RuntimeError, OSError):
            self.visual = None

    def store(self, job):
        token = secrets.token_urlsafe(18)
        with self.guard:
            self.jobs[token] = job
            while len(self.jobs) > 12:
                self.jobs.popitem(last=False)
        return token

    def plan(self, data):
        picture = data.get("image")
        spec = intent(data.get("prompt", ""), bool(picture), data.get("area"))
        job = dict(spec=spec, face=None, vec=None, created=time.monotonic())
        if picture:
            if not isinstance(picture, str):
                raise ValueError("无效的目标照片")
            photo = self.decode(self.upload(picture))
            if self.cat and ("猫" in spec["target"] or spec["target"] == "参考图中的目标"):
                try:
                    job["face"] = self.cat.ref(photo)[0]
                except ValueError:
                    pass
            if not job["face"] and self.visual:
                job["vec"] = self.visual.run([photo], ["照片"])[0][0]
        if job["face"]:
            engine = "MeowID 猫脸"
        elif job["vec"] is not None:
            engine = "中文 CLIP 图像"
        elif self.visual and not picture:
            engine = "中文 CLIP 图文"
        else:
            raise ValueError("对应的识别模型未安装，请在设备页检查本地模型。")
        return dict(**spec, token=self.store(job), engine=engine, **route(spec))

    def inspect(self, data):
        token = data.get("token")
        with self.guard:
            job = self.jobs.get(token) if isinstance(token, str) else None
        if not job or time.monotonic()-job["created"] > 7200:
            raise ValueError("搜寻任务已过期，请重新发送目标")
        if data.get("source") != "local" or not isinstance(data.get("image"), str):
            raise ValueError("未获取到现场照片")
        im = self.decode(self.upload(data["image"]))
        boxes = []
        if job["face"]:
            match = self.cat.query(im, job["face"], boxes)
        elif data.get("current") is True and job["vec"] is None:
            match = self.locate(job["spec"]["target"], im, boxes)
        else:
            match = self.compare(job, im, boxes)
        return dict(match=match, size=list(im.size), hazard=False, photo=None, frame=None)

    def locate(self, target, image, boxes):
        """Rank overlapping regions even when the requested object is outside YOLO's labels."""
        w, h = image.size
        pocket = re.search(r"(?:大疆|dji|osmo)?\s*pocke[tr]\b|口袋相机", target, re.I)
        words = [target, f"一张{target}的照片"]
        if pocket:
            words = ["大疆 Pocket", "大疆口袋相机", "手持云台相机", "大疆灵眸手持云台相机"]
        negatives = ["空白背景", "地板", "墙面", "室内场景"]
        if not re.search(r"人|穿|男|女|衣|鞋|帽|背包", target):
            negatives.extend(["人物", "穿着衣服的人"])
        if not re.search("椅|桌|凳|家具", target):
            negatives.append("桌椅")
        if not re.search("杯|瓶|饮料", target):
            negatives.append("杯子")
        regions = []
        for label, _, x, y, bw, bh in boxes[:10]:
            if label == "person" and "人物" in negatives:
                continue
            if min(bw,bh) >= 32:
                regions.append((x,y,min(w,x+bw),min(h,y+bh)))
        count = len(regions)
        # Cover the whole field. Grid results denote a region, not an object boundary.
        tw, th = round(w*.225), round(h*.45)
        for i in range(7):
            for j in range(4):
                x, y = round((w-tw)*i/6), round((h-th)*j/3)
                regions.append((x,y,x+tw,y+th))
        comparisons = []
        for k in range(0, len(regions), 7):
            imgs, text = self.visual.run([image.crop(r) for r in regions[k:k+7]], words+negatives)
            comparisons.extend(imgs @ text.T)
        sims = np.asarray(comparisons)
        scores = sims[:,:len(words)].mean(axis=1)
        gap = scores - sims[:,len(words):].max(axis=1)
        i = int((scores + gap*.5).argmax())
        possible = scores[i] >= .30 and gap[i] >= .02 and scores[i] > np.median(scores)+.023
        return dict(state="possible" if possible else "weak", score=round(float(scores[i]),3),
                    route="text", rect=list(regions[i]) if possible else None, region=i>=count)

    def compare(self, job, image, boxes):
        reference, target = job["vec"], job["spec"]["target"]
        if reference is None and re.search(r"pocke[tr]|口袋相机|云台相机", target, re.I):
            return self.locate(target, image, boxes)
        crops, rects = [image], [None]
        for _, _, x, y, w, h in boxes:
            if min(w, h) < 36 or len(crops) == 5:
                continue
            rect = [x, y, min(x+w,image.width), min(y+h,image.height)]
            crops.append(image.crop(rect))
            rects.append(rect)
        prompts = [f"一张{target}的照片", target, "普通的背景", "空旷的地面", "建筑物和街道"]
        images, texts = self.visual.run(crops, prompts)
        if reference is not None:
            scores = images @ reference
            i = int(scores.argmax())
            possible, label = scores[i] >= .81, "image"
        else:
            related = images @ texts.T
            scores = related[:, :2].mean(axis=1)
            i = int(scores.argmax())
            possible = scores[i] >= .29 and scores[i] > related[i, 2:].max()+.015
            label = "text"
        return dict(state="possible" if possible else "weak", score=round(float(scores[i]), 3),
                    route=label, rect=rects[i])
