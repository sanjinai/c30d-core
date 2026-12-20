"""Offline ESP32/C30D text-transport substitute. No sockets or device access."""
import asyncio
import re
import time

from ros_car.wheels import CONTROL_MS, ESP_LIMIT


class Bench:
    """Single-reader, latest-frame transport with an ideal wheel model.

    Only elapsed monotonic time advances the simulation. send/recv account for
    intervening 50 ms ticks, so cancellation requires no worker cleanup. Wheel
    speed follows the ramped target exactly. PWM is an illustrative nonzero
    effort signal, unsuitable for predicting real motor power or stopping distance.
    """

    def __init__(self):
        self._origin = time.monotonic_ns()
        self._ms = 0
        self._wake = asyncio.Event()
        self._closed = False
        self._running = False
        self._deadline = 0
        self._command = (0, 0, 0, 0)
        self._target = [0] * 4
        self._enc = [0] * 4
        self._publish()  # the bridge may already have a cached STOP frame

    def _publish(self):
        fields = ",".join(map(str, self._target))
        enc = ",".join(map(str, self._enc))
        pwm = ",".join(str(n * 10) for n in self._target)
        state = "RUN" if self._running else "STOP"
        self._pending = (f"t T {self._ms} {state} tgt={fields} spd={fields} "
                         f"pwm={pwm} enc={enc}")
        self._next = self._ms + (200 if self._running else 1000)

    def _brake(self):
        if self._running:
            self._running = False
            self._command = (0, 0, 0, 0)
            self._target = [0] * 4
            self._pending = None
            self._next = self._ms + 200
            self._wake.set()

    def _advance(self):
        if self._closed:
            raise ConnectionError("Bench closed")
        now = (time.monotonic_ns() - self._origin) // 1_000_000
        while self._ms + CONTROL_MS <= now:
            self._ms += CONTROL_MS
            if self._running:
                if self._ms >= self._deadline:
                    self._brake()
                else:
                    for i, requested in enumerate(self._command):
                        delta = requested - self._target[i]
                        self._target[i] += min(8, max(-8, delta))
                        self._enc[i] += self._target[i]
            if self._ms >= self._next:
                self._publish()
        return now

    async def send(self, message: str):
        now = self._advance()
        if message == "s":
            self._brake()
            return
        match = (re.fullmatch(r"v (-?[0-9]{1,10}) (-?[0-9]{1,10})", message)
                 if isinstance(message, str) else None)
        if not match:
            self._brake()
            raise ValueError("Expected 'v <left> <right>' or 's'")
        left, right = (max(-ESP_LIMIT, min(ESP_LIMIT, int(v))) for v in match.groups())
        self._command = (right, left, right, left)
        self._deadline = now + 500
        if not self._running:
            self._running = True
            self._pending = None
            self._next = self._ms + 200
            self._wake.set()

    async def recv(self) -> str:
        while True:
            now = self._advance()
            if self._pending is not None:
                message, self._pending = self._pending, None
                return message
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), (self._next - now) / 1000)
            except asyncio.TimeoutError:
                pass  # advance to the report boundary on the next iteration

    async def close(self):
        self._brake()
        self._closed = True
        self._wake.set()
