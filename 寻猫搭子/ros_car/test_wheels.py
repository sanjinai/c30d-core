"""Offline protocol and kinematic checks. No device, ROS or network required."""
import math
import unittest

from ros_car.wheels import Odometry, parse_telemetry, twist_counts


STOP = 't T 1000 STOP tgt=0,0,0,0 spd=0,0,0,0 pwm=0,0,0,0 enc=0,0,0,0'
RUN = 't T 1200 RUN tgt=10,-10,10,-10 spd=8,-9,7,-8 pwm=301,-300,300,-301 enc=32,-36,28,-32'


def report(ms, enc, state='RUN'):
    values = (enc,) * 4 if isinstance(enc, int) else enc
    return parse_telemetry(
        f't T {ms} {state} tgt=0,0,0,0 spd=0,0,0,0 pwm=0,0,0,0 enc='
        + ','.join(map(str, values)))


class TelemetryTests(unittest.TestCase):
    def test_websocket_and_uart(self):
        data = parse_telemetry(RUN)
        self.assertEqual(data, parse_telemetry(RUN[2:] + '\r\n'))
        self.assertTrue(data.running)
        self.assertFalse(data.stopped)
        self.assertEqual(data.stamp_ms, 1200)
        self.assertEqual(data.tgt, (10, -10, 10, -10))
        self.assertEqual(data.spd, (8, -9, 7, -8))
        self.assertEqual(data.pwm, (301, -300, 300, -301))
        self.assertEqual(data.enc, (32, -36, 28, -32))

    def test_stopped_requires_quiet_wheels_and_no_effort(self):
        self.assertTrue(parse_telemetry(STOP).stopped)
        self.assertTrue(report(5000, -45000, 'STOP').stopped)
        self.assertFalse(report(6000, 0).stopped)
        for field in ('tgt', 'spd', 'pwm'):
            coasting = parse_telemetry(STOP.replace(field + '=0', field + '=-1'))
            self.assertFalse(coasting.running)
            self.assertFalse(coasting.stopped)

    def test_only_whole_valid_frames(self):
        for bad in (None, b't T', 't ', STOP + '\nv 10 10', STOP + ',0', STOP[:-2],
                    RUN.replace('RUN', 'IDLE'), RUN.replace('1200', '4294967296'),
                    RUN.replace('spd=8', 'spd=NaN'), RUN.replace('spd=8', 'spd=32769'),
                    RUN.replace('tgt=10', 'tgt=-121'), RUN.replace('pwm=301', 'pwm=1041'),
                    RUN.replace('enc=32', 'enc=-2147483649')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_telemetry(bad)


class TwistTests(unittest.TestCase):
    def test_units_and_positive_ros_yaw(self):
        self.assertEqual(twist_counts(0, 0), (0, 0))
        self.assertEqual(twist_counts(.1488, 0), (80, 80))
        self.assertEqual(twist_counts(-.0186, 0), (-10, -10))
        self.assertEqual(twist_counts(0, 1, mm_per_count=1, track_mm=200), (-5, 5))

    def test_preserve_curvature_under_saturation(self):
        self.assertEqual(twist_counts(.3, 1, 12, 1, 200), (6, 12))
        self.assertEqual(twist_counts(.3, -1, 12, 1, 200), (12, 6))
        self.assertEqual(twist_counts(-.3, -1, 12, 1, 200), (-6, -12))
        self.assertEqual(twist_counts(0, 10), (-80, 80))

    def test_invalid_arguments(self):
        for arg in (None, False, '1', float('nan'), math.inf, -math.inf, 10**500):
            with self.assertRaises(ValueError):
                twist_counts(arg, 0)
            with self.assertRaises(ValueError):
                twist_counts(0, arg)
        for limit in (True, 0, -1, 4.3, 81):
            with self.assertRaises(ValueError):
                twist_counts(1, 0, limit)
        for arg in (0, -1, float('nan'), math.inf):
            for kwargs in ({'mm_per_count': arg}, {'track_mm': arg}):
                with self.assertRaises(ValueError):
                    twist_counts(0, 1, **kwargs)
                with self.assertRaises(ValueError):
                    Odometry(**kwargs)


class OdometryTests(unittest.TestCase):
    def test_straight_and_reverse_from_cumulative_totals(self):
        odom = Odometry()
        self.assertFalse(odom.feed(report(0, 50)).valid)
        pose = odom.feed(report(200, (71, 70, 69, 70)))
        self.assertTrue(pose.valid)
        self.assertAlmostEqual(pose.x, .00186)
        self.assertAlmostEqual(pose.v, .0093)
        self.assertAlmostEqual(pose.y, 0)
        self.assertAlmostEqual(pose.yaw, 0)
        pose = odom.feed(report(400, 50))
        self.assertAlmostEqual(pose.x, 0)
        self.assertAlmostEqual(pose.v, -.0093)
        odom.reset()
        self.assertFalse(odom.feed(report(200, 1500)).valid)

    def test_in_place_turn_and_arc(self):
        odom = Odometry(mm_per_count=1, track_mm=200)
        odom.feed(report(0, 0))
        turn = odom.feed(report(200, (50, -50, 50, -50)))
        self.assertEqual((turn.x, turn.y, turn.v), (0, 0, 0))
        self.assertAlmostEqual(turn.yaw, .5)
        self.assertAlmostEqual(turn.w, 2.5)
        arc = odom.feed(report(400, (150, -50, 150, -50)))
        self.assertAlmostEqual(arc.yaw, 1.)
        self.assertAlmostEqual(arc.x, .1 * (math.sin(1) - math.sin(.5)))
        self.assertAlmostEqual(arc.y, .1 * (math.cos(.5) - math.cos(1)))

    def test_old_or_repeated_sample_does_not_replace_anchor(self):
        odom = Odometry()
        odom.feed(report(100, 210))
        prior = odom.feed(report(300, 230))
        for stale in (report(300, 99000), report(50, 0)):
            pose = odom.feed(stale)
            self.assertFalse(pose.valid)
            self.assertEqual((pose.x, pose.v, pose.w), (prior.x, 0, 0))
        self.assertAlmostEqual(odom.feed(report(500, 250)).x, .00372)

    def test_idle_and_running_cadence(self):
        odom = Odometry()
        odom.feed(report(0, 0, 'STOP'))
        self.assertTrue(odom.feed(report(1000, 0, 'STOP')).valid)
        self.assertTrue(odom.feed(report(2000, 30)).valid)
        self.assertFalse(odom.feed(report(3000, 100)).valid)
        pose = odom.feed(report(3200, 150))
        self.assertAlmostEqual(pose.x, .000093 * (30 + 50))
        self.assertTrue(odom.feed(report(4000, 151, 'STOP')).valid)
        self.assertFalse(odom.feed(report(6000, 151, 'STOP')).valid)

    def test_jump_on_one_wheel_never_adds_distance(self):
        odom = Odometry()
        odom.feed(report(0, 0))
        prior = odom.feed(report(200, 40))
        bad = odom.feed(report(400, (41, 40, 39, 999999)))
        self.assertFalse(bad.valid)
        self.assertEqual(bad.x, prior.x)
        self.assertFalse(odom.feed(report(600, 80)).valid)
        next_pose = odom.feed(report(800, 120))
        self.assertTrue(next_pose.valid)
        self.assertAlmostEqual(next_pose.x, prior.x + .000093 * 40)


if __name__ == '__main__':
    unittest.main()
