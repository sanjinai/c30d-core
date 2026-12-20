"""Configuration and SSH checks with no network, camera or hardware access."""
import unittest
from unittest.mock import patch

import desk
import mobile_desk
import vehicle


class LocalSettings(unittest.TestCase):
    def test_host_allowlist(self):
        for invalid in ('localhost', '127.0.0.1', '1.1.1.1', '0.0.0.0',
                        '192.168.4.1:80', '192.168.4.1" onload="x'):
            with self.assertRaises(ValueError):
                vehicle.private_ip(invalid)
        host = str(vehicle.private_ip('10.0.0.1'))
        with patch.object(vehicle, 'HOST', host):
            page = vehicle.drive_page()
            self.assertIn(f'ws://{host}/ws;', page)
            self.assertIn(f'href="http://{host}/"', page)
            self.assertIn(f'<option value="{host}">', page)
            mobile = mobile_desk.mobile_page('phone').decode()
            self.assertIn(f'ws://{host}/ws;', mobile)
            self.assertNotIn('ws://127.0.0.1:18790 ', mobile)

    def test_patrol_requires_paired_cam(self):
        for invalid in ('xx', '00:' * 5 + '00', '01:' * 5 + '01', '02:' * 5 + '01;id'):
            with self.assertRaises(ValueError):
                desk.camera_mac(invalid)
        with patch.object(desk, 'CAM_MAC', ''), patch.object(desk, 'status', {}), \
             patch.object(desk, 'read') as read:
            self.assertIsNone(desk.patrol_board(''))
            read.assert_not_called()

    def test_patrol_probe_checks_host_key_and_mac_before_launch(self):
        mac = desk.camera_mac('02:' + 'AB:' * 4 + '01')
        with patch.object(desk, 'CAM_MAC', mac), patch.object(desk, 'status', {}), \
             patch.object(desk.sys, 'argv', ['desk.py', '--patrol']), \
             patch.object(desk.subprocess, 'run') as probe, \
             patch.object(desk.subprocess, 'Popen') as launch:
            probe.return_value.returncode = 1
            desk.connect('test-camera')
            args = probe.call_args.args[0]
            self.assertIn('StrictHostKeyChecking=yes', args)
            self.assertIn('HostKeyAlias=songguo-cam', args)
            self.assertIn(f'= {mac} || exit 1', args[-1])
            launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
