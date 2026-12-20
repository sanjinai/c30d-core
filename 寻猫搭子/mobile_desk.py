"""Serve a short-lived, private link for the hotspot owner. Motor WebSockets stay direct."""
import argparse
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import re
import secrets
from time import monotonic

from ros_car.intent import infer
from vehicle import drive_page, private_ip

LOCAL='127.0.0.1:18765'
POSTS={'agent/plan','agent/inspect','agent/forget','agent/intent','agent/chat',
       'api/cam/vision','api/cam/announce','api/cam/stop',
       'api/live/status','api/live/start','api/live/beat','api/live/stop'}

def mobile_page(host):
    # A phone cannot access a ROS loopback socket on the Mac.
    page=drive_page()
    page=page.replace("location.host!=='"+LOCAL+"'", "location.host!=="+json.dumps(host))
    page=page.replace(" ws://127.0.0.1:18790 "," ")
    page=page.replace("fetch('/", "fetch('./")
    page=page.replace("crypto.randomUUID()", "Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')")
    page=re.sub(r'<option value="(?:ros|bench)">[^<]*</option>','',page)
    page=page.replace("location.hash==='#bench'?'bench':location.hash==='#ros'?'ros':'direct'", "'direct'")
    page=page.replace('<a href="/assistant">相机工作台 ↗</a>', '<small>手机直连模式</small>')
    page=page.replace("const sock=new WebSocket('ws://127.0.0.1:18790/intent');", "return reject();")
    return page.encode()

class Mobile(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def send_data(self,code,data,typ='application/json',extra=None):
        self.send_response(code)
        self.send_header('Content-Type',typ)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        for k,v in (extra or {}).items():self.send_header(k,v)
        self.end_headers()
        if self.command!='HEAD':self.wfile.write(data)

    def handle_request(self):
        s=self.server
        if (self.client_address[0] not in s.clients or self.headers.get('Host')!=s.host
            or not self.path.startswith(s.path)):
            return self.send_error(404)
        action=self.path[len(s.path):]
        headers={}
        body=None
        if self.command in ('HEAD','GET') and not action:
            return self.send_data(200,mobile_page(s.host),'text/html; charset=utf-8')
        if self.command=='GET' and action=='frame' and self.headers.get('X-Preview')=='1':
            if self.headers.get('X-Motion')=='1':headers['X-Motion']='1'
            for k in ('X-Preview','X-Detect','X-After'):
                v=self.headers.get(k,'')
                if not re.fullmatch(r'-?\d{1,14}',v):return self.send_error(400)
                headers[k]=v
        elif self.command=='POST' and action in POSTS:
            if self.headers.get('Origin')!='http://'+s.host or self.headers.get('X-CAM')!='1':
                return self.send_error(403)
            try:n=int(self.headers.get('Content-Length','0'))
            except ValueError:return self.send_error(400)
            if not 0<=n<=6291456:return self.send_error(413)
            body=self.rfile.read(n)
            if action=='agent/intent':
                try:
                    if n>2048:raise ValueError()
                    obj=json.loads(body)
                    if not isinstance(obj,dict):raise ValueError()
                    return self.send_data(200,json.dumps(infer(obj.get('text'),obj.get('has_target') is True)).encode())
                except ValueError:return self.send_error(400)
            scene='patrol' if action.startswith('api/live/') and self.headers.get('X-Scene')=='patrol' else 'daily'
            headers={'Origin':'http://'+LOCAL,'X-CAM':'1','X-Scene':scene,
                     'Content-Type':'image/jpeg' if action in ('api/live/start','api/live/beat') else 'application/json'}
        else:return self.send_error(404)
        conn=HTTPConnection('127.0.0.1',18765,timeout=145 if action.startswith('api/cam/') else 26)
        try:
            conn.request(self.command,'/'+action,body,headers)
            r=conn.getresponse()
            extra={k:r.getheader(k) for k in ('X-Frame','X-Result') if r.getheader(k)}
            if r.status==200 and action=='frame':
                return self.send_data(200,r.read(2_000_001),'image/jpeg',extra)
            if r.getheader('Content-Type','').startswith('application/json'):
                return self.send_data(r.status,r.read(7*1024**2))
            self.send_data(502,b'{"error":"Mac service unavailable"}')
        except OSError:self.send_error(503)
        finally:conn.close()

    def do_GET(self):
        try:self.handle_request()
        except (OSError,TimeoutError):pass
    do_POST=do_HEAD=do_GET

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('ip',type=private_ip)
    parser.add_argument('phone',type=private_ip)
    args=parser.parse_args()
    network=ipaddress.ip_network(f'{args.ip}/28',strict=False)
    if args.ip not in network or args.phone not in network:parser.error('requires the paired phone hotspot')
    with ThreadingHTTPServer((str(args.ip),18768),Mobile) as server:
        server.host=f'{args.ip}:18768'
        server.clients={str(args.ip),str(args.phone)}
        server.path='/drive/'+secrets.token_urlsafe(18)+'/'
        server.timeout=5
        print('http://'+server.host+server.path,flush=True)
        until=monotonic()+3*3600
        while monotonic()<until:server.handle_request()
