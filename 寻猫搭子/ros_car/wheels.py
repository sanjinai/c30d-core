"""C30D drive v1.4 wheel units and odometry. No ROS or transport dependency.

The STM32 normalises encoder polarity before sending A, B, C, D (right rear,
left rear, right front, left front). ROS coordinates are x forward, y left,
positive yaw counterclockwise. Distances and effective track need calibration.
"""
from dataclasses import dataclass
import math
import re
from typing import Tuple

CONTROL_MS = 50
ESP_LIMIT = 80
MM_PER_COUNT = 0.093
TRACK_MM = 175
Quad = Tuple[int, int, int, int]


@dataclass(frozen=True)
class Telemetry:
    stamp_ms: int
    running: bool
    tgt: Quad
    spd: Quad
    pwm: Quad
    enc: Quad

    @property
    def stopped(self) -> bool:
        # STOP can precede the last nonzero speed sample during braking.
        return not self.running and not any(self.tgt + self.spd + self.pwm)


_QUAD = r"(-?[0-9]{1,10}(?:,-?[0-9]{1,10}){3})"
_REPORT = re.compile(
    r"(?:t[ \t]+)?T[ \t]+([0-9]{1,10})[ \t]+(RUN|STOP)"
    rf"[ \t]+tgt={_QUAD}[ \t]+spd={_QUAD}[ \t]+pwm={_QUAD}[ \t]+enc={_QUAD}"
)


def parse_telemetry(line: str) -> Telemetry:
    """Decode one WebSocket 't T ...' or bare serial 'T ...' report."""
    if not isinstance(line, str) or len(line) > 256:
        raise ValueError("Expected a single C30D text report")
    m = _REPORT.fullmatch(line.strip(" \t\r\n"))
    if not m or int(m[1]) >= 2**32:
        raise ValueError("Invalid C30D telemetry")
    tgt, spd, pwm, enc = (tuple(map(int, field.split(","))) for field in m.groups()[2:])
    # The drive firmware allows a larger setpoint than its ESP32 gateway.
    if (max(map(abs, tgt)) > 120 or max(map(abs, pwm)) > 1040
            or max(map(abs, spd)) > 32768 or any(not -2**31 <= n < 2**31 for n in enc)):
        raise ValueError("C30D field out of range")
    return Telemetry(int(m[1]), m[2] == "RUN", tgt, spd, pwm, enc)


def _finite(*values):
    try:
        if all(type(v) in (int, float) and math.isfinite(v) for v in values):
            return
    except OverflowError:
        pass
    raise ValueError("Expected finite numbers")


def _geometry(mm_per_count, track_mm):
    _finite(mm_per_count, track_mm)
    scale, track = mm_per_count / 1000, track_mm / 1000
    if scale <= 0 or track <= 0:
        raise ValueError("Wheel calibration must be positive")
    return scale, track


def twist_counts(v, w, limit=ESP_LIMIT, mm_per_count=MM_PER_COUNT, track_mm=TRACK_MM):
    """Convert m/s and rad/s to (left, right) counts per 50 ms.

    Scale both setpoints together before rounding to preserve curvature.
    The caller must send the explicit stop command for a zero result.
    """
    _finite(v, w)
    if type(limit) is not int or not 1 <= limit <= ESP_LIMIT:
        raise ValueError("Expected an integer speed limit from 1 to 80")
    scale, track = _geometry(mm_per_count, track_mm)
    turn = w * (track / 2)
    unit = (CONTROL_MS / 1000) / scale
    left, right = (v - turn) * unit, (v + turn) * unit
    _finite(left, right)
    divisor = max(1., abs(left) / limit, abs(right) / limit)
    return round(left / divisor), round(right / divisor)


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    yaw: float
    v: float
    w: float
    valid: bool


class Odometry:
    """Integrate cumulative wheel deltas using the board clock only.

    The bridge must check local arrival age separately and reset on reconnect
    or board reboot. An invalid estimate holds position with zero reported
    twist. It is never evidence that the vehicle actually stopped.
    """

    def __init__(self, mm_per_count=MM_PER_COUNT, track_mm=TRACK_MM):
        self._scale, self._track = _geometry(mm_per_count, track_mm)
        self.reset()

    def reset(self):
        self._previous = None
        self.x = self.y = self.yaw = 0.

    def feed(self, sample: Telemetry) -> Pose:
        previous = self._previous
        held = Pose(self.x, self.y, self.yaw, 0., 0., False)
        if previous and sample.stamp_ms <= previous.stamp_ms:
            return held
        self._previous = sample
        if previous is None:
            return held
        elapsed = sample.stamp_ms - previous.stamp_ms
        # RUN reports arrive every 200 ms. A transition into or out of
        # 1 Hz STOP telemetry can legitimately span a much longer interval.
        if elapsed > (600 if previous.running and sample.running else 1600):
            return held
        dt = elapsed / 1000
        ds = [(a - b) * self._scale for a, b in zip(sample.enc, previous.enc)]
        # Use the same 1 m/s + 25 mm discontinuity envelope as the field UI.
        if any(abs(d) > dt * 1.0 + 0.025 for d in ds):
            self._previous = None  # do not integrate a return from a corrupt spike
            return held
        left, right = (ds[1] + ds[3]) / 2, (ds[0] + ds[2]) / 2
        travel, angle = (right + left) / 2, (right - left) / self._track
        half = angle / 2
        # Exact constant-curvature arc. Never integrate the latest spd field
        # over an entire reporting interval or extrapolate beyond this frame.
        chord = travel * (math.sin(half) / half if half else 1.)
        self.x += chord * math.cos(self.yaw + half)
        self.y += chord * math.sin(self.yaw + half)
        self.yaw += angle
        return Pose(self.x, self.y, self.yaw, travel / dt, angle / dt, True)
