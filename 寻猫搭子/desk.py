"""Local-only camera dashboard, with one SSH transport shared by all tabs."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.client import HTTPConnection, HTTPException
from pathlib import Path
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from link import usb, read
from vehicle import drive_page

ROOT = Path(__file__).resolve().parent
URL = 'http://127.0.0.1:18765/'
KNOWN_HOST = 'songguo-cam'  # Stable, locally verified OpenSSH known_hosts alias.

def camera_mac(value):
    mac = value.strip().lower()
    if mac and (not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}',mac)
                or int(mac[:2],16) & 1 or not int(mac.replace(':',''),16)):
        raise ValueError('CAM_MAC 需为六组以冒号分隔的十六进制数，使用摄像头的无线网卡地址')
    return mac

CAM_MAC = camera_mac(os.environ.get('CAM_MAC',''))
status = {'line':'正在检查 USB','state':'正在查找设备','via':'','usb':None}
ready = threading.Event()
preview_requested = threading.Event()
pending_speech = {}
speech_guard = threading.Lock()
DRIVE_PREVIEW_FPS = 3.5
PREVIEW_IDLE = 2.5

def check_usb():
    try:
        status['line'],status['usb']=usb()
    except (OSError,ValueError,subprocess.TimeoutExpired):
        status['line'],status['usb']='无法读取 USB 状态',None

def watch_usb():
    while True:
        time.sleep(3)
        check_usb()

def read_packet(stream):
    prefix=stream.read(8)
    if len(prefix)!=8:
        raise EOFError()
    size,length=struct.unpack('!II',prefix)
    if not (1<=size<=16384 and 4<=length<=2_000_000):
        raise ValueError('帧长度异常')
    meta=stream.read(size)
    data=stream.read(length)
    if len(data)!=length or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise EOFError()
    return meta.decode('ascii'),data

class Latest:
    """Discard superseded frames, even if a browser tab renders slowly."""
    def __init__(self):
        self.changed=threading.Condition()
        self.index=0
        self.last_request=float('-inf')
        self.value=None
        self.timestamp=0
        self.motion=False
        self.motion_until=0
        self.next_preview=0
        self.jpeg_bytes=0
        self.light_requests=0
        self.detect_after=None
        self.detected=None

    def request(self,after,detect=False,motion=False):
        with self.changed:
            self.last_request=time.monotonic()
            # A one-shot detection may preempt the preview but should not
            # turn the next few frames into an unsolicited full-rate burst.
            if motion and not detect:
                # Several visible workbenches can subscribe to the same CAM.
                # An ordinary viewer must not undo the driver's rate limit.
                self.motion_until=self.last_request+1.1
                self.motion=True
            elif not detect and self.last_request>=self.motion_until:
                self.motion=False
            if after<0 or after>self.index or self.last_request-self.timestamp>=.7:
                after=self.index
            if detect:
                after=self.index
                self.detect_after=after
            self.changed.notify_all()
            if detect:
                self.changed.wait_for(lambda: (self.detected and self.detected[0]>after) or not ready.is_set(), timeout=6)
                if self.detected and self.detected[0]>after and time.monotonic()-self.detected[2]<.7:
                    return self.detected[:2]
                return
            self.changed.wait_for(lambda: self.index>after or not ready.is_set(),timeout=6)
            if self.value and self.index>after and time.monotonic()-self.timestamp<0.7:
                return self.index,self.value

    def publish(self,packet):
        meta=json.loads(packet[0])
        inference=len(meta)<6 or meta[5]=='yolo'
        with self.changed:
            self.index+=1
            self.jpeg_bytes+=len(packet[1])
            self.timestamp=time.monotonic()
            if inference:
                self.detected=(self.index,packet,self.timestamp)
                self.detect_after=None
                status['inferences']=status.get('inferences',0)+1
                packet=(json.dumps([*meta[:2],0,[],*meta[4:5],'preview']),packet[1])
            self.value=packet
            self.changed.notify_all()
            return inference

    def diagnostics(self):
        with self.changed:
            return dict(frames=self.index,jpeg_bytes=self.jpeg_bytes,
                        light_requests=self.light_requests,light_fps_limit=DRIVE_PREVIEW_FPS,
                        light_preview=ready.is_set() and status['via']=='Wi-Fi' and
                        self.motion and time.monotonic()-self.last_request<.65)

    def next_frame(self,pending=False):
        # Gate the camera itself, not just delivery of a cached JPEG to the web
        # page. Wi-Fi has one frame in flight. Delay its ACK until a viewer
        # asks again. A detection request wakes the condition immediately.
        with self.changed:
            while ready.is_set():
                now=time.monotonic()
                idle=now-self.last_request
                if idle>=PREVIEW_IDLE:
                    break
                if self.detect_after is not None:
                    return b'+' if pending else b'D'
                if self.motion and status['via']=='Wi-Fi':
                    if self.last_request>self.timestamp:
                        if now>=self.next_preview:
                            self.next_preview=now+1/DRIVE_PREVIEW_FPS
                            self.light_requests+=1
                            return b'P'
                        self.changed.wait(self.next_preview-now)
                        continue
                elif idle<.5 or status['via']=='USB':
                    # Keep ordinary preview at full rate. USB has three
                    # frames in flight, so drain them until the stream closes.
                    return b'+'
                self.changed.wait(PREVIEW_IDLE-idle)
        return None

    def snapshots(self):
        # The standalone C30D app already owns the sensor. Reuse its frame
        # stream via the authenticated tunnel, without a second camera open.
        conn=HTTPConnection('127.0.0.1',18766,timeout=6)
        try:
            while self.next_frame() is not None:
                conn.request('GET','/snap')
                r=conn.getresponse()
                data=r.read(2_000_001)
                meta=r.getheader("X-Result")
                if (r.status!=200 or not meta or len(data)>2_000_000
                    or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9')):
                    raise ValueError("8000 图传没有返回有效实拍帧")
                status['state']='正在传图'
                self.publish((meta,data))
        finally:
            conn.close()

    def run(self):
        while True:
            ready.wait()
            with self.changed:
                if not self.changed.wait_for(lambda: time.monotonic()-self.last_request<1,timeout=2):
                    continue
            try:
                if status.get("preview")=="8000":
                    self.snapshots()
                    continue
                with socket.create_connection(('127.0.0.1',18766),timeout=6) as s:
                    s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                    s.sendall(b'U' if status['via']=='USB' else b'W')
                    with s.makefile('rb') as stream:
                        pending=False
                        while ready.is_set():
                            packet=read_packet(stream)
                            status['state']='正在传图'
                            if self.publish(packet):
                                pending=False
                            ack=self.next_frame(pending)
                            if ack is None:
                                break
                            s.sendall(ack)
                            pending=pending or ack==b'D'
            except (OSError,ValueError,EOFError,HTTPException):
                if ready.is_set():
                    status['state']='相机未返回画面，请退出板载拍照应用'
                time.sleep(.6)
            finally:
                with self.changed:
                    self.value=None
                    self.detected=self.detect_after=None
                    if ready.is_set() and status['state']=='正在传图':
                        status['state']='已连接 · 预览待机'

hub=Latest()

class Web(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    disable_nagle_algorithm=True

    def log_message(self,*args): pass

    def handle(self):
        try: super().handle()
        except (ConnectionError,TimeoutError): pass

    def api_result(self,data,code=200):
        body=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        # Camera credentials stay on CAM. DeepSeek is a separate text-only client.
        if (self.headers.get('Host')!='127.0.0.1:18765'
            or self.headers.get('Origin')!=URL[:-1]
            or self.headers.get('X-CAM')!='1'):
            return self.send_error(403)
        if self.path == '/agent/chat':
            from deepseek_agent import chat
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=32768:
                    self.close_connection=True
                    return self.api_result({'error':'消息过长，请缩短后再试。'},413)
                data=json.loads(self.rfile.read(size))
            except ValueError:
                return self.api_result({'error':'消息格式有误。'},400)
            return self.api_result(chat(data))
        if self.path == '/agent/intent':
            from ros_car.intent import infer
            try:
                size = int(self.headers.get('Content-Length','0'))
                if not 0 < size <= 2048:
                    return self.send_error(413)
                obj = json.loads(self.rfile.read(size))
                if not isinstance(obj, dict):
                    return self.send_error(400)
                return self.api_result(infer(obj.get('text'), obj.get('has_target') is True))
            except ValueError:
                return self.send_error(400)
        if self.path in ('/agent/plan','/agent/inspect','/agent/forget'):
            try:
                from drive_assistant import process
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=5_000_000:return self.send_error(413)
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):return self.send_error(400)
                answer=process(self.path[6:],data)
            except ValueError as e:
                return self.api_result({'error':str(e)[:96]},400)
            except Exception as e:
                print('本机识别失败',type(e).__name__,flush=True)
                return self.api_result({'error':'本机识别暂不可用，请检查模型。'},503)
            return self.api_result(answer)
        routes={'/api/cam/'+k:'/models/'+k for k in ('vision','speech','play','stop','announce')}
        routes.update({'/api/live/'+k:'/'+k for k in ('start','beat','stop','status')})
        if self.path not in routes:return self.send_error(404)
        try:n=int(self.headers.get('Content-Length','0'))
        except ValueError:return self.send_error(400)
        if not 0<=n<=6*1024**2:return self.send_error(413)
        raw=self.rfile.read(n)
        if self.path in ('/api/cam/announce','/api/cam/stop'):
            try:
                rid=json.loads(raw)['id']
                if not isinstance(rid,str) or not 0<len(rid)<=64:raise ValueError()
            except (KeyError,ValueError,TypeError):
                return self.send_error(400)
            if self.path.endswith('/stop'):
                with speech_guard:
                    pending_speech[rid]=time.monotonic()
                    if len(pending_speech)>96:
                        pending_speech.pop(next(iter(pending_speech)))
                if not ready.is_set():return self.api_result({'stopped':True})
            else:
                if not ready.is_set():
                    preview_requested.set()
                    ready.wait(12)
                with speech_guard:
                    if rid in pending_speech:return self.api_result({'stopped':True})
        if not ready.is_set():return self.api_result({'error':'请先连接松果 CAM。'},503)
        scene=self.headers.get('X-Scene','daily')
        if scene not in ('daily','cat','meal','patrol'):return self.send_error(400)
        timeout=140 if self.path.startswith('/api/cam/') and not self.path.endswith('/stop') else 4
        conn=HTTPConnection('127.0.0.1',18771,timeout=timeout)
        try:
            conn.request('POST',routes[self.path],body=raw,
                         headers={'X-Board-Action':'duplex','X-Scene':scene})
            reply=conn.getresponse()
            if reply.status!=200:
                return self.api_result({'error':'设备未能处理请求，请检查画面或重启工作台。'},502)
            data=json.loads(reply.read(7*1024**2))
        except (OSError,HTTPException,ValueError):
            return self.api_result({'error':'设备响应超时，请检查 USB 和松果 CAM 的网络。'},503)
        finally:conn.close()
        self.api_result(data)

    def do_GET(self):
        if self.headers.get('Host')!='127.0.0.1:18765':
            return self.send_error(403)
        if self.path=='/drive' or (self.path=='/' and ('--drive' in sys.argv or '--patrol' in sys.argv)):
            data=drive_page().encode()
            typ='text/html; charset=utf-8'
        elif self.path in ('/','/assistant','/talk','/simulate'):
            data=(ROOT/'index.html').read_bytes()
            typ='text/html; charset=utf-8'
        elif self.path in ('/tools.js','/tools.css','/voice.js','/simulate.js','/simulate.css'):
            data=(ROOT/self.path[1:]).read_bytes()
            typ='text/css; charset=utf-8' if self.path.endswith('.css') else 'text/javascript; charset=utf-8'
        elif self.path=='/status':
            data=json.dumps({**status,**hub.diagnostics()}).encode()
            typ='application/json'
        elif self.path=='/frame' and self.headers.get('X-Preview')=='1':
            preview_requested.set()
            if not ready.is_set():
                return self.send_error(503)
            try:
                seq=int(self.headers.get('X-After','-1'))
            except ValueError:
                return self.send_error(400)
            result=hub.request(seq,self.headers.get('X-Detect')=='1',self.headers.get('X-Motion')=='1')
            if not result:
                return self.send_error(503)
            number,(meta,data)=result
            typ='image/jpeg'
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type',typ)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Length',str(len(data)))
        if typ=='image/jpeg':
            self.send_header('X-Result',meta)
            self.send_header('X-Frame',str(number))
        try:
            self.end_headers()
            self.wfile.write(data)
        except (ConnectionError,TimeoutError):
            self.close_connection=True

def find_board(host):
    targets=[status.get('usb'),host]
    for addr in dict.fromkeys(targets):
        if not addr: continue
        try:
            ip=ipaddress.ip_address(addr)
            if not ip.is_private or ip.is_loopback: continue
            with socket.create_connection((addr,22),timeout=1.2):
                return addr
        except (OSError,ValueError):
            continue
    return None

def patrol_board(host):
    """Only connect to the paired camera, even after a DHCP change."""
    if not CAM_MAC:
        status['state']='请先设置 CAM_MAC 再启动巡检图传'
        return None
    wifi=read('/usr/sbin/ipconfig','getifaddr','en0').strip()
    if status.get('usb'):
        try:
            with socket.create_connection((status['usb'],22),timeout=.6):
                return status['usb']
        except OSError: pass
    if not wifi: return None
    prefix=wifi.rsplit('.',1)[0]+'.'
    def paired():
        known=read('/usr/sbin/arp','-an')
        # macOS may omit the leading zero of an octet in arp output.
        for addr,mac in re.findall(r'\(([0-9.]+)\) at ([0-9a-fA-F:]+) on en0',known):
            normalized=':'.join(part.zfill(2) for part in mac.lower().split(':'))
            if addr.startswith(prefix) and normalized==CAM_MAC:
                return addr
    ip=paired()
    if ip:
        try:
            with socket.create_connection((ip,22),timeout=.65):
                return ip
        except OSError: pass
    if host.startswith(prefix) and host!=wifi:
        try:
            with socket.create_connection((str(ipaddress.IPv4Address(host)),22),timeout=.85):
                if host==paired():return host
        except (ValueError,OSError):pass
    return None

def board_program():
    # Keep board-side SDK imports separate from the camera module.
    voice='\n'.join((ROOT/f).read_text() for f in ('cam_models.py','voice_board.py'))
    start=("voice_ns={'__name__':'board_audio'}\n"
           "exec(compile("+repr(voice)+", 'board_audio', 'exec'),voice_ns)\n"
           "voice_service=voice_ns['serve_voice']()\n")
    return (start+(ROOT/'cam.py').read_text()+"\nvoice_service.end()\nvoice_service.models.stop()\n").encode()


def connect(addr):
    status.update(state='等待 SSH 登录',address=addr,via='USB' if addr==status.get('usb') or '%en' in addr else 'Wi-Fi')
    print('正在连接',addr,status['via'],flush=True)
    ssh=['/usr/bin/ssh','-T',
         '-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no',
         '-o','HostKeyAlias='+KNOWN_HOST,'-o','ExitOnForwardFailure=yes',
         '-o','ConnectTimeout=7','-o','ServerAliveInterval=8','-o','ServerAliveCountMax=2',
         '-L','127.0.0.1:18766:127.0.0.1:18767',
         '-L','127.0.0.1:18771:127.0.0.1:18771','root@'+addr,'python3 -Bu -']
    if '--patrol' in sys.argv:
        if not CAM_MAC:
            raise ValueError('巡检图传需要先设置 CAM_MAC')
        guard = f'test "$(cat /sys/class/net/wlan0/address)" = {CAM_MAC} || exit 1; '
        ssh[-1] = guard + 'exec python3 -Bu -'
        # On a Wi-Fi change the old board-side process may survive the SSH
        # client. Do not launch duplicate services on ports it already owns.
        probe = subprocess.run(ssh[:ssh.index('-L')] + [ssh[-2],guard +
            "ss -ltnH | awk '{print $4}'"],capture_output=True,text=True)
        if probe.returncode: return
        ports=set(probe.stdout.split())
        status['preview']='native'
        if '0.0.0.0:8000' in ports:
            info=HTTPConnection(addr,8000,timeout=4)
            try:
                info.request('GET','/')
                if b'/snap' in info.getresponse().read(65536):
                    status['preview']='8000'
                    ssh[ssh.index('-L')+1]='127.0.0.1:18766:127.0.0.1:8000'
                    ssh[-1]=guard+"echo READY shared; while ss -ltnH | grep -q ':8000 '; do sleep 3; done"
            except (OSError,HTTPException):
                return
            finally:info.close()
        elif {'127.0.0.1:18767','127.0.0.1:18771'}<=ports:
            ssh[-1]=guard+"echo READY existing; while ss -ltnH | grep -q ':18767 '; do sleep 3; done"
    with subprocess.Popen(ssh,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        try:
            if ssh[-1].endswith('python3 -Bu -'):
                proc.stdin.write(board_program())
            proc.stdin.close()
            for line in proc.stdout:
                msg=line.decode(errors='replace').strip()
                if msg.startswith('READY '):
                    status['state']='已连接 · 预览待机'
                    ready.set()
                    print('相机就绪',URL,flush=True)
                elif '采集异常' in msg or 'error' in msg.lower():
                    print(msg[:250],flush=True)
            proc.wait()
        finally:
            ready.clear()
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)

def main():
    start_url=URL+('drive' if '--drive' in sys.argv else 'simulate' if '--simulate' in sys.argv else '')
    if '--open' in sys.argv:
        from http.client import HTTPConnection
        client=HTTPConnection('127.0.0.1',18765,timeout=1)
        try:
            client.request('GET','/status')
            info=json.loads(client.getresponse().read(4096))
            if isinstance(info,dict) and {'frames','via','usb','state'}<=info.keys():
                webbrowser.open(start_url)
                return
        except (OSError,ValueError):
            pass
        finally:
            client.close()
    check_usb()
    with ThreadingHTTPServer(('127.0.0.1',18765),Web) as server:
        workers=[server.serve_forever,watch_usb,hub.run]
        # Preserve in-memory reference photos when only restarting the camera transport.
        if '--external-studio' not in sys.argv:
            from studio import run
            workers.append(run)
        for work in workers:
            threading.Thread(target=work,daemon=True).start()
        print('工作台',start_url,'  按 Ctrl+C 关闭',flush=True)
        if '--open' in sys.argv: webbrowser.open(start_url)
        host=os.environ.get('CAM_HOST','')
        while True:
            if '--on-demand' in sys.argv:
                status['state']='预览待机'
                preview_requested.wait()
                preview_requested.clear()
            status['state']='正在查找设备'
            if '--patrol' in sys.argv:
                try:
                    addr=patrol_board(host)
                except (OSError,subprocess.TimeoutExpired):
                    addr=None
            else:
                addr=find_board(host)
            if not addr:
                time.sleep(3)
                continue
            connect(addr)
            if '--patrol' in sys.argv:
                status['state']='等待相机重新连接'
                time.sleep(6)
                continue
            status['state']='连接已结束，请在启动终端按回车重试'
            host=input('会话结束。按回车自动查找或输入新的设备 IP 地址，Ctrl+C 退出。').strip()

if __name__=='__main__':
    try: main()
    except (KeyboardInterrupt,EOFError): pass
