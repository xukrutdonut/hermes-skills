#!/usr/bin/env python3
# Raw-socket DHCPDISCOVER: prints every DHCP server that answers on the LAN.
# Usage: ssh host 'sudo -n python3 -' < scripts/dhcpdiscover.py   (interface eth0)
import socket, struct, random, time, sys

iface = "eth0"
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0800))
s.bind((iface, 0))
s.settimeout(1.0)

xid = random.randint(1, 0xffffffff)
mac = bytes.fromhex("02" + "".join(f"{random.randint(0,255):02x}" for _ in range(5)))
pkt = struct.pack("!BBBBIHH4s4s4s4s", 1, 1, 6, 0, xid, 0, 0x8000, b"", b"", b"", b"")
pkt += mac + b"\x00" * 10
pkt += b"\x00" * 64 + b"\x00" * 128
pkt += struct.pack("!I", 0x63825363)
opts = b"\x35\x01\x01"
opts += b"\x37\x0c" + bytes([1,3,6,12,15,28,42,51,54,58,59,61])
opts += b"\x3d\x07\x01" + mac
opts += b"\xff"
pkt += opts + b"\x00" * (300 - len(pkt) - len(opts)) if len(pkt)+len(opts) < 300 else b""

eth = b"\xff"*6 + mac + struct.pack("!H", 0x0800)
udp = struct.pack("!HHHH", 68, 67, 8 + len(pkt), 0)

def csum(b):
    if len(b) % 2: b += b"\x00"
    s = sum(struct.unpack("!%dH" % (len(b)//2), b))
    while s >> 16: s = (s & 0xffff) + (s >> 16)
    return (~s) & 0xffff

ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp) + len(pkt), 0, 0, 64, 17, 0,
                 socket.inet_aton("0.0.0.0"), socket.inet_aton("255.255.255.255"))
ip = ip[:10] + struct.pack("!H", csum(ip)) + ip[12:]
s.send(eth + ip + udp + pkt)

servers = {}
end = time.time() + 6
while time.time() < end:
    try:
        data = s.recv(2048)
    except socket.timeout:
        continue
    if len(data) < 42 or data[12:14] != b"\x08\x00" or data[23] != 17:
        continue
    ihl = (data[14] & 0x0f) * 4
    if socket.inet_ntoa(data[14+16:14+20]) != "255.255.255.255":
        continue
    udp_off = 14 + ihl
    sport, dport = struct.unpack("!HH", data[udp_off:udp_off+4])
    if dport != 68 or sport != 67:
        continue
    dhcp = data[udp_off+8:]
    if dhcp[:3] != b"\x02\x01\x06" or struct.unpack("!I", dhcp[4:8])[0] != xid:
        continue
    if dhcp[28:34] != mac:
        continue
    o = dhcp[240:]; i = 0; od = {}
    while i < len(o) and o[i] != 255:
        if o[i] == 0: i += 1; continue
        if i+1 >= len(o): break
        ln = o[i+1]; od[o[i]] = o[i+2:i+2+ln]; i += 2 + ln
    sid = socket.inet_ntoa(od[54]) if 54 in od else socket.inet_ntoa(data[14+12:14+16])
    servers[sid] = dict(offer=socket.inet_ntoa(dhcp[16:20]),
        router=socket.inet_ntoa(od[3][:4]) if 3 in od else "?",
        dns=[socket.inet_ntoa(od[6][j:j+4]) for j in range(0, len(od.get(6, b"")), 4)])

print("DHCP servers que respondieron:", len(servers))
for sid, v in servers.items():
    print(f"  server-id={sid} offer={v['offer']} router={v['router']} dns={','.join(v['dns'])}")
