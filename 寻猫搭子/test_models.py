import ast
import io
import json
from pathlib import Path
import socket
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from cam_models import ModelTools,wav_from_pcm,get_pcm
from voice_board import Duplex,SCENES
import desk

class ToolsTest(unittest.TestCase):
    def test_program(self):
        compile(desk.board_program(),'<board>','exec')
        self.assertNotIn('寻猫',SCENES['daily'])

    def test_drive_preview_never_replaces_requested_detection(self):
        # Use the actual frame pump with fake camera, clock and receiver.
        tree=ast.parse(Path(__file__).with_name('cam.py').read_text())
        tree.body=[fn for fn in tree.body if isinstance(fn,ast.FunctionDef) and fn.name=='pump']
        for mode in (b'W',b'U'):
            t=[0.]
            frames=[]
            acks=iter([mode,b'P',b'D',b'+',b''])
            def receive(n):
                t[0]+=.02
                return next(acks)
            def send(packet):
                size,_=struct.unpack('!II',packet[:8])
                frames.append((json.loads(packet[8:8+size])[5],packet[-1],t[0]))
            clock=SimpleNamespace(monotonic=lambda:t[0],sleep=lambda d:t.__setitem__(0,t[0]+d))
            conn=SimpleNamespace(recv=receive,sendall=send,settimeout=lambda *_:None,setsockopt=lambda *_:None)
            image=SimpleNamespace(width=lambda:640,height=lambda:480,
                                  to_jpeg=lambda quality:SimpleNamespace(to_bytes=lambda:bytes([quality])))
            camera=SimpleNamespace(Camera=lambda *a,**kw:SimpleNamespace(read=lambda:image,close=lambda:None))
            scope=dict(socket=socket,json=json,struct=struct,time=clock,camera=camera,w=640,h=480,fmt=None,
                       select=SimpleNamespace(select=lambda *a:([conn] if frames else [],[],[])),
                       parent=SimpleNamespace(poll=lambda _:False),detect=lambda _:[])
            exec(compile(tree,'cam.py','exec'),scope)
            scope['pump'](conn)
            self.assertEqual([f[0] for f in frames],['preview','preview','yolo','preview'])
            if mode==b'W':
                self.assertEqual(frames[1][1],28)
                self.assertGreater(frames[2][1],28)
                self.assertGreaterEqual(frames[2][2]-frames[1][2],.159)
                self.assertGreater(frames[3][1],28)
            else:
                self.assertEqual([f[1] for f in frames],[81]*4)

    def test_wav(self):
        samples=bytes(24000)
        self.assertEqual(get_pcm({'wav':wav_from_pcm(samples)}),samples)

    @patch('cam_models.subprocess.Popen')
    def test_stop_disallows_late_play(self,popen):
        tools=ModelTools(Duplex())
        tools.call('stop',b'{"id":"short"}')
        result=tools.call('play',json.dumps({'id':'short','wav':wav_from_pcm(bytes(5000))}))
        self.assertTrue(result['stopped'])
        popen.assert_not_called()

