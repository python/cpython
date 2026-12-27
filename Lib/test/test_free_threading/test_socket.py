import socket
import unittest

from test import support
from test.support import threading_helper
from test.support.threading_helper import run_concurrently

support.requires_working_socket(module=True)

NTHREADS = 8
NSOCKS = 100
NROUNDS = 10


@threading_helper.requires_working_threading()
class SocketTests(unittest.TestCase):
    def make_sockets(self):
        socks = []
        for _ in range(NSOCKS):
            sock = socket.socket()
            self.addCleanup(sock.close)
            socks.append(sock)
        return socks

    def test_concurrent_timeout_access(self):
        with socket.socket() as sock:
            timeouts = (None, 0, 0.125, 10)

            def change():
                for _ in range(500):
                    for timeout in timeouts:
                        sock.settimeout(timeout)

            def toggle():
                for _ in range(500):
                    sock.setblocking(False)
                    sock.setblocking(True)

            def check():
                for _ in range(5000):
                    # gettimeout() must use one snapshot for both the sign
                    # check and the conversion to seconds.
                    self.assertIn(sock.gettimeout(), timeouts)
                    sock.getblocking()

            run_concurrently([change, toggle, check])

    def test_close(self):
        def close(socks):
            for sock in socks:
                sock.close()

        for _ in range(NROUNDS):
            socks = self.make_sockets()
            run_concurrently(close, nthreads=NTHREADS, args=(socks,))

    def test_detach_and_close(self):
        for _ in range(NROUNDS):
            socks = self.make_sockets()
            detached = []

            def detach():
                for sock in socks:
                    detached.append(sock.detach())

            def close():
                for sock in socks:
                    sock.close()

            try:
                run_concurrently([detach, close])
            finally:
                for fd in detached:
                    if fd != -1:
                        socket.close(fd)


if __name__ == "__main__":
    unittest.main()
