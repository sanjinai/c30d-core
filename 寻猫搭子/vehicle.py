"""Use the same explicit ESP32 allowlist for the UI, its CSP and the ROS gateway."""
import ipaddress
import os
from pathlib import Path

PRIVATE_NETWORKS = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def private_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in PRIVATE_NETWORKS):
        raise ValueError("需要私有局域网 IPv4 地址")
    return ip


VEHICLES = {'192.168.4.1', 'c30d-car.local'}
HOST = os.environ.get('C30D_HOST', '').strip()
if HOST:
    HOST = str(private_ip(HOST))
    VEHICLES.add(HOST)


def drive_page():
    page = Path(__file__).with_name('drive.html').read_text()
    if not HOST:
        return page
    if HOST == '192.168.4.1':
        page = page.replace('value="192.168.4.1"', 'value="192.168.4.1" selected')
        return page.replace('href="http://c30d-car.local/"', f'href="http://{HOST}/"')
    page = page.replace('ws://c30d-car.local/ws;', f'ws://c30d-car.local/ws ws://{HOST}/ws;')
    option = '<option value="c30d-car.local">'
    page = page.replace(option, f'<option value="{HOST}">手机热点 · {HOST}</option>\n' + option)
    return page.replace('href="http://c30d-car.local/"', f'href="http://{HOST}/"')
