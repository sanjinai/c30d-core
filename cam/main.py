"""MaixCAM2. Return one JPEG and its YOLO11n detections per GET /snap."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from maix import camera, nn, app

condition = threading.Condition()
latest = None
requested = False


class Snapshot(BaseHTTPRequestHandler):
    disable_nagle_algorithm = True
    timeout = 4

    def log_message(self, *args):
        pass

    def do_GET(self):
        global requested
        if self.path.partition("?")[0] != "/snap":
            return self.send_error(404)
        with condition:
            previous = latest
            requested = True
            ok = condition.wait_for(lambda: latest is not previous, timeout=3)
            frame = latest
        if not ok:
            return self.send_error(503)
        number, jpeg, result = frame
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(jpeg)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame", str(number))
        self.send_header("X-Result", result)
        self.end_headers()
        self.wfile.write(jpeg)


def run():
    global latest, requested
    model = nn.YOLO11(model="/root/models/yolo11n.mud", dual_buff=False)
    cam = camera.Camera(model.input_width(), model.input_height(), model.input_format(),
                        fps=30, buff_num=2)
    number = 0
    try:
        with ThreadingHTTPServer(("0.0.0.0", 8000), Snapshot) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                for _ in range(8):
                    cam.read()
                while not app.need_exit():
                    img = cam.read()
                    with condition:
                        if not requested:
                            continue
                        requested = False
                    start = time.monotonic()
                    boxes = [[model.labels[o.class_id], round(o.score, 3), o.x, o.y, o.w, o.h]
                             for o in model.detect(img, conf_th=0.25, iou_th=0.45)
                             if 0 <= o.class_id < len(model.labels)][:40]
                    ms = round((time.monotonic() - start) * 1000, 1)
                    meta = json.dumps([img.width(), img.height(), ms, boxes], separators=(",", ":"))
                    jpeg = bytes(img.to_jpeg(quality=55).to_bytes())
                    number += 1
                    with condition:
                        latest = (number, jpeg, meta)
                        condition.notify_all()
            finally:
                server.shutdown()
    finally:
        cam.close()


if __name__ == "__main__":
    run()
