"""Run only on MaixCAM2. One local TCP connection delivers a sequence of JPEGs."""
import json
import select
import socket
import struct
import time
import sys
from maix import camera, nn

model = nn.YOLO11(model="/root/models/yolo11n.mud", dual_buff=False)
fmt = model.input_format()
w,h = model.input_width(),model.input_height()
labels = model.labels
# The SSH process can disappear without sending SIGHUP to a non-tty child.
# Detect the broken pipe even when the preview has been paused.
parent = select.poll()
parent.register(sys.stdout, select.POLLERR | select.POLLHUP)

def detect(img):
    return [[labels[o.class_id],round(o.score,3),o.x,o.y,o.w,o.h]
            for o in model.detect(img,conf_th=0.25,iou_th=0.45)
            if 0 <= o.class_id < len(labels)][:40]

def pump(conn):
    conn.settimeout(5)
    conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    mode=conn.recv(1)
    if mode not in (b'U',b'W'):
        return
    # The browser polls at ~5 Hz. Limit wireless backlog and adapt only
    # JPEG compression, never the image used for on-board recognition.
    wifi = mode == b'W'
    quality = 40 if wifi else 81
    window = 1 if wifi else 3
    sent = next_capture = 0
    outstanding=0
    requested=False
    cam=camera.Camera(w,h,fmt,fps=30,buff_num=2)
    try:
        for _ in range(4):
            cam.read()
        while not parent.poll(0):
            light_preview = False
            # Only a few frames can be in transit. One byte acknowledges a complete frame.
            if outstanding>=window or select.select([conn],[],[],0)[0]:
                ack=conn.recv(16)
                if not ack: break
                if wifi and outstanding:
                    elapsed = time.monotonic() - sent
                    if elapsed > .24:
                        quality = max(26, quality - 6)
                    elif elapsed < .10:
                        quality = min(48, quality + 1)
                outstanding=max(0,outstanding-len(ack))
                # D grants one inference. P is a preview ACK while driving.
                requested=b'D' in ack
                light_preview=wifi and not requested and b'P' in ack
            if wifi:
                delay = next_capture - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                next_capture = time.monotonic() + (.16 if light_preview else .10)
            img=cam.read()
            start=time.monotonic()
            boxes=detect(img) if requested else []
            end=time.monotonic()
            jpg=bytes(img.to_jpeg(quality=min(quality,28) if light_preview else quality).to_bytes())
            meta=json.dumps([img.width(),img.height(),round((end-start)*1000,1) if requested else 0,boxes,
                             round((time.monotonic()-end)*1000,1),'yolo' if requested else 'preview'],separators=(',',':')).encode()
            requested=False
            sent=time.monotonic()
            conn.sendall(struct.pack('!II',len(meta),len(jpg))+meta+jpg)
            outstanding+=1
    finally:
        cam.close()

with socket.socket() as listener:
    listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    listener.bind(('127.0.0.1',18767))
    listener.listen(1)
    listener.settimeout(1)
    print('READY',w,h,flush=True)
    while not parent.poll(0):
        try:
            conn,_=listener.accept()
        except socket.timeout:
            continue
        with conn:
            try: pump(conn)
            except (OSError,EOFError): pass
            except Exception as exc: print('采集异常',repr(exc),flush=True)
