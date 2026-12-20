"""Transport contract tests with the same message parser used by the ROS bridge."""
import asyncio
import unittest

from ros_car.bench import Bench
from ros_car.wheels import Odometry, parse_telemetry, twist_counts


class BenchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bench = Bench()
        self.initial = await self.read()
        self.assertTrue(self.initial.stopped)

    async def asyncTearDown(self):
        await self.bench.close()

    async def read(self):
        return parse_telemetry(await asyncio.wait_for(self.bench.recv(), 1.5))

    async def test_watchdog_and_motion_ramp(self):
        await self.bench.send('v 80 80')
        first, second = await self.read(), await self.read()
        self.assertEqual(second.stamp_ms - first.stamp_ms, 200)
        self.assertEqual(first.tgt, (32,) * 4)
        self.assertEqual(first.enc, (8 + 16 + 24 + 32,) * 4)
        self.assertEqual(second.spd, (64,) * 4)
        stopped = await self.read()
        self.assertTrue(stopped.stopped)
        self.assertGreater(stopped.enc[0], second.enc[0])
        self.assertLessEqual(stopped.stamp_ms - second.stamp_ms, 350)
        idle = await self.read()
        self.assertEqual(idle.stamp_ms - stopped.stamp_ms, 1000)
        self.assertEqual(stopped.enc, idle.enc)

    async def test_spin_and_explicit_stop(self):
        odom = Odometry()
        odom.feed(self.initial)
        left, right = twist_counts(0, .3)
        await self.bench.send(f'v {left} {right}')
        sample = await self.read()
        self.assertEqual(sample.spd, (right, left, right, left))
        pose = odom.feed(sample)
        self.assertTrue(pose.valid)
        self.assertGreater(pose.yaw, 0)
        self.assertEqual(pose.v, 0)
        await self.bench.send('s')
        stopped = await self.read()
        self.assertTrue(stopped.stopped)
        self.assertEqual(stopped.stamp_ms - sample.stamp_ms, 200)

    async def test_refresh_and_clamp(self):
        for _ in range(4):
            await self.bench.send('v -100 -100')
            sample = await self.read()
            self.assertTrue(sample.running)
        self.assertEqual(sample.tgt, (-80,) * 4)
        with self.assertRaises(ValueError):
            await self.bench.send('v 5 5\ns')
        self.assertTrue((await self.read()).stopped)

    async def test_pending_read_wakes_on_start_or_close(self):
        waiter = asyncio.create_task(self.read())
        await asyncio.sleep(.01)
        await self.bench.send('v 10 20')
        self.assertEqual((await waiter).spd, (20, 10, 20, 10))
        waiter = asyncio.create_task(self.read())
        await asyncio.sleep(.01)
        await self.bench.close()
        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(waiter, .1)
        with self.assertRaises(ConnectionError):
            await self.bench.send('v 10 10')

    async def test_cancelled_read_can_be_retried(self):
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(self.bench.recv(), .01)
        await self.bench.send('v -10 10')
        self.assertTrue((await self.read()).running)


if __name__ == '__main__':
    unittest.main()
