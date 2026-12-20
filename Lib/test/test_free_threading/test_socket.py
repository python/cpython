import socket
import unittest

from test.support import threading_helper
from test.support.threading_helper import run_concurrently

NTHREADS = 8
NSOCKS = 1000


@threading_helper.requires_working_threading()
class SocketTests(unittest.TestCase):
    def test_close(self):
        socks = [socket.socket() for _ in range(NSOCKS)]

        def close():
            for sock in socks:
                sock.close()

        run_concurrently(close, nthreads=NTHREADS)

    def test_detach_and_close(self):
        socks = [socket.socket() for _ in range(NSOCKS)]
        detached = []

        def detach():
            for sock in socks:
                detached.append(sock.detach())

        def close():
            for sock in socks:
                sock.close()

        run_concurrently([detach, close])
        for fd in detached:
            if fd != -1:
                socket.close(fd)


if __name__ == "__main__":
    unittest.main()
