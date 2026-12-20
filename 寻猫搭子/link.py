"""Find the camera's own NCM interface, never assume en10 is still the camera."""
import ipaddress
import re
import subprocess

def read(*args):
    return subprocess.run(args,capture_output=True,text=True,timeout=3).stdout

def usb():
    tree=read('/usr/sbin/ioreg','-r','-n','maixcam2','-w0')
    if 'maixcam2@' not in tree:
        return '未检测到松果 USB 设备', None
    port=re.search(r'\+-o (en\d+)\s+<class IOEthernetInterface',tree)
    if not port:
        return 'USB 已接入，未出现网卡',None
    iface=port[1]
    info=read('/sbin/ifconfig',iface)
    if 'status: active' not in info:
        return f'USB 已接入 · {iface} 未激活',None
    addr=re.search(r'inet ([0-9.]+) netmask (0x[\da-f]+)',info)
    if addr and ipaddress.ip_address(addr[1]).is_private and not addr[1].startswith("169.254."):
        packet=read('/usr/sbin/ipconfig','getpacket',iface)
        server=re.search(r'server_identifier \(ip\): ([0-9.]+)',packet)
        target=server[1] if server else addr[1].rsplit('.',1)[0]+'.1'
        if target!=addr[1]:
            return f'USB 网卡 {iface} · {addr[1]}',target
    # Ubuntu can bring up usb0 without DHCP. macOS also supports IPv6 over NCM.
    if "inet6 fe80:" in info:
        peers=read('/usr/sbin/ndp','-an').splitlines()
        for line in peers:
            fields=line.split()
            if (len(fields)>3 and fields[2]==iface and fields[0].startswith("fe80:")
                and fields[0].endswith("%"+iface) and fields[0] not in info
                and fields[1]!="(incomplete)"):
                return f'USB 网卡 {iface} · 已激活',fields[0]
        return f'USB 网卡 {iface} · 正在获取设备地址',None
    return f'USB 网卡 {iface} · 等待地址',None
