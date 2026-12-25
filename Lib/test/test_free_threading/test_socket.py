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
