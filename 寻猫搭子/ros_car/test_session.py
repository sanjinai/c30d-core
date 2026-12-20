"""Offline browser/ROS/peer contract tests."""
import asyncio
import json
import time
import unittest

from ros_car.bench import Bench
from ros_car.session import Session
from ros_car.wheels import parse_telemetry


class Wire:
    def __init__(self):
        self.incoming, self.outgoing = asyncio.Queue(), asyncio.Queue()
        self.closed = False

    async def send(self, message):
        self.outgoing.put_nowait(message)

    async def recv(self):
        message = await self.incoming.get()
        if message is None:
            raise ConnectionError
        return message

    def put(self, message):
        self.incoming.put_nowait(message)

    async def read(self):
        return await asyncio.wait_for(self.outgoing.get(), .8)

    async def close(self):
        self.closed = True


class Gateway:
    echo = True
    frozen = None
    output = (0, 0)

    def __init__(self):
        self.commands, self.samples, self.updates = [], [], []

    @property
    def output_at(self):
        return self.frozen if self.frozen is not None else time.monotonic()

    def twist(self, left, right):
        self.commands.append((left, right))
        if self.echo:
            self.output = (left, right)

    def feedback(self, sample):
        self.samples.append(sample)

    def progress(self, obj):
        self.updates.append(obj)


def report(stamp, speed=0, enc=0):
    field = ",".join([str(speed)] * 4)
    state = "RUN" if speed else "STOP"
    return (f"t T {stamp} {state} tgt={field} spd={field} pwm={field} "
            f"enc={enc},{enc},{enc},{enc}")


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.peer, self.browser, self.gateway = Wire(), Wire(), Gateway()
        self.session = Session(self.browser, self.peer, self.gateway)
        self.runner = asyncio.create_task(self.session.run())
        self.assertEqual(await self.peer.read(), "s")
        await self.frame(report(0))
        self.assertFalse(self.session.stopped)

    async def asyncTearDown(self):
        if not self.runner.done():
            self.runner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await self.runner
        self.assertTrue(self.peer.closed)
        self.assertFalse(self.session.ready)
        self.assertEqual(self.gateway.commands[-1], (0, 0))

    async def frame(self, raw):
        self.peer.put(raw)
        self.assertEqual(await self.browser.read(), raw)

    async def abort(self):
        self.assertEqual(await self.peer.read(), "s")
        self.assertEqual(json.loads(await self.browser.read())["type"], "abort")

    async def start(self):
        await self.frame(report(1000))
        self.assertTrue(self.session.stopped)
        self.browser.put("v 10 10")
        self.assertEqual(await self.peer.read(), "v 10 10")
        self.assertFalse(self.session.stopped)
        await self.frame(report(1200, 10, 40))

    async def test_motion_stop_then_turn(self):
        await self.start()
        self.assertTrue(self.session.ready)
        self.assertGreater(self.session.pose.x, 0)
        self.assertEqual(self.gateway.samples[-1].spd, (10,) * 4)
        self.browser.put("s")
        self.assertEqual(await self.peer.read(), "s")
        self.assertFalse(self.session.stopped)
        await self.frame(report(1400, enc=40))
        self.assertTrue(self.session.stopped)
        self.browser.put("v -80 80")
        self.assertEqual(await self.peer.read(), "v -80 80")
        self.assertEqual(self.gateway.commands[-1], (-80, 80))

    async def test_gates(self):
        self.browser.put("v 10 10")
        await self.abort()
        await self.frame(report(1000))
        self.gateway.frozen = time.monotonic() - .4
        self.browser.put("v 10 10")
        await self.abort()
        self.gateway.frozen = None
        for message in ("v 81 10", "v 5 -81", "v 10 10\ns", "{}", b"v 10 10"):
            self.browser.put(message)
            await self.abort()
        self.assertEqual(set(self.gateway.commands), {(0, 0)})

    async def test_stale_matching_output_is_not_an_ack(self):
        await self.frame(report(1000))
        self.gateway.echo = False
        self.gateway.output = (15, 15)
        self.gateway.frozen = time.monotonic()
        self.browser.put("v 15 15")
        await self.abort()
        self.assertIn((15, 15), self.gateway.commands)

    async def test_missing_ack_and_late_result(self):
        await self.frame(report(1000))
        self.gateway.echo = False
        self.browser.put("v 10 10")
        await self.abort()
        self.gateway.output = (10, 10)
        await asyncio.sleep(.03)
        self.assertTrue(self.peer.outgoing.empty())

    async def test_stop_preempts_pending_ack(self):
        await self.frame(report(1000))
        self.gateway.echo = False
        self.browser.put("v 10 10")
        self.browser.put("s")
        self.assertEqual(await self.peer.read(), "s")
        self.gateway.output = (10, 10)
        await asyncio.sleep(.03)
        self.assertTrue(self.peer.outgoing.empty())

    async def test_lease_and_progress(self):
        await self.start()
        await asyncio.sleep(.1)
        self.browser.put("v 10 10")
        self.assertEqual(await self.peer.read(), "v 10 10")
        self.browser.put('{"type":"progress","done":1}')
        await self.abort()
        self.assertEqual(self.gateway.updates, [{"type": "progress", "done": 1}])

    async def test_duplicate_feedback(self):
        await self.start()
        self.peer.put(report(1200, 10, 40))
        await self.abort()
        self.assertFalse(self.session.ready)
        self.assertEqual(len(self.gateway.samples), 3)

    async def test_missing_telemetry_even_while_renewing(self):
        await self.start()
        for _ in range(4):
            await asyncio.sleep(.11)
            self.browser.put("v 10 10")
            self.assertEqual(await self.peer.read(), "v 10 10")
        await self.abort()
        self.assertFalse(self.session.ready)

    async def test_output_divergence(self):
        await self.start()
        self.gateway.output = (-10, -10)
        await self.abort()
        await self.frame(report(1400, enc=42))
        self.assertFalse(self.session.stopped)
        await self.frame(report(2400, enc=42))
        self.assertTrue(self.session.stopped)

    async def test_malformed_feedback(self):
        await self.start()
        last_x = self.session.pose.x
        self.peer.put("t T bad")
        await self.abort()
        self.assertFalse(self.session.ready)
        await self.frame(report(1400, enc=9000))
        self.assertFalse(self.session.pose.valid)
        await self.frame(report(2400, enc=9000))
        self.assertTrue(self.session.stopped)
        self.assertEqual(last_x, self.session.pose.x)

    async def test_browser_disconnect(self):
        await self.start()
        self.browser.put(None)
        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(self.runner, .5)
        self.assertEqual(await self.peer.read(), "s")


class BenchIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_renew_through_run_then_brake(self):
        browser, peer = Wire(), Bench()
        session = Session(browser, peer, Gateway())
        task = asyncio.create_task(session.run())
        try:
            for _ in range(2):
                raw = await asyncio.wait_for(browser.outgoing.get(), 1.5)
                self.assertTrue(parse_telemetry(raw).stopped)
            self.assertTrue(session.stopped)
            for _ in range(3):
                browser.put("v 10 10")
                await asyncio.sleep(.1)
            self.assertTrue(parse_telemetry(await browser.read()).running)
            browser.put("s")
            self.assertTrue(parse_telemetry(await browser.read()).stopped)
            self.assertTrue(session.stopped)
            self.assertGreater(session.pose.x, 0)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
