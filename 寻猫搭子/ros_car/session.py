"""Single browser lease. Only a fresh, matching ROS wheel output may reach the peer."""
import asyncio
from contextlib import suppress
import json
import re
import time

from ros_car.wheels import ESP_LIMIT, Odometry, parse_telemetry


LEASE = .250
ROS_TIMEOUT = .150
MOTION_TIMEOUT = .600
IDLE_TIMEOUT = 1.600
COMMAND = re.compile(r"v (-?[0-9]{1,2}) (-?[0-9]{1,2})")


class Session:
    """All methods, including stop(), run on the gateway asyncio loop."""

    def __init__(self, browser, peer, gateway):
        self.browser, self.peer, self.gateway = browser, peer, gateway
        self.pose = None
        self._odom = Odometry()
        self._sample = None
        self._feedback_at = float("-inf")
        self._verified = False
        self._waiting_stop = False
        self._command = None
        self._pending = None
        self._driving = asyncio.Event()
        self._renewed = self._started = self._requested = 0.
        self._closed = False

    def _fresh(self, now):
        if self._command is not None:
            return now - max(self._feedback_at, self._started) < MOTION_TIMEOUT
        return now - self._feedback_at < IDLE_TIMEOUT

    @property
    def ready(self):
        stamp = self.gateway.output_at
        now = time.monotonic()
        return (not self._closed and self._verified and self._fresh(now)
                and self.gateway.output is not None
                and stamp is not None and 0 <= now - stamp < ROS_TIMEOUT)

    @property
    def stopped(self):
        return (self.ready and self._command is None and not self._waiting_stop
                and self._sample.stopped)

    async def stop(self, reason=""):
        # Invalidate the request before any await, even when ROS is unavailable.
        if self._command is not None:
            self._waiting_stop = True
            if reason:
                # An aborted motion cannot restart on a single queued STOP.
                self._sample = None
                self._verified = False
        self._command = self._pending = None
        self._driving.clear()
        try:
            async with asyncio.timeout(.1):
                await self.peer.send("s")
        finally:
            self.gateway.twist(0, 0)
        if reason:
            await self.browser.send(json.dumps({"type": "abort", "message": reason},
                                               ensure_ascii=False))

    async def _invalid_feedback(self, reason):
        # Hold the last pose and re-baseline both the local and ROS odometers.
        # No encoder delta spanning the gap may be published as fresh travel.
        previous, self._odom = self._odom, Odometry()
        self._odom.x, self._odom.y, self._odom.yaw = previous.x, previous.y, previous.yaw
        self._sample = self.pose = None
        self._verified = False
        await self.stop(reason)

    async def _feedback(self):
        while True:
            raw = await self.peer.recv()
            try:
                sample = parse_telemetry(raw)
            except ValueError:
                await self._invalid_feedback("底盘回传格式异常，已请求停车。")
                continue
            now = time.monotonic()
            previous = self._sample
            if previous and not self._fresh(now):
                await self._invalid_feedback("底盘回传超时，已取消动作。")
                continue
            self.pose = self._odom.feed(sample)
            if previous and not self.pose.valid:
                await self._invalid_feedback("底盘回传不连续，已取消动作。")
                continue
            self._sample, self._feedback_at = sample, now
            if sample.stopped:
                if previous and previous.stopped and self.pose.valid:
                    self._verified = True
                self._waiting_stop = False
            self.gateway.feedback(sample)
            if self._command is not None and not sample.running:
                await self.stop("行驶中收到底盘停车信号，已取消动作。")
            elif self._command is None and sample.running:
                # An in-flight RUN can arrive just after the user released a key.
                await self.stop("" if self._waiting_stop else "检测到未授权的移动，已请求停车。")
            await self.browser.send(raw)

    async def _input(self):
        while True:
            raw = await self.browser.recv()
            if raw == "s":
                await self.stop()
                continue
            if isinstance(raw, str) and raw.startswith("{") and len(raw) <= 8192:
                try:
                    obj = json.loads(raw)
                    if obj.get("type") == "progress":
                        self.gateway.progress(obj)
                        continue  # a progress message never renews the drive lease
                except (ValueError, RecursionError):
                    pass
            match = COMMAND.fullmatch(raw) if isinstance(raw, str) else None
            command = tuple(map(int, match.groups())) if match else None
            if not command or max(map(abs, command)) > ESP_LIMIT:
                await self.stop("指令无效或轮速超过上限，已取消动作。")
                continue
            now = time.monotonic()
            if command == (0, 0):
                await self.stop()
                continue
            if self._command is None:
                if not self.stopped:
                    await self.stop("等待底盘连续停车回传和 ROS 控制器就绪。")
                    continue
                self._started = now
            elif not self.ready or now - self._renewed >= LEASE:
                await self.stop("控制信号超时，已取消动作。")
                continue
            if self._pending is None or self._command != command:
                self._requested = now
            if self._pending is None:
                self._pending = now
            self._command, self._renewed = command, now
            self.gateway.twist(*command)
            self._driving.set()

    async def _control(self):
        while True:
            await self._driving.wait()
            await asyncio.sleep(.005)
            command = self._command
            if command is None:
                continue
            now = time.monotonic()
            if now - self._renewed >= LEASE or not self.ready:
                await self.stop("控制指令、ROS 或底盘回传超时，已请求停车。")
                continue
            if self._pending is None:
                if self.gateway.output != command:
                    await self.stop("ROS 轮速输出与指令不一致，已取消动作。")
                continue
            if now - self._pending >= ROS_TIMEOUT:
                await self.stop("未及时收到匹配的 ROS 轮速，已取消动作。")
                continue
            if self.gateway.output_at >= self._requested and self.gateway.output == command:
                self._pending = None
                async with asyncio.timeout(.08):
                    await self.peer.send("v %d %d" % command)

    async def run(self):
        workers = []
        try:
            await self.stop()
            workers = [asyncio.create_task(loop()) for loop in
                       (self._feedback, self._input, self._control)]
            done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            self._closed = True
            for worker in workers:
                worker.cancel()
            with suppress(Exception):
                await self.stop()
            await asyncio.gather(*workers, return_exceptions=True)
            await self.peer.close()
