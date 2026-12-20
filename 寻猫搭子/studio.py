"""Cat embeddings stay in RAM on the Mac. Requests only from this local dashboard."""
import base64
import json
import secrets
import sys
import threading
import time
from io import BytesIO
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from cats import Matcher,decode

ORIGIN='http://127.0.0.1:18765'
lock=threading.Lock()
matcher=None
refs={}
example=None

def recording(path):
    # User-supplied 1924x1448 recording of this dashboard. Only extract the two image panels.
    import cv2
    from PIL import Image
    v=cv2.VideoCapture(path)
    try:
        if (int(v.get(3)),int(v.get(4)))!=(1924,1448):return None
        scores=[]
        for n in (0,10,20,30,40):
            v.set(cv2.CAP_PROP_POS_FRAMES,n)
            ok,f=v.read()
            if not ok: break
            im=Image.fromarray(cv2.cvtColor(f,cv2.COLOR_BGR2RGB))
            if not n:
                ref=im.crop((1450,1058,1693,1385))
                emb,_=matcher.ref(ref)
                buf=BytesIO()
                ref.save(buf,'PNG')
            view=im.crop((72,18,1129,808)).resize((640,480))
            result=matcher.query(view,emb)
            if 'score' in result:scores.append(result['score'])
        if scores:return dict(photo=base64.b64encode(buf.getvalue()).decode(),scores=scores)
    finally:v.release()

def initialize(path=None):
    global matcher,example
    try:
        matcher=Matcher()
    except RuntimeError:
        print('未加载 MeowID，使用猫脸比对前请运行 fetch_models.py。',flush=True)
        return
    if path:
        try: example=recording(path)
        except Exception as e: print('录屏样例不可用',type(e).__name__)
    print('MeowID ready',flush=True)

class Studio(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    disable_nagle_algorithm=True
    def log_message(self,*args):pass
    def allowed(self):
        return self.headers.get('Host')=='127.0.0.1:18770' and self.headers.get('Origin')==ORIGIN
    def reply(self,obj,code=200):
        data=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Access-Control-Allow-Origin',ORIGIN)
        self.send_header('Access-Control-Allow-Headers','X-Search, Content-Type, X-Boxes')
        self.send_header('Access-Control-Allow-Methods','POST, OPTIONS')
        self.send_header('Access-Control-Max-Age','600')
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_OPTIONS(self):
        if self.allowed():self.reply({})
        else:self.send_error(403)
    def do_POST(self):
        global example
        if not self.allowed() or self.headers.get('X-Search')!='1':return self.send_error(403)
        try:
            length=int(self.headers.get('Content-Length',0))
            if not 0<=length<=6_000_000:return self.send_error(413)
            data=self.rfile.read(length)
            if self.path.startswith('/voice/'):
                from voice_link import command
                return self.reply(command(self.path[7:],data))
            if matcher is None:return self.reply({'error':'MeowID 尚未就绪，请检查本机模型文件。'},503)
            if self.path=='/example':return self.reply(example or {})
            op,_,key=self.path[1:].partition('/')
            if op=='forget':
                refs.pop(key,None)
                return self.reply({})
            if op not in ('ref','check'):return self.send_error(404)
            with lock:
                img=decode(data)
                if op=='ref':
                    emb,confidence=matcher.ref(img)
                    key=secrets.token_hex(16)
                    if len(refs)>=6:refs.pop(next(iter(refs)))
                    refs[key]=emb
                    return self.reply(dict(key=key,confidence=confidence))
                ref=refs.get(key)
                if ref is None:return self.reply({'error':'请重新选择参考照'},404)
                boxes=json.loads(self.headers.get('X-Boxes','[]'))
                result=matcher.query(img,ref,boxes)
                self.reply(result)
        except (ValueError,OSError) as e:
            self.reply({'error':str(e)[:72] if isinstance(e,ValueError) else '无法读取图片，请换一张清晰照片'},400)
        except Exception as e:
            print('工作台异常',type(e).__name__,flush=True)
            self.reply({'error':'服务暂不可用，请重试'},503)

def run(path=None):
    with ThreadingHTTPServer(('127.0.0.1',18770),Studio) as server:
        initialize(path)
        server.serve_forever()
if __name__=='__main__':run(sys.argv[1] if len(sys.argv)>1 else None)
