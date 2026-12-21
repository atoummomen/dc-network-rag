"""UDP receiver for the probe flows, run inside api1 with python3.

Each line it logs is: <receive time> src=<UDP source port> <payload>. The source port is the
flow identity, so the collector can tell flows apart even though all of them use one destination.
"""

import socket
import time

PORT = 9999
LOG = "/tmp/p1b1-rx.log"

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(("0.0.0.0", PORT))
with open(LOG, "a", buffering=1) as log:
    while True:
        data, addr = sock.recvfrom(256)
        log.write(f"{time.time():.6f} src={addr[1]} {data.decode().strip()}\n")
