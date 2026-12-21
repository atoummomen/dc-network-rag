"""One ICMP echo with the DF bit forced, like `ping -M do -c 1 -s SIZE DST` (busybox has no -M).

Runs in a sidecar container that shares web1's network namespace. Prints one line; exit 0 on reply.
Usage: python - DST SIZE
"""

import os
import socket
import struct
import sys

IP_MTU_DISCOVER, IP_PMTUDISC_DO = 10, 2  # linux/in.h; not exported by the socket module

dst, size = sys.argv[1], int(sys.argv[2])
ident = os.getpid() & 0xFFFF
body = struct.pack("!HH", ident, 1) + bytes(size)
if len(body) % 2:
    body += b"\0"
total = 0x0800 + sum(struct.unpack(f"!{len(body) // 2}H", body))
while total >> 16:
    total = (total & 0xFFFF) + (total >> 16)
packet = struct.pack("!BBHHH", 8, 0, ~total & 0xFFFF, ident, 1) + bytes(size)

sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
sock.setsockopt(socket.IPPROTO_IP, IP_MTU_DISCOVER, IP_PMTUDISC_DO)
sock.settimeout(2)
sock.connect((dst, 0))
try:
    sock.send(packet)
    while True:
        reply = sock.recv(65535)[20:]
        if reply[0] == 0 and struct.unpack("!H", reply[4:6])[0] == ident:
            break
except OSError as err:  # EMSGSIZE when the path MTU is too small, or a timeout
    print(f"ping -M do -s {size} {dst}: FAIL ({err})")
    sys.exit(1)
print(f"ping -M do -s {size} {dst}: OK")
