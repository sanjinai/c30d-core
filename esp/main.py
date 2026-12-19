# C30D WiFi remote bridge (ESP32-S3, MicroPython).
# Phone joins WiFi "C30D-Car", opens http://192.168.4.1
# Browser sends a drive command every 100 ms while a button is held;
# this bridge forwards "V l r" to the car over UART1 (TX=17 -> car D6,
# RX=18 <- car D5). If no command arrives for 500 ms it sends "S";
# the car itself also brakes 300 ms after the last command.
import network, asyncio, time, hashlib, binascii
from machine import UART, Pin

from config import SSID, PASSWORD
MAX_SPEED = 80

uart = UART(1, baudrate=115200, tx=17, rx=18, timeout=0)
last_cmd_ms = 0
moving = False
cur = (0, 0)
DEBUG = False
telemetry = b""
try:
    from neopixel import NeoPixel
    led = NeoPixel(Pin(48), 1)
except Exception:
    led = None

def show(r, g, b):
    if led:
        led[0] = (r, g, b); led.write()

def ap_up():
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    ap.config(essid=SSID, password=PASSWORD, authmode=3, channel=6)
    return ap

PAGE = open("index.html", "rb").read()

def clamp(v):
    return max(-MAX_SPEED, min(MAX_SPEED, v))

def drive(l, r):
    global last_cmd_ms, moving, cur
    cur = (clamp(l), clamp(r))
    if not moving:
        uart.write(b"V %d %d\n" % cur)
    last_cmd_ms = time.ticks_ms()
    moving = True
    show(0, 20, 0)

def stop():
    global moving
    uart.write(b"S\n")
    moving = False
    show(0, 0, 20)

# The bridge feeds the car's 300 ms timeout itself every 100 ms while the
# phone's last command is younger than LINK_MS, so short WiFi hiccups do not
# stutter the car; a longer silence stops it.
LINK_MS = 500
async def watchdog():
    while True:
        if moving:
            if time.ticks_diff(time.ticks_ms(), last_cmd_ms) > LINK_MS:
                stop()
                if DEBUG: print("link timeout -> S")
            else:
                uart.write(b"V %d %d\n" % cur)
        await asyncio.sleep_ms(100)

async def reader():
    global telemetry
    buf = b""
    while True:
        d = uart.read()
        if d:
            buf += d
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if line.startswith(b"T "):
                    telemetry = line
                    if DEBUG and moving: print("car", line)
                elif DEBUG and line:
                    print("car", line)
            if len(buf) > 512:
                buf = b""
        await asyncio.sleep_ms(20)

WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

async def ws_send(w, data):
    if isinstance(data, str):
        data = data.encode()
    n = len(data)
    hdr = bytes((0x81, n)) if n < 126 else bytes((0x81, 126, n >> 8, n & 255))
    w.write(hdr + data)
    await w.drain()

async def ws_session(r, w, key):
    acc = binascii.b2a_base64(hashlib.sha1(key + WS_GUID).digest()).strip()
    w.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
    await w.drain()
    if DEBUG: print(time.ticks_ms(), "ws open")
    alive = [True]
    async def pusher():
        last = None
        while alive[0]:
            if telemetry is not last:
                last = telemetry
                try:
                    await ws_send(w, b"t " + telemetry)
                except Exception:
                    break
            await asyncio.sleep_ms(200)
    asyncio.create_task(pusher())
    try:
        while True:
            h = await r.readexactly(2)
            op = h[0] & 15
            n = h[1] & 127
            if n == 126:
                e = await r.readexactly(2); n = (e[0] << 8) | e[1]
            elif n == 127:
                break
            mask = await r.readexactly(4) if h[1] & 128 else b"\0\0\0\0"
            pl = bytearray(await r.readexactly(n)) if n else bytearray()
            for i in range(n):
                pl[i] ^= mask[i & 3]
            if op == 8:
                break
            if op == 9:
                w.write(bytes((0x8A, n)) + pl); await w.drain(); continue
            if op != 1:
                continue
            parts = bytes(pl).decode().split()
            if parts and parts[0] == "v" and len(parts) == 3:
                drive(int(parts[1]), int(parts[2]))
            elif parts and parts[0] == "s":
                stop()
    except Exception as e:
        if DEBUG: print("ws err", e)
    finally:
        alive[0] = False
        stop()                      # client gone: stop the car
        if DEBUG: print(time.ticks_ms(), "ws closed")

async def handle(r, w):
    try:
        req = await r.readline()
        key = None
        while True:
            h = await r.readline()
            if not h or h == b"\r\n":
                break
            if h.lower().startswith(b"sec-websocket-key:"):
                key = h.split(b":", 1)[1].strip()
        parts = req.decode().split()
        path = parts[1].split("?", 1)[0] if len(parts) > 1 else "/"
        if path == "/ws" and key:
            await ws_session(r, w, key)
            return
        body, ctype = b"404", "text/plain"
        if path == "/":
            body, ctype = PAGE, "text/html; charset=utf-8"
        elif path == "/s":
            stop(); body = b"ok"
        w.write(b"HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n" % (ctype.encode(), len(body)))
        w.write(body)
        await w.drain()
    except Exception as e:
        if DEBUG: print("http err", e)
    finally:
        try:
            w.close()
            await w.wait_closed()
        except Exception:
            pass

async def main():
    stop()
    if not SSID or not 8 <= len(PASSWORD) <= 63:
        raise ValueError("Set SSID and an 8-63 character PASSWORD in config.py")
    ap = ap_up()
    print("AP", SSID, ap.ifconfig())
    asyncio.create_task(watchdog())
    asyncio.create_task(reader())
    await asyncio.start_server(handle, "0.0.0.0", 80)
    while True:
        await asyncio.sleep(3600)

asyncio.run(main())
