"""Camera scheduling with a synthetic clock and fake JPEGs. No device I/O."""
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import desk


class PreviewPacing(unittest.TestCase):
    jpeg = b'\xff\xd8test\xff\xd9'
    meta = '[640,480,0,[],1,"preview"]'

    def setUp(self):
        self.now = 100.
        self.hub = desk.Latest()
        ready = threading.Event()
        ready.set()
        overrides = patch.multiple(
            desk, ready=ready, status={'via': 'Wi-Fi'},
            time=SimpleNamespace(monotonic=lambda: self.now))
        overrides.start()
        self.addCleanup(overrides.stop)

    def advance(self, seconds):
        self.now += seconds

    def preview(self, motion=True):
        # Serve the blocking browser request from the simulated camera thread.
        def deliver(timeout):
            self.ack = self.hub.next_frame()
            self.advance(.02)
            self.hub.publish((self.meta, self.jpeg))

        previous = self.hub.index
        with patch.object(self.hub.changed, 'wait', deliver):
            result = self.hub.request(previous, motion=motion)
        self.assertEqual(result[0], previous+1)

    def test_wifi_ack_pacing_and_no_idle_fallback_to_full_rate(self):
        self.preview()
        self.assertEqual(self.ack, b'P')
        self.advance(.18)
        self.hub.last_request = self.now
        with patch.object(self.hub.changed, 'wait', self.advance):
            self.assertEqual(self.hub.next_frame(), b'P')
            self.assertAlmostEqual(self.now-100., 1/3.5)
            self.hub.publish((self.meta, self.jpeg))
            self.assertIsNone(self.hub.next_frame())
        self.assertFalse(self.hub.diagnostics()['light_preview'])
        self.assertEqual(self.hub.diagnostics()['light_requests'], 2)

    def test_detection_interrupts_light_deadline_and_is_not_duplicated(self):
        self.preview()
        self.hub.last_request = self.now

        def request_detection(timeout):
            self.advance(.01)
            self.hub.detect_after = self.hub.index

        with patch.object(self.hub.changed, 'wait', request_detection):
            self.assertEqual(self.hub.next_frame(), b'D')
        self.assertLess(self.now, self.hub.next_preview)
        self.assertEqual(self.hub.next_frame(pending=True), b'+')
        self.hub.publish(('[640,480,20,[],1,"yolo"]', self.jpeg))
        self.assertIsNone(self.hub.detect_after)

    def test_normal_preview_and_usb_keep_full_rate(self):
        for via, motion in [('Wi-Fi', False), ('USB', True)]:
            desk.status['via'] = via
            self.preview(motion)
            self.assertEqual(self.ack, b'+')
            self.assertEqual(self.hub.next_frame(), b'+')
            self.assertFalse(self.hub.diagnostics()['light_preview'])
        self.assertEqual(self.hub.light_requests, 0)

    def test_second_viewer_does_not_cancel_driver_priority(self):
        self.preview()
        self.advance(.30)
        self.preview(motion=False)
        self.assertEqual(self.ack, b'P')
        self.advance(1.1)
        self.preview(motion=False)
        self.assertEqual(self.ack, b'+')

    def test_one_shot_detection_does_not_leave_preview_running(self):
        self.preview()
        def detect(timeout):
            self.assertEqual(self.hub.next_frame(), b'D')
            self.advance(.02)
            self.hub.publish(('[640,480,20,[],1,"yolo"]', self.jpeg))

        with patch.object(self.hub.changed, 'wait', detect):
            self.assertEqual(self.hub.request(1, detect=True)[0], 2)
        with patch.object(self.hub.changed, 'wait', self.advance):
            self.assertIsNone(self.hub.next_frame())

    def test_snapshot_transport_and_status(self):
        self.hub.motion = True
        self.hub.last_request = self.now
        times = []
        conn = Mock()
        conn.request.side_effect = lambda *args: times.append(self.now)
        response = conn.getresponse.return_value
        response.read.return_value = self.jpeg
        response.getheader.return_value = self.meta
        response.status = 200

        def wake(timeout):
            if len(times) < 3 and timeout > .5:
                self.advance(.1)
                self.hub.last_request = self.now
            else:
                self.advance(timeout)

        with patch.object(desk, 'HTTPConnection', return_value=conn), \
             patch.object(self.hub.changed, 'wait', wake):
            self.hub.snapshots()
        self.assertEqual(len(times), 3)
        self.assertAlmostEqual(times[-1]-times[0], 2/3.5)
        conn.close.assert_called_once()
        self.preview()
        handler = Mock(path='/status', headers={'Host': '127.0.0.1:18765'})
        with patch.object(desk, 'hub', self.hub):
            desk.Web.do_GET(handler)
        report = json.loads(handler.wfile.write.call_args[0][0])
        self.assertTrue(report['light_preview'])
        self.assertEqual(report['light_fps_limit'], 3.5)
        self.assertEqual(report['frames'], 4)
        self.assertEqual(report['jpeg_bytes'], 4*len(self.jpeg))
        self.assertEqual(report['light_requests'], 4)


if __name__ == '__main__':
    unittest.main()
