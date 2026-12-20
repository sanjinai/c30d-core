"""Local operator bridge. Starting ROS never opens the vehicle or starts a task."""
import asyncio
from collections import deque
import json
import math
import signal
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from geometry_msgs.msg import TwistStamped
from nav_msgs.msg import Odometry
from sensor_msgs.msg import JointState
from std_msgs.msg import String, Empty
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from vehicle import VEHICLES
from .bench import Bench
from .bridge import bridge, validate_request, REQUEST, STATUS, STOP
from .control import JOINTS
from .intent import infer
from .session import Session
from .wheels import MM_PER_COUNT, TRACK_MM, CONTROL_MS

LOCAL = "127.0.0.1"
ORIGIN = "http://127.0.0.1:18765"
MPS = MM_PER_COUNT / CONTROL_MS
RADIUS = .024
NAMES = {"forward_cm": "前进{}厘米", "back_cm": "后退{}厘米",
         "left_deg": "左转{}度", "right_deg": "右转{}度"}


class Gateway(Node):
    def __init__(self):
        super().__init__("songguo_gateway")
        self.mode = "waiting"
        self.session = self.output = self.output_at = self.last_sample = None
        self.odom_at = -math.inf
        self.angles = [0.0] * 4
        self.ids = deque(maxlen=512)
        self.stage, self.job, self.deadline = "idle", "", 0.
        self.queued = None
        self.cmd = self.create_publisher(TwistStamped, "/songguo_drive/cmd_vel", 1)
        self.joints = self.create_publisher(JointState, "/songguo/joint_feedback", 1)
        self.report = self.create_publisher(String, STATUS, 1)
        self.requests = self.create_publisher(String, REQUEST, 1)
        self.stops = self.create_publisher(Empty, STOP, 1)
        self.create_subscription(JointState, "/songguo/joint_commands", self._wheels, 1)
        self.create_subscription(Odometry, "/songguo_drive/odom", self._odom, 1)
        self.create_subscription(String, REQUEST, self._deliver, 1)
        self.create_subscription(Empty, STOP, lambda _: self._halt(), 1)

    def _odom(self, msg):
        if math.isfinite(msg.pose.pose.position.x):
            self.odom_at = time.monotonic()

    def active(self):
        return (time.monotonic() - self.odom_at < .25 and self.cmd.get_subscription_count() > 0
                and self.output_at is not None and time.monotonic() - self.output_at < .15)

    def _wheels(self, msg):
        self.output = self.output_at = None
        if len(msg.name) != 4 or set(msg.name) != set(JOINTS) or len(msg.velocity) != 4:
            return
        values = [msg.velocity[msg.name.index(j)] * RADIUS / MPS for j in JOINTS]
        if any(not math.isfinite(v) or abs(v - round(v)) > .001 for v in values):
            return
        r, l, rr, ll = map(round, values)
        if (l, r) == (ll, rr):
            self.output = l, r
            self.output_at = time.monotonic()

    def twist(self, left, right):
        msg = TwistStamped()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = "base_link"
        if not (left or right) or self.active():
            msg.twist.linear.x = (left + right) * MPS / 2
            msg.twist.angular.z = (right - left) * MPS / (TRACK_MM / 1000)
        else:
            self.output_at = None
        self.cmd.publish(msg)

    def feedback(self, sample):
        # Keep joint positions continuous across reconnections. The UI pose
        # has a new origin every time, integrated using actual board stamps.
        previous = self.last_sample
        self.last_sample = sample
        if previous is not None and self.session.pose and self.session.pose.valid:
            for i in range(4):
                self.angles[i] += (sample.enc[i] - previous.enc[i]) * MM_PER_COUNT / 1000 / RADIUS
        msg = JointState()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.name = list(JOINTS)
        msg.position = self.angles[:]
        msg.velocity = [n * MPS / RADIUS for n in sample.spd]
        self.joints.publish(msg)

    def status(self):
        s = self.session
        pose = s and s.pose
        return dict(mode=self.mode, controller=self.active(), ready=bool(s and s.ready and self.active()),
                    stopped=bool(s and s.stopped), requestId=self.job, stage=self.stage,
                    pose=(dict(x=round(pose.x, 4), y=round(pose.y, 4),
                               yaw=round(pose.yaw, 4)) if pose and pose.valid else None))

    def propose(self, raw):
        task = validate_request(raw)
        if not self.session or not self.session.stopped or not self.active():
            raise ValueError("请在工作台连接 ROS 2 并等四轮停稳。")
        if self.stage in ("queued", "pending", "running"):
            raise ValueError("已有动作等待确认或正在执行。")
        if task["id"] in self.ids:
            raise ValueError("重复请求，已拒绝。")
        self.job, self.stage = task["id"], "queued"
        self.ids.append(self.job)
        self.deadline = time.monotonic() + 2
        # Require this process's local MCP admission before surfacing a ROS request.
        self.queued = raw
        self.requests.publish(String(data=raw))

    def _deliver(self, msg):
        if self.stage != "queued" or self.queued != msg.data or not self.session:
            return
        self.queued = None
        if not self.session.stopped or time.monotonic() > self.deadline:
            self.stage = "cancelled"
            return
        steps = validate_request(msg.data)["steps"]
        text = "，再".join(NAMES[k].format(v) for step in steps for k, v in step.items())
        self.stage, self.deadline = "pending", time.monotonic() + 30
        asyncio.create_task(self.notify(self.session, dict(type="proposal", id=self.job, text=text)))

    async def notify(self, session, payload):
        if session is self.session:
            try:
                async with asyncio.timeout(.25):
                    await session.browser.send(json.dumps(payload, ensure_ascii=False))
            except (ConnectionClosed, TimeoutError):
                await session.browser.close()

    def progress(self, obj):
        if not self.job or obj.get("id") != self.job or not self.session:
            return
        stage = obj.get("stage")
        if self.stage == "pending" and stage == "running":
            self.stage = "running"
        elif self.stage == "running" and stage == "completed" and self.session.stopped:
            self.stage = "completed"
        elif self.stage in ("pending", "running") and stage == "cancelled":
            self.stage = "cancelled"

    def emergency(self):
        # Issue the direct stop immediately. ROS also carries the stop event.
        self._halt()
        self.stops.publish(Empty())

    def _halt(self):
        self.queued = None
        if self.stage in ("queued", "pending", "running"):
            self.stage = "cancelled"
        if self.session:
            asyncio.create_task(self.session.stop("收到 ROS 停车请求，已取消剩余动作。"))

    async def browser(self, ws):
        if ws.request.headers.get_all("Host") != ["127.0.0.1:18790"]:
            return await ws.close(1008)
        path = ws.request.path
        if path == "/intent":
            try:
                raw = await asyncio.wait_for(ws.recv(), 1.)
                data = json.loads(raw)
                if isinstance(data, dict):
                    await ws.send(json.dumps(infer(data.get("text"), data.get("has_target") is True)))
            except (ValueError, TimeoutError, ConnectionClosed):
                pass
            return
        host = path.removeprefix("/drive/")
        if path != "/drive/" + host or host not in VEHICLES | {"bench"}:
            return await ws.close(1008)
        if self.mode != "waiting" or not self.active():
            return await ws.close(1013, "busy" if self.mode != "waiting" else "startup")
        self.mode = "bench" if host == "bench" else "esp32"
        self.last_sample = None
        self.stage, self.job, self.queued = "idle", "", None
        try:
            peer = Bench() if self.mode == "bench" else await connect(
                "ws://" + host + "/ws", proxy=None, open_timeout=3, close_timeout=.35,
                compression=None, max_size=2048, max_queue=4, ping_interval=None)
            self.session = Session(ws, peer, self)
            await self.session.run()
        except (ConnectionClosed, OSError, TimeoutError):
            pass
        finally:
            if self.stage in ("queued", "pending", "running"):
                self.stage = "cancelled"
            self.mode, self.session = "waiting", None
            self.last_sample = self.queued = None

    async def spin(self, stop):
        next_status = 0.
        while not stop.is_set():
            rclpy.spin_once(self, timeout_sec=0)
            t = time.monotonic()
            if t >= next_status:
                if self.stage in ("queued", "pending") and t >= self.deadline:
                    self.stage, self.queued = "expired", None
                    if self.session:
                        await self.notify(self.session, {"type": "expired", "id": self.job})
                state = self.status()
                self.report.publish(String(data=json.dumps(state)))
                if self.session:
                    await self.notify(self.session, dict(type="ros", **state))
                next_status = t + .2
            await asyncio.sleep(.002)


async def main():
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    gateway = Gateway()
    control = None
    try:
        config = dict(compression=None, max_size=8192, max_queue=4, close_timeout=.3)
        async with serve(gateway.browser, LOCAL, 18790, origins=[ORIGIN], **config), \
                   serve(lambda ws: bridge(ws, gateway), LOCAL, 18791, **config):
            control = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "ros_car.control", start_new_session=True)
            workers = [asyncio.create_task(gateway.spin(stop)), asyncio.create_task(control.wait())]
            try:
                print("松果 ROS 2 已启动，等待工作台选择连接。", flush=True)
                done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                if not stop.is_set():
                    raise RuntimeError("控制器退出，已停止服务")
            finally:
                stop.set()
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
    finally:
        if control and control.returncode is None:
            control.terminate()
            await control.wait()
        gateway.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
