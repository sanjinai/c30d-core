# C30D WiFi remote bridge (ESP32-S3, MicroPython).
# Optional station credentials in hotspot.py. Fallback AP is C30D-Car.
# Browser sends a drive command every 100 ms while a button is held;
# this bridge forwards "V l r" to the car over UART1 (TX=17 -> car D6,
# RX=18 <- car D5). If no command arrives for 500 ms it sends "S";
# the car itself also brakes 300 ms after the last command.
import network, asyncio, time, hashlib, binascii
from machine import UART, Pin, reset

from config import SSID, PASSWORD
MAX_SPEED = 80
BOOST_SPEED = 100
BOOST_MS = 300000
LINK_MS = 500
IDLE_REPORT_MS = 1500
RUN_REPORT_MS = 650

uart = UART(1, baudrate=115200, tx=17, rx=18, timeout=0, rxbuf=1024)
last_cmd_ms = 0
moving = False
cur = (0, 0)
DEBUG = False
telemetry = b""
clients = 0
boost_owner = release_owner = None
boost_started = last_feed_ms = motion_started = 0
report_at = report_tick = None
idle_frames = 0
run_at = None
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

async def wifi_up():
    # Never run AP and STA together. Nothing accepts drive requests during setup.
    try:
        from hotspot import WIFI_NAME, WIFI_PASSWORD
    except ImportError:
        return ap_up(), False
    sta = network.WLAN(network.STA_IF)
    try:
        try:
            network.hostname("c30d-car")
        except (AttributeError, OSError, ValueError):
            pass
        sta.active(True)
        try:
            sta.config(pm=network.WLAN.PM_NONE)
        except (AttributeError, OSError, ValueError):
            pass
        sta.connect(WIFI_NAME, WIFI_PASSWORD)
        for _ in range(60):
            if sta.isconnected() and sta.ifconfig()[0] != "0.0.0.0":
                return sta, True
            await asyncio.sleep_ms(250)
    except (OSError, ValueError, TypeError, RuntimeError):
        pass
    sta.active(False)
    return ap_up(), False

PAGE = open("index.html", "rb").read()

def stop():
    global moving, cur
    moving = False
    cur = (0, 0)
    uart.write(b"S\n")
    show(0, 0, 20)

def revoke():
    # Never turn a held boost command into an ordinary drive command on expiry.
    # Require an explicit release from that socket before accepting another V.
    global boost_owner, release_owner
    if boost_owner is not None:
        release_owner = boost_owner
        boost_owner = None
    stop()

def check_limits(now):
    if moving and time.ticks_diff(now, last_cmd_ms) >= LINK_MS:
        revoke()
    if boost_owner is None:
        return
    if (clients != 1 or time.ticks_diff(now, boost_started) >= BOOST_MS or
            report_at is None or time.ticks_diff(now, report_at) > IDLE_REPORT_MS or
            (moving and time.ticks_diff(now, run_at if run_at is not None else motion_started)
             > RUN_REPORT_MS)):
        revoke()

def report(line):
    # Only advancing C30D reports from UART can arm boost. A cached WS frame,
    # OK STOP, a duplicate timestamp, or a coasting wheel is insufficient.
    global report_at, report_tick, idle_frames, run_at
    now = time.ticks_ms()
    check_limits(now)
    try:
        parts = line.split()
        if len(parts) != 7 or parts[0] != b"T" or parts[2] not in (b"STOP", b"RUN"):
            raise ValueError()
        tick = int(parts[1])
        if not 0 <= tick < 4294967296:
            raise ValueError()
        stopped = parts[2] == b"STOP"
        for field, prefix in zip(parts[3:], (b"tgt=", b"spd=", b"pwm=", b"enc=")):
            if not field.startswith(prefix):
                raise ValueError()
            values = field[len(prefix):].split(b",")
            if len(values) != 4:
                raise ValueError()
            for value in values:
                if int(value) and prefix != b"enc=":
                    stopped = False
        if report_tick is not None and not 0 < tick - report_tick <= 1600:
            raise ValueError()
    except ValueError:
        idle_frames = 0
        report_tick = report_at = None
        if boost_owner is not None:
            revoke()
        return
    if report_at is None or time.ticks_diff(now, report_at) > IDLE_REPORT_MS:
        idle_frames = 0
    report_tick, report_at = tick, now
    idle_frames = min(2, idle_frames + 1) if stopped and not moving else 0
    if moving and parts[2] == b"RUN":
        run_at = now
    elif boost_owner is not None and not moving and parts[2] == b"RUN":
        revoke()

def boost(client, mode):
    global boost_owner, boost_started
    now = time.ticks_ms()
    check_limits(now)
    if mode == "0" and boost_owner is not None:
        revoke()
    elif (mode == "1" and clients == 1 and boost_owner is None and release_owner is None
          and not moving and idle_frames >= 2 and report_at is not None
          and time.ticks_diff(now, report_at) <= IDLE_REPORT_MS):
        boost_owner, boost_started = client, now
    if boost_owner is client:
        return b"b 100 %d" % (BOOST_MS - time.ticks_diff(now, boost_started))
    return b"b 80 0"

def drive(client, l, r):
    global last_cmd_ms, last_feed_ms, moving, cur, idle_frames, motion_started, run_at
    now = time.ticks_ms()
    check_limits(now)
    if release_owner is not None:
        return
    same_direction = (l > 0 and r > 0) or (l < 0 and r < 0)
    limit = BOOST_SPEED if boost_owner is client and same_direction else MAX_SPEED
    cur = (max(-limit, min(limit, l)), max(-limit, min(limit, r)))
    idle_frames = 0
    if not moving:
        motion_started = last_feed_ms = now
        run_at = None
        uart.write(b"V %d %d\n" % cur)
    last_cmd_ms = now
    moving = True
    show(0, 20, 0)

def command(client, parts):
    global release_owner
    if not parts:
        return
    if parts[0] == "v" and len(parts) == 3:
        drive(client, int(parts[1]), int(parts[2]))
    elif parts[0] == "s":
        check_limits(time.ticks_ms())
        stop()
        if release_owner is client:
            release_owner = None
    elif parts[0] == "b" and len(parts) == 2 and parts[1] in ("1", "0", "?"):
        return boost(client, parts[1])

def feed():
    global last_feed_ms
    now = time.ticks_ms()
    check_limits(now)
    if moving and time.ticks_diff(now, last_feed_ms) >= 100:
        uart.write(b"V %d %d\n" % cur)
        last_feed_ms = now

async def watchdog():
    while True:
        feed()
        await asyncio.sleep_ms(20)

# One shared query clock for all connected WebSockets. Q reads the real
# C30D counters without touching its drive deadline or acknowledging a stop.
probe_state = False
probe_since = None
probe_rx = None
probe_sent = None

def poll_feedback():
    global probe_state, probe_since, probe_sent
    now = time.ticks_ms()
    if probe_state != moving:
        probe_state = moving
        probe_since = now
    # Let the 50 ms controller sample its encoders before asking. A
    # periodic report already seen in this state makes the query redundant.
    if probe_since is not None:
        if time.ticks_diff(now, probe_since) < 100:
            return
        probe_since = None
    else:
        quiet = 280 if moving else 350
        if probe_rx is not None and time.ticks_diff(now, probe_rx) < quiet:
            return
        if probe_sent is not None and time.ticks_diff(now, probe_sent) < quiet:
            return
    if probe_sent is not None and time.ticks_diff(now, probe_sent) < 100:
        return
    probe_sent = now
    uart.write(b"Q\n")

def received_feedback(line):
    global probe_rx, probe_since, probe_state
    probe_rx = time.ticks_ms()
    if (b" RUN " if moving else b" STOP ") in line:
        probe_state = moving
        probe_since = None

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
                    received_feedback(line)
                    report(line)
                    if DEBUG and moving: print("car", line)
                elif line == b"TIMEOUT STOP" or line.startswith(b"C30D DRIVE READY"):
                    report(b"")  # invalidate old STOP samples after a reset/timeout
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
    global clients, release_owner
    acc = binascii.b2a_base64(hashlib.sha1(key + WS_GUID).digest()).strip()
    w.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
    await w.drain()
    if DEBUG: print(time.ticks_ms(), "ws open")
    alive = [True]
    clients += 1
    if clients > 1 and boost_owner is not None:
        revoke()
    async def pusher():
        last = None
        while alive[0]:
            poll_feedback()
            if telemetry and telemetry != last:
                last = telemetry
                try:
                    await ws_send(w, b"t " + telemetry)
                except Exception:
                    if alive[0]:
                        alive[0] = False
                        revoke()
                        w.close()
                    break
            # Match the UART reader, not the C30D's 200 ms RUN period.
            # Only a changed line generates traffic on this WebSocket.
            await asyncio.sleep_ms(20)
    try:
        asyncio.create_task(pusher())
        while alive[0]:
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
            if not alive[0]:
                break
            parts = bytes(pl).decode().split()
            reply = command(alive, parts)
            if reply is not None:
                await ws_send(w, reply)
    except Exception as e:
        if DEBUG: print("ws err", e)
    finally:
        alive[0] = False
        clients -= 1
        revoke()
        if release_owner is alive:
            release_owner = None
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
        elif path == "/status":
            body, ctype = b'{"device":"C30D-S3","wifi":"hotspot-v1","telemetry":"query-v2"}', "application/json"
        elif path == "/s":
            revoke(); body = b"ok"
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
    wifi, station = await wifi_up()
    addr = wifi.ifconfig()[0]
    print("C30D_READY", "STA" if station else "AP", addr)
    show(0, 15 if station else 0, 20)
    asyncio.create_task(watchdog())
    asyncio.create_task(reader())
    await asyncio.start_server(handle, "0.0.0.0", 80)
    while True:
        await asyncio.sleep_ms(150)
        if station and (not wifi.isconnected() or wifi.ifconfig()[0] != addr):
            # Drop every socket and pending command before reconnecting.
            stop()
            reset()

asyncio.run(main())
