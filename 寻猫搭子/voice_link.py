"""Only an explicit start from the local UI can enable the board's microphone."""
import json
from http.client import HTTPConnection
from io import BytesIO
from PIL import Image

def command(action,body=b''):
    if action not in ('status','start','beat','stop'):raise ValueError('未知操作')
    if action in ('start','beat'):
        if not body.startswith(b'\xff\xd8'):raise ValueError('等待相机传图')
        img=Image.open(BytesIO(body))
        if img.size!=(416,312):raise ValueError('画面尺寸错误')
        img.verify()
    else:body=b''
    c=HTTPConnection('127.0.0.1',18771,timeout=3)
    try:
        c.request('POST','/'+action,body=body,headers={'X-Board-Action':'duplex'})
        r=c.getresponse()
        if r.status!=200:raise ValueError('板上音频服务未就绪')
        return json.loads(r.read())
    except (OSError,ConnectionError):
        return {'active':False,'error':'语音通道未连接，请检查松果 CAM'}
    finally:c.close()
