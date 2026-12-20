"""ESP32 bridge tests with fake time, UART and WS buffers. No device imports."""

import ast
import asyncio
import binascii
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest


class Clock:
    period = 1 << 30
    ms = period - 2000

    def ticks_ms(self):
        return self.ms % self.period

    def ticks_diff(self, now, old):
        half = self.period // 2
        return (now - old + half) % self.period - half


def firmware(clock, log):
    doc = ast.parse((Path(__file__).parent / 'esp/main.py').read_text())
    # Extract pure definitions and constants. Never execute board setup or main.
    doc.body = [node for node in doc.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                or isinstance(node, ast.Assign) and isinstance(node.value, (ast.Constant, ast.Tuple))]
    env = dict(time=clock, led=None, uart=SimpleNamespace(write=log.append), binascii=binascii,
               hashlib=hashlib, asyncio=SimpleNamespace(create_task=lambda coro: coro.close()))
    exec(compile(doc, 'esp/main.py', 'exec'), env)
    return env


class BoostTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.log = []
        self.fw = firmware(self.clock, self.log)
        self.client = object()
        self.fw['clients'] = 1
        self.tick = 0

    def frame(self, dt=1000, state='STOP', speed=0):
        self.clock.ms += dt
        self.tick += dt
        self.fw['report'](('T %d %s tgt=0,0,0,0 spd=%d,0,0,0 pwm=0,0,0,0 enc=-1,2,3,4' %
                           (self.tick, state, speed)).encode())

    def cmd(self, line, client=None):
        return self.fw['command'](client or self.client, line.split())

    def arm(self):
        self.frame()
        self.frame()
        self.assertEqual(self.cmd('b 1'), b'b 100 300000')

    def test_requires_two_recent_advancing_idle_reports_and_one_client(self):
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.frame()
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.frame(0)
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.frame()
        self.frame(speed=1)
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.frame()
        self.frame(state='RUN')
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.frame()
        self.frame()
        self.fw['clients'] = 2
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.fw['clients'] = 1
        self.clock.ms += 1501
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.assertEqual(self.log, [])

    def test_legacy_and_boost_clamps(self):
        self.assertIsNone(self.cmd('v 100 100'))
        self.assertEqual(self.log[-1], b'V 80 80\n')
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.assertIsNone(self.cmd('s'))
        self.arm()
        for text, expected in [('v 120 110', '100 100'), ('v -120 -50', '-100 -50'),
                               ('v 100 32', '100 32'), ('v 120 -100', '80 -80'),
                               ('v -100 0', '-80 0'), ('v 0 100', '0 80')]:
            self.cmd(text)
            self.assertEqual(self.log[-1], ('V ' + expected + '\n').encode())
            self.cmd('s')
            self.assertEqual(self.log[-1], b'S\n')
        self.assertEqual(self.cmd('b ?'), b'b 100 300000')
        self.assertEqual(self.cmd('b 0'), b'b 80 0')
        self.cmd('v 100 100')
        self.assertEqual(self.log[-1], b'S\n')
        self.cmd('s')
        self.cmd('v 100 100')
        self.assertEqual(self.log[-1], b'V 80 80\n')

    def test_expiry_during_motion_wraps_clock_and_cannot_renew(self):
        self.clock.ms -= 5000
        self.arm()
        for _ in range(299):
            self.frame()
            self.fw['feed']()
        self.assertEqual(self.cmd('b 1'), b'b 100 1000')
        self.clock.ms += 800
        self.cmd('v 100 100')
        self.frame(100, 'RUN', 50)
        self.fw['feed']()
        self.assertEqual(self.log[-1], b'V 100 100\n')
        self.assertEqual(self.cmd('b ?'), b'b 100 100')
        self.clock.ms += 100
        self.fw['feed']()
        self.assertEqual(self.log[-1], b'S\n')
        self.assertEqual(self.cmd('b ?'), b'b 80 0')
        self.cmd('v 100 100')
        self.cmd('s', object())
        self.cmd('v 50 50')
        self.assertEqual(self.log[-1], b'S\n')
        self.cmd('s')
        self.cmd('v 100 100')
        self.assertEqual(self.log[-1], b'V 80 80\n')

    def test_delayed_velocity_or_status_cannot_feed_watchdog(self):
        self.arm()
        self.cmd('v 100 100')
        self.clock.ms += 400
        self.assertEqual(self.cmd('b ?'), b'b 100 299600')
        self.clock.ms += 100
        self.cmd('v 100 100')  # even before the watchdog timer gets to run
        self.assertEqual(self.log, [b'V 100 100\n', b'S\n'])
        self.assertEqual(self.cmd('b ?'), b'b 80 0')

    def test_lost_feedback_and_second_client(self):
        self.arm()
        for _ in range(8):
            self.cmd('v 100 100')
            self.clock.ms += 100
            self.fw['feed']()
        self.assertEqual(self.log[-1], b'S\n')
        self.assertEqual(self.cmd('b ?'), b'b 80 0')
        self.cmd('s')
        self.frame()
        self.arm()
        self.cmd('v 100 100')
        self.fw['clients'] += 1
        self.fw['feed']()
        self.assertEqual(self.log[-1], b'S\n')
        self.assertEqual(self.cmd('b ?'), b'b 80 0')

    def test_late_packet_cannot_cross_expiry_and_bad_feedback_cancels(self):
        self.arm()
        for _ in range(299):
            self.frame()
        self.clock.ms += 1000
        self.cmd('v 100 100')
        self.assertEqual(self.log, [b'S\n'])
        self.assertEqual(self.cmd('b 1'), b'b 80 0')
        self.cmd('s')
        self.frame()
        self.arm()
        self.cmd('v 100 100')
        self.fw['report'](b'T 123 STOP tgt=0,0,0')
        self.assertEqual(self.log[-1], b'S\n')
        self.assertEqual(self.cmd('b ?'), b'b 80 0')

    def test_regular_heartbeat_and_timeout(self):
        self.cmd('v 10 10')
        for _ in range(25):
            self.clock.ms += 20
            self.fw['feed']()
        self.assertEqual(self.log, [b'V 10 10\n'] * 5 + [b'S\n'])

    def test_wire_protocol_and_disconnect(self):
        self.frame()
        self.frame()
        self.fw['clients'] = 0
        async def session():
            reader = asyncio.StreamReader()
            for text in ('b ?', 'b 1', 'v 100 100', 's', 'v -100 -100'):
                payload = text.encode()
                reader.feed_data(bytes([129, len(payload) | 128]) + bytes(4) + payload)
            reader.feed_data(bytes([136, 0]))
            reader.feed_eof()
            packets = []
            async def drain():
                return
            writer = SimpleNamespace(write=packets.append, drain=drain)
            await self.fw['ws_session'](reader, writer, b'offline')
            return packets
        frames = asyncio.run(session())
        self.assertEqual([frame[2:] for frame in frames[1:]], [b'b 80 0', b'b 100 300000'])
        self.assertEqual(self.log, [b'V 100 100\n', b'S\n', b'V -100 -100\n', b'S\n'])
        self.assertEqual(self.fw['clients'], 0)
        self.assertIsNone(self.fw['boost_owner'])
        self.assertIsNone(self.fw['release_owner'])


if __name__ == '__main__':
    unittest.main()
