"""Exercise the ESP32 WebSocket sender with a simulated clock and no hardware."""

import asyncio
import json
from types import SimpleNamespace
import unittest

from test_boost import Clock, firmware


class TelemetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.log = []
        self.clock = Clock()
        self.fw = firmware(self.clock, self.log)

    def test_queries_do_not_feed_drive_or_duplicate_regular_reports(self):
        poll = self.fw['poll_feedback']
        got = self.fw['received_feedback']
        poll()
        poll()
        self.assertEqual(self.log, [b'Q\n'])
        got(b'T 1000 STOP tgt=0,0,0,0')
        self.clock.ms += 349
        poll()
        self.assertEqual(len(self.log), 1)
        self.clock.ms += 1
        poll()
        self.assertEqual(self.log, [b'Q\n'] * 2)
        self.fw['moving'] = True
        poll()
        self.clock.ms += 99
        poll()
        self.assertEqual(len(self.log), 2)
        self.clock.ms += 1
        poll()
        self.assertEqual(len(self.log), 3)
        for tick in range(12):
            self.clock.ms += 200
            got(b'T %d RUN tgt=10,10,10,10' % (2000+tick*200))
            poll()
        self.assertEqual(len(self.log), 3)
        self.fw['moving'] = False
        poll()
        self.clock.ms += 100
        poll()
        self.assertEqual(self.log, [b'Q\n'] * 4)
        self.assertEqual(self.fw['last_cmd_ms'], 0)
        self.assertEqual(self.fw['telemetry'], b'')

    async def test_only_changed_samples_are_forwarded_without_an_extra_run_period(self):
        reader = asyncio.StreamReader()
        jobs, frames = [], []
        elapsed = 0

        def sample(tick):
            return b'T %d RUN tgt=10,10,10,10 spd=10,10,10,10 pwm=130,130,130,130 enc=1,2,3,4' % tick

        def write(data):
            if data.startswith(b'HTTP/'):
                return
            frames.append((elapsed, data))

        async def drain():
            nonlocal elapsed
            if frames:
                elapsed += 13  # Simulate WS backpressure on each outgoing frame.

        async def poll(ms):
            nonlocal elapsed
            elapsed += ms
            # New RUN lines arrive just after the first poll, then every 200 ms.
            # Re-create even an identical bytes object to catch duplicate sends.
            if elapsed > 0:
                self.fw['telemetry'] = sample(min(5, (elapsed - 1) // 200) * 200)
            if elapsed >= 1800:
                reader.feed_data(bytes([136, 0]))
            await asyncio.sleep(0)

        self.fw['asyncio'].sleep_ms = poll
        self.fw['asyncio'].create_task = lambda coro: jobs.append(asyncio.create_task(coro))
        writer = SimpleNamespace(write=write, drain=drain)
        await asyncio.wait_for(self.fw['ws_session'](reader, writer, b'offline'), timeout=1)
        await asyncio.gather(*jobs)
        self.assertEqual(len(frames), 6)
        for i, (sent, payload) in enumerate(frames):
            tick = i * 200
            line = b't ' + sample(tick)
            self.assertEqual(payload, bytes([129, len(line)]) + line)
            self.assertTrue(0 <= sent - (tick + 1) <= 20, (tick, sent))
        self.assertEqual(self.log, [b'Q\n', b'S\n'])  # query, then disconnect

    async def test_version_marker_is_read_only(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b'GET /status HTTP/1.1\r\n\r\n')
        reader.feed_eof()
        packets = []

        async def drain():
            pass

        writer = SimpleNamespace(write=packets.append, drain=drain, close=lambda: None,
                                 wait_closed=drain)
        await self.fw['handle'](reader, writer)
        payload = b''.join(packets).split(b'\r\n\r\n', 1)[1]
        self.assertEqual(json.loads(payload), {
            'device': 'C30D-S3', 'wifi': 'hotspot-v1', 'telemetry': 'query-v2'})
        self.assertEqual(self.log, [])


if __name__ == '__main__':
    unittest.main()
