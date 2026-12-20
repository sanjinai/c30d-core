import asyncio
import io
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from voice_board import Duplex, Reply, SCENES
from desk import read_packet


class LocalAudio:
    def __init__(self):
        self.level=SimpleNamespace(rms=.05)
        self.muted=False
    def set_muted(self,on):self.muted=on
    def set_on_unit(self,fn):self.submit=fn
    def start_mic(self):pass
    def mic_healthy(self):return True


class Session:
    def __init__(self):
        self.inputs=asyncio.Queue()
        self.events=asyncio.Queue()
    async def send_input(self,unit,jpg):
        await self.inputs.put(unit)
    async def receive(self):
        return await self.events.get()
    def event(self,kind,value=None):
        self.events.put_nowait(dict(type=kind,text=value,pcm_f32_24k=value))


class Turns(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.voice=Duplex()
        self.voice.image=b'test jpeg'
        self.io=LocalAudio()
        self.rt=Session()
        self.played=[]
        self.drain=asyncio.Event()
        async def speaker(pcm):
            self.played.append(bytes(pcm))
            await self.drain.wait()
        self.enterContext(patch('voice_board.play_reply',side_effect=speaker))
        self.tts=self.enterContext(patch('voice_board.synthesize_pcm',return_value=b'short'))
        self.t=asyncio.create_task(self.voice.exchange(self.rt,'test',self.io,lambda x:x,lambda x:x))
        await self.wait_phase('listening')

    async def asyncTearDown(self):
        self.voice.end()
        self.t.cancel()
        result=(await asyncio.gather(self.t,return_exceptions=True))[0]
        if isinstance(result,Exception):raise result

    async def wait_phase(self,phase):
        async def wait():
            while self.voice.phase!=phase:
                if self.t.done():
                    self.t.result()
                    self.fail('unexpected session end')
                await asyncio.sleep(.002)
        await asyncio.wait_for(wait(),1)

    async def send(self,data):
        self.io.submit(data,0)
        return await asyncio.wait_for(self.rt.inputs.get(),.5)

    async def test_two_turns_and_early_listen(self):
        self.assertEqual(await self.send(b'one'),b'one')
        self.rt.event('text','这是')
        self.rt.event('audio',b'ab')
        await self.wait_phase('preparing')
        self.assertTrue(self.io.muted)
        self.assertEqual(await self.send(b'no'),bytes(2))
        self.assertFalse(self.played)
        self.rt.event('text','蓝色。')
        self.rt.event('audio',b'cd')
        self.rt.event('listen')
        await self.wait_phase('speaking')
        self.assertEqual(self.played,[b'abcd'])
        self.assertEqual(self.voice.caption,'这是蓝色。')
        self.rt.event('listen')
        self.rt.event('audio',b'echo')
        self.rt.event('listen')
        for _ in range(3):self.assertEqual(await self.send(b'noise'),bytes(5))
        self.assertTrue(self.io.muted)
        self.assertTrue(self.voice.report()['speaking'])
        self.assertFalse(self.voice.report()['mic'])
        self.drain.set()
        await self.wait_phase('listening')
        self.assertFalse(self.io.muted)
        self.assertEqual(await self.send(b'two'),b'two')
        self.rt.event('text','两只猫。')
        self.rt.event('audio',b'new')
        self.rt.event('listen')
        await self.wait_phase('speaking')
        await self.wait_phase('listening')
        self.assertEqual(self.played,[b'abcd',b'new'])
        self.assertEqual(self.voice.caption,'两只猫。')
        self.tts.assert_not_called()

    async def test_overflow_replaces_every_audio_chunk(self):
        self.rt.event('audio',b'first')
        self.rt.event('text','测试'*10)
        self.rt.event('text','多')
        self.rt.event('audio',b'last')
        self.rt.event('listen')
        await self.wait_phase('speaking')
        self.assertEqual(self.played,[b'short'])
        self.assertEqual(self.voice.caption,'测试'*10)
        self.tts.assert_called_once_with('test',self.voice.caption)

    async def test_exactly_twenty_keeps_original(self):
        self.rt.event('text','图'*19+'。')
        self.rt.event('audio',bytes(240000))
        self.rt.event('listen')
        await self.wait_phase('speaking')
        self.assertEqual(len(self.played[0]),240000)
        self.tts.assert_not_called()

    async def test_audio_without_text_never_bypasses_limit(self):
        self.rt.event('audio',b'unknown')
        await self.wait_phase('preparing')
        self.rt.event('listen')
        await self.wait_phase('listening')
        self.assertFalse(self.played)
        self.assertTrue(self.voice.note)

    async def test_failed_synthesis_restores_listening(self):
        self.tts.side_effect=RuntimeError()
        self.rt.event('text','回答')
        await self.wait_phase('preparing')
        self.rt.event('listen')
        await self.wait_phase('listening')
        self.assertFalse(self.io.muted)
        self.assertFalse(self.played)
        self.assertTrue(self.voice.note)

    async def test_end_when_speaking(self):
        self.rt.event('text','你好')
        self.rt.event('audio',b'test')
        self.rt.event('listen')
        await self.wait_phase('speaking')
        self.voice.end()
        self.drain.set()
        await asyncio.sleep(.13)
        self.assertFalse(self.voice.mic)
        self.assertTrue(self.io.muted)

    def test_sentence_boundary(self):
        r=Reply()
        r.append(dict(type='text',text='蓝色。'+'其他'*20),None)
        self.assertEqual(r.caption(),'蓝色。')
        self.assertIsNone(r.pcm)
        for prompt in SCENES.values():self.assertIn('20',prompt)

    def test_frames(self):
        jpeg=b'\xff\xd8HELLO\xff\xd9'
        packet=struct.pack('!II',2,len(jpeg))+b'[]'+jpeg
        self.assertEqual(read_packet(io.BytesIO(packet)),('[]',jpeg))
        with self.assertRaises(EOFError):read_packet(io.BytesIO(packet[:-1]))

if __name__=='__main__':unittest.main()
