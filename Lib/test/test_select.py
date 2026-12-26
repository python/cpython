import errno
import select
import socket
import subprocess
import sys
import textwrap
import threading
import unittest
from test import support
from test.support import threading_helper
from test.support.isolation import runInSubprocess

support.requires_working_socket(module=True)

@unittest.skipIf((sys.platform[:3]=='win'),
                 "can't easily test on this system")
class SelectTestCase(unittest.TestCase):

    class Nope:
        pass

    class Almost:
        def fileno(self):
            return 'fileno'

    def test_error_conditions(self):
        self.assertRaises(TypeError, select.select, 1, 2, 3)
        self.assertRaises(TypeError, select.select, [self.Nope()], [], [])
        self.assertRaises(TypeError, select.select, [self.Almost()], [], [])
        self.assertRaises(TypeError, select.select, [], [], [], "not a number")
        self.assertRaises(ValueError, select.select, [], [], [], -1)

    # Issue #12367: http://www.freebsd.org/cgi/query-pr.cgi?pr=kern/155606
    @unittest.skipIf(sys.platform.startswith('freebsd'),
                     'skip because of a FreeBSD bug: kern/155606')
    def test_errno(self):
        with open(__file__, 'rb') as fp:
            fd = fp.fileno()
            fp.close()
            try:
                select.select([fd], [], [], 0)
            except OSError as err:
                self.assertEqual(err.errno, errno.EBADF)
            else:
                self.fail("exception not raised")

    def test_returned_list_identity(self):
        # See issue #8329
        r, w, x = select.select([], [], [], 1)
        self.assertIsNot(r, w)
        self.assertIsNot(r, x)
        self.assertIsNot(w, x)

    @support.requires_fork()
    def test_select(self):
        code = textwrap.dedent('''
            import time
            for i in range(10):
                print("testing...", flush=True)
                time.sleep(0.050)
        ''')
        cmd = [sys.executable, '-I', '-c', code]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            pipe = proc.stdout
            for timeout in (0, 1, 2, 4, 8, 16) + (None,)*10:
                if support.verbose:
                    print(f'timeout = {timeout}')
                rfd, wfd, xfd = select.select([pipe], [], [], timeout)
                self.assertEqual(wfd, [])
                self.assertEqual(xfd, [])
                if not rfd:
                    continue
                if rfd == [pipe]:
                    line = pipe.readline()
                    if support.verbose:
                        print(repr(line))
                    if not line:
                        if support.verbose:
                            print('EOF')
                        break
                    continue
                self.fail('Unexpected return values from select():',
                          rfd, wfd, xfd)

    # Issue 16230: Crash on select resized list
    @unittest.skipIf(
        support.is_emscripten, "Emscripten cannot select a fd multiple times."
    )
    def test_select_mutated(self):
        a = []
        class F:
            def fileno(self):
                del a[-1]
                return sys.__stdout__.fileno()
        a[:] = [F()] * 10
        self.assertEqual(select.select([], a, []), ([], a[:5], []))

    @unittest.skipIf(
        support.is_emscripten, "Emscripten cannot select a fd multiple times."
    )
    def test_select_mutated_extended(self):
        a = []
        class F:
            def fileno(self):
                if len(a) < 100:
                    a.append(F())
                return sys.__stdout__.fileno()
        a[:] = [F()]
        self.assertEqual(select.select([], a, []), ([], a, []))

    @runInSubprocess()
    def test_select_recursive_fileno(self):
        # gh-88881: Deep recursion through fileno() must raise
        # RecursionError, not crash.
        def test():
            a = []
            def f():
                class F:
                    def fileno(self):
                        f()
                        return 1
                a[:] = [F()]
                select.select([], a, [])
            try:
                f()
            except RecursionError:
                return True
            return False

        self.assertTrue(test())
        if not threading_helper.can_start_thread:
            return
        # Test also in threads with different stack sizes.  Whether the
        # stack overflows depends on where the C stack limit falls,
        # so try several sizes.
        for size in (384, 512, 640, 768, 1024, 1536, 2048, 4096):
            with self.subTest(stack_size=f'{size}K'):
                try:
                    threading.stack_size(size * 1024)
                except (ValueError, RuntimeError):
                    continue
                results = []
                try:
                    t = threading.Thread(target=lambda: results.append(test()))
                    t.start()
                    t.join()
                finally:
                    threading.stack_size(0)
                self.assertEqual(results, [True])

    def test_disallow_instantiation(self):
        support.check_disallow_instantiation(self, type(select.poll()))

        if hasattr(select, 'devpoll'):
            support.check_disallow_instantiation(self, type(select.devpoll()))


@unittest.skipUnless(sys.platform == 'win32', 'Windows specific')
class WindowsSelectTestCase(unittest.TestCase):

    def test_many_sockets(self):
        # gh-72894: The number of sockets is not limited by FD_SETSIZE.
        readers = []
        writers = []
        for i in range(600):
            a, b = socket.socketpair()
            self.addCleanup(a.close)
            self.addCleanup(b.close)
            writers.append(a)
            readers.append(b)
        for a in writers[::3]:
            a.send(b'x')
        for b in readers[::3]:
            b.recv(1, socket.MSG_PEEK)  # wait for the data
        rlist = readers + readers[:10]
        r, w, x = select.select(rlist, writers, readers, 0)
        self.assertEqual(r, readers[::3] + readers[:10:3])
        self.assertEqual(w, writers)
        self.assertEqual(x, [])

        r, w, x = select.select(readers[1::3], [], [], 0)
        self.assertEqual((r, w, x), ([], [], []))


def tearDownModule():
    support.reap_children()

if __name__ == "__main__":
    unittest.main()
