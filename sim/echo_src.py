"""Print the source address of the first ICMP echo-request with SIZE data bytes seen here.

Runs in a sidecar container that shares inet1's network namespace (needs NET_RAW only).
Usage: python - SIZE
"""

import socket
import sys

size = int(sys.argv[1])
sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
sock.settimeout(5)
try:
    while True:
        packet, addr = sock.recvfrom(65535)
        if packet[20] == 8 and len(packet) == 20 + 8 + size:
            break
except OSError as err:
    print(f"echo-request source: none ({err})")
    sys.exit(1)
print(f"echo-request source: {addr[0]}")
