"""Model calls run on the CAM, using the same SDK and device signer as its launcher."""
import base64
import io
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import wave


class Notice(Exception):
    """Only these errors are safe to return to the browser."""


def text_field(data, name, limit):
    value=data.get(name)
    if not isinstance(value,str) or not 0<len(value.strip())<=limit:
        raise Notice('请输入 1 到 %d 个字。'%limit)
    return value.strip()


def wav_from_pcm(pcm):
    if len(pcm)%2 or not 0<len(pcm)<=48000*75:
        raise Notice('合成音频过长或无效，请缩短文稿。')
    buf=io.BytesIO()
    # The service may use streaming RIFF lengths. Supply actual sizes for browser seek/download.
    with wave.open(buf,'wb') as f:
        f.setparams((1,2,24000,0,'NONE','not compressed'))
        f.writeframes(pcm)
    return base64.b64encode(buf.getvalue()).decode('ascii')


def get_pcm(data):
    raw=base64.b64decode(data['wav'],validate=True)
    with wave.open(io.BytesIO(raw),'rb') as f:
        if (f.getnchannels(),f.getsampwidth(),f.getframerate())!=(1,2,24000):
            raise Notice('音频格式不正确，请重新合成。')
        pcm=f.readframes(24000*75+1)
    if len(pcm)%2 or not 0<len(pcm)<=48000*75:
        raise Notice('语音时长不合适，请重新合成。')
    return pcm


def synthesize_pcm(auth,text):
    from map_demos import speech
    from device.cam2_audio import wav_pcm24
    with tempfile.TemporaryDirectory(dir='/dev/shm') as d:
        dst=Path(d)/'speech.wav'
        speech.synthesize_wav(auth.api_key,text,dst,signer=auth.signer)
        return wav_pcm24(dst)


class ModelTools:
    def __init__(self,voice):
        self.voice=voice
        self.lock=threading.Lock()
        self.generating={k:threading.Lock() for k in ('vision','speech')}
        self.proc=None
        self.request_id=None
        self.cancelled={}

    def infer(self,op,data):
        from map_demos.config import credentials
        from map_demos import vision,speech
        auth=credentials()
        if op=='vision':
            prompt=text_field(data,'prompt',480)
            img=base64.b64decode(data['jpeg'],validate=True)
            if not 4<=len(img)<=4*1024**2 or not img.startswith(b'\xff\xd8') or not img.endswith(b'\xff\xd9'):
                raise Notice('请使用小于 4 MB 的画面。')
            value=vision.describe_jpeg(auth.api_key,img,prompt,signer=auth.signer)
            return {'answer':value.strip(),'model':vision.MODEL}
        text=text_field(data,'text',180)
        if op=='announce':
            rid=text_field(data,'id',64)
            with self.lock:
                if rid in self.cancelled:return {'stopped':True}
                if self.proc or self.voice.alive():raise Notice('请先结束松果 CAM 上的语音对话或播报。')
            # Keep the vendor PCM on the device. Return only the playback receipt.
            pcm=synthesize_pcm(auth,text)
            result=self.play_pcm(rid,pcm)
            return dict(result,model=speech.MODEL,seconds=round(len(pcm)/48000,2))
        pcm=synthesize_pcm(auth,text)
        return {'wav':wav_from_pcm(pcm),'seconds':round(len(pcm)/48000,2),'model':speech.MODEL}

    def stop(self,rid=None):
        with self.lock:
            if rid:
                now=time.monotonic()
                self.cancelled={k:v for k,v in self.cancelled.items() if now-v<180}
                self.cancelled[rid]=now
            if self.proc and (not rid or rid==self.request_id):
                if self.proc.poll() is None:self.proc.terminate()
            return {'stopped':True}

    def play(self,data):
        rid=text_field(data,'id',64)
        pcm=get_pcm(data)
        return self.play_pcm(rid,pcm)

    def play_pcm(self,rid,pcm):
        if len(pcm)%2 or not 0<len(pcm)<=48000*75:
            raise Notice('合成音频过长或无效，请重试。')
        with self.lock:
            if rid in self.cancelled:return {'stopped':True}
            if self.proc or self.voice.alive():raise Notice('扬声器正在使用，请先结束对话或停止播报。')
            proc=subprocess.Popen(['aplay','-N','-q','-D','plughw:0,1','-t','raw',
                                   '-c','1','-r','24000','-f','S16_LE'],
                                  stdin=subprocess.PIPE,stderr=subprocess.DEVNULL)
            self.proc,self.request_id=proc,rid
        try:
            proc.communicate(input=pcm,timeout=6+len(pcm)/48000)
            if proc.returncode<0:return {'stopped':True}
            if proc.returncode:raise Notice('松果 CAM 扬声器忙，请稍后重播。')
            return {'played':True}
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            with self.lock:
                self.request_id=self.proc=None

    def call(self,op,raw):
        try:
            data=json.loads(raw)
            if not isinstance(data,dict):raise ValueError()
            if op=='stop':return self.stop(text_field(data,'id',64))
            if op=='play':return self.play(data)
            if op not in self.generating and op!='announce':raise Notice('未知请求')
            gate=self.generating['speech' if op=='announce' else op]
            if not gate.acquire(False):raise Notice('上一条请求还在处理中，请稍后再试。')
            try:return self.infer(op,data)
            finally:gate.release()
        except Notice as exc:return {'error':str(exc)}
        except urllib.error.HTTPError as exc:
            msg={401:'请检查松果 CAM 设备绑定',403:'请检查设备权限',429:'调用过于频繁或额度不足'}.get(exc.code,'模型服务暂不可用')
            return {'error':msg+'（HTTP %d）'%exc.code}
        except (urllib.error.URLError,socket.timeout,TimeoutError):
            return {'error':'模型连接超时，请确认松果 CAM 的 Wi-Fi 能上网。'}
        except (KeyError,ValueError,TypeError,wave.Error,EOFError):
            return {'error':'图片、文稿或模型回复格式异常，请重试。'}
        except Exception as exc:
            # Never forward API request headers, secrets or raw SDK error bodies.
            print('model request failed',type(exc).__name__,flush=True)
            return {'error':'请求未完成，请检查设备绑定或网络。'}
