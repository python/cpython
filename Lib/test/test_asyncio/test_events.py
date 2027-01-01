"""Tests for events.py."""

import concurrent.futures
import contextlib
import functools
import gc
import io
import multiprocessing
import os
import platform
import re
import signal
import socket
try:
    import ssl
except ImportError:
    ssl = None
import subprocess
import sys
import textwrap
import threading
import time
import types
import errno
import unittest
from unittest import mock
import weakref
if sys.platform not in ('win32', 'vxworks'):
    import tty

import asyncio
from asyncio import constants
from asyncio import coroutines
from asyncio import events
from asyncio import selector_events
from multiprocessing.util import _cleanup_tests as multiprocessing_cleanup_tests
from test.test_asyncio import utils as test_utils
from test import support
from test.support import os_helper
from test.support import script_helper
from test.support import socket_helper
from test.support import threading_helper
from test.support import ALWAYS_EQ, LARGEST, SMALLEST

def tearDownModule():
    asyncio.set_event_loop(None)


def broken_unix_getsockname():
    """Return True if the platform is Mac OS 10.4 or older."""
    if sys.platform.startswith("aix"):
        return True
    elif sys.platform != 'darwin':
        return False
    version = platform.mac_ver()[0]
    version = tuple(map(int, version.split('.')))
    return version < (10, 5)


def _test_get_event_loop_new_process__sub_proc():
    async def doit():
        return 'hello'

    with contextlib.closing(asyncio.new_event_loop()) as loop:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(doit())


class CoroLike:
    def send(self, v):
        pass

    def throw(self, *exc):
        pass

    def close(self):
        pass

    def __await__(self):
        pass


class MyBaseProto(asyncio.Protocol):
    connected = None
    done = None

    def __init__(self, loop=None):
        self.transport = None
        self.state = 'INITIAL'
        self.nbytes = 0
        if loop is not None:
            self.connected = loop.create_future()
            self.done = loop.create_future()

    def _assert_state(self, *expected):
        if self.state not in expected:
            raise AssertionError(f'state: {self.state!r}, expected: {expected!r}')

    def connection_made(self, transport):
        self.transport = transport
        self._assert_state('INITIAL')
        self.state = 'CONNECTED'
        if self.connected:
            self.connected.set_result(None)

    def data_received(self, data):
        self._assert_state('CONNECTED')
        self.nbytes += len(data)

    def eof_received(self):
        self._assert_state('CONNECTED')
        self.state = 'EOF'

    def connection_lost(self, exc):
        self._assert_state('CONNECTED', 'EOF')
        self.state = 'CLOSED'
        if self.done:
            self.done.set_result(None)


class MyProto(MyBaseProto):
    def connection_made(self, transport):
        super().connection_made(transport)
        transport.write(b'GET / HTTP/1.0\r\nHost: example.com\r\n\r\n')


class MyDatagramProto(asyncio.DatagramProtocol):
    done = None

    def __init__(self, loop=None):
        self.state = 'INITIAL'
        self.nbytes = 0
        if loop is not None:
            self.done = loop.create_future()

    def _assert_state(self, expected):
        if self.state != expected:
            raise AssertionError(f'state: {self.state!r}, expected: {expected!r}')

    def connection_made(self, transport):
        self.transport = transport
        self._assert_state('INITIAL')
        self.state = 'INITIALIZED'

    def datagram_received(self, data, addr):
        self._assert_state('INITIALIZED')
        self.nbytes += len(data)

    def error_received(self, exc):
        self._assert_state('INITIALIZED')

    def connection_lost(self, exc):
        self._assert_state('INITIALIZED')
        self.state = 'CLOSED'
        if self.done:
            self.done.set_result(None)


class FakeRawSocket(socket.socket):

    @property
    def type(self):
        return socket.SOCK_RAW


class MyReadPipeProto(asyncio.Protocol):
    done = None

    def __init__(self, loop=None):
        self.state = ['INITIAL']
        self.nbytes = 0
        self.transport = None
        if loop is not None:
            self.done = loop.create_future()

    def _assert_state(self, expected):
        if self.state != expected:
            raise AssertionError(f'state: {self.state!r}, expected: {expected!r}')

    def connection_made(self, transport):
        self.transport = transport
        self._assert_state(['INITIAL'])
        self.state.append('CONNECTED')

    def data_received(self, data):
        self._assert_state(['INITIAL', 'CONNECTED'])
        self.nbytes += len(data)

    def eof_received(self):
        self._assert_state(['INITIAL', 'CONNECTED'])
        self.state.append('EOF')

    def connection_lost(self, exc):
        if 'EOF' not in self.state:
            self.state.append('EOF')  # It is okay if EOF is missed.
        self._assert_state(['INITIAL', 'CONNECTED', 'EOF'])
        self.state.append('CLOSED')
        if self.done:
            self.done.set_result(None)


class MyWritePipeProto(asyncio.BaseProtocol):
    done = None

    def __init__(self, loop=None):
        self.state = 'INITIAL'
        self.transport = None
        if loop is not None:
            self.done = loop.create_future()

    def _assert_state(self, expected):
        if self.state != expected:
            raise AssertionError(f'state: {self.state!r}, expected: {expected!r}')

    def connection_made(self, transport):
        self.transport = transport
        self._assert_state('INITIAL')
        self.state = 'CONNECTED'

    def connection_lost(self, exc):
        self._assert_state('CONNECTED')
        self.state = 'CLOSED'
        if self.done:
            self.done.set_result(None)


class MySubprocessProtocol(asyncio.SubprocessProtocol):

    def __init__(self, loop):
        self.state = 'INITIAL'
        self.transport = None
        self.connected = loop.create_future()
        self.completed = loop.create_future()
        self.disconnects = {fd: loop.create_future() for fd in range(3)}
        self.data = {1: b'', 2: b''}
        self.returncode = None
        self.got_data = {1: asyncio.Event(),
                         2: asyncio.Event()}

    def _assert_state(self, expected):
        if self.state != expected:
            raise AssertionError(f'state: {self.state!r}, expected: {expected!r}')

    def connection_made(self, transport):
        self.transport = transport
        self._assert_state('INITIAL')
        self.state = 'CONNECTED'
        self.connected.set_result(None)

    def connection_lost(self, exc):
        self._assert_state('CONNECTED')
        self.state = 'CLOSED'
        self.completed.set_result(None)

    def pipe_data_received(self, fd, data):
        self._assert_state('CONNECTED')
        self.data[fd] += data
        self.got_data[fd].set()

    def pipe_connection_lost(self, fd, exc):
        self._assert_state('CONNECTED')
        if exc:
            self.disconnects[fd].set_exception(exc)
        else:
            self.disconnects[fd].set_result(exc)

    def process_exited(self):
        self._assert_state('CONNECTED')
        self.returncode = self.transport.get_returncode()


class EventLoopTestsMixin:

    def setUp(self):
        super().setUp()
        self.loop = self.create_event_loop()
        self.set_event_loop(self.loop)

    def tearDown(self):
        # just in case if we have transport close callbacks
        if not self.loop.is_closed():
            test_utils.run_briefly(self.loop)

        self.doCleanups()
        support.gc_collect()
        super().tearDown()

    def test_run_until_complete_nesting(self):
        async def coro1():
            await asyncio.sleep(0)

        async def coro2():
            self.assertTrue(self.loop.is_running())
            self.loop.run_until_complete(coro1())

        with self.assertWarnsRegex(
            RuntimeWarning,
            r"coroutine \S+ was never awaited"
        ):
            self.assertRaises(
                RuntimeError, self.loop.run_until_complete, coro2())

    # Note: because of the default Windows timing granularity of
    # 15.6 msec, we use fairly long sleep times here (~100 msec).

    def test_run_until_complete(self):
        delay = 0.100
        t0 = self.loop.time()
        self.loop.run_until_complete(asyncio.sleep(delay))
        dt = self.loop.time() - t0
        self.assertGreaterEqual(dt, delay - test_utils.CLOCK_RES)

    def test_run_until_complete_stopped(self):

        async def cb():
            self.loop.stop()
            await asyncio.sleep(0.1)
        task = cb()
        self.assertRaises(RuntimeError,
                          self.loop.run_until_complete, task)

    def test_call_later(self):
        results = []

        def callback(arg):
            results.append(arg)
            self.loop.stop()

        self.loop.call_later(0.1, callback, 'hello world')
        self.loop.run_forever()
        self.assertEqual(results, ['hello world'])

    def test_call_soon(self):
        results = []

        def callback(arg1, arg2):
            results.append((arg1, arg2))
            self.loop.stop()

        self.loop.call_soon(callback, 'hello', 'world')
        self.loop.run_forever()
        self.assertEqual(results, [('hello', 'world')])

    def test_call_soon_threadsafe(self):
        results = []
        lock = threading.Lock()

        def callback(arg):
            results.append(arg)
            if len(results) >= 2:
                self.loop.stop()

        def run_in_thread():
            self.loop.call_soon_threadsafe(callback, 'hello')
            lock.release()

        lock.acquire()
        t = threading.Thread(target=run_in_thread)
        t.start()

        with lock:
            self.loop.call_soon(callback, 'world')
            self.loop.run_forever()
        t.join()
        self.assertEqual(results, ['hello', 'world'])

    def test_call_soon_threadsafe_handle_block_check_cancelled(self):
        results = []

        callback_started = threading.Event()
        callback_finished = threading.Event()
        def callback(arg):
            callback_started.set()
            results.append(arg)
            time.sleep(1)
            callback_finished.set()

        def run_in_thread():
            handle = self.loop.call_soon_threadsafe(callback, 'hello')
            self.assertIsInstance(handle, events._ThreadSafeHandle)
            callback_started.wait()
            # callback started so it should block checking for cancellation
            # until it finishes
            self.assertFalse(handle.cancelled())
            self.assertTrue(callback_finished.is_set())
            self.loop.call_soon_threadsafe(self.loop.stop)

        t = threading.Thread(target=run_in_thread)
        t.start()

        self.loop.run_forever()
        t.join()
        self.assertEqual(results, ['hello'])

    def test_call_soon_threadsafe_handle_block_cancellation(self):
        results = []

        callback_started = threading.Event()
        callback_finished = threading.Event()
        def callback(arg):
            callback_started.set()
            results.append(arg)
            time.sleep(1)
            callback_finished.set()

        def run_in_thread():
            handle = self.loop.call_soon_threadsafe(callback, 'hello')
            self.assertIsInstance(handle, events._ThreadSafeHandle)
            callback_started.wait()
            # callback started so it cannot be cancelled from other thread until
            # it finishes
            handle.cancel()
            self.assertTrue(callback_finished.is_set())
            self.loop.call_soon_threadsafe(self.loop.stop)

        t = threading.Thread(target=run_in_thread)
        t.start()

        self.loop.run_forever()
        t.join()
        self.assertEqual(results, ['hello'])

    def test_call_soon_threadsafe_handle_cancel_same_thread(self):
        results = []
        callback_started = threading.Event()
        callback_finished = threading.Event()

        fut = concurrent.futures.Future()
        def callback(arg):
            callback_started.set()
            handle = fut.result()
            handle.cancel()
            results.append(arg)
            callback_finished.set()
            self.loop.stop()

        def run_in_thread():
            handle = self.loop.call_soon_threadsafe(callback, 'hello')
            fut.set_result(handle)
            self.assertIsInstance(handle, events._ThreadSafeHandle)
            callback_started.wait()
            # callback cancels itself from same thread so it has no effect
            # it runs to completion
            self.assertTrue(handle.cancelled())
            self.assertTrue(callback_finished.is_set())
            self.loop.call_soon_threadsafe(self.loop.stop)

        t = threading.Thread(target=run_in_thread)
        t.start()

        self.loop.run_forever()
        t.join()
        self.assertEqual(results, ['hello'])

    def test_call_soon_threadsafe_handle_cancel_other_thread(self):
        results = []
        ev = threading.Event()

        callback_finished = threading.Event()
        def callback(arg):
            results.append(arg)
            callback_finished.set()
            self.loop.stop()

        def run_in_thread():
            handle = self.loop.call_soon_threadsafe(callback, 'hello')
            # handle can be cancelled from other thread if not started yet
            self.assertIsInstance(handle, events._ThreadSafeHandle)
            handle.cancel()
            self.assertTrue(handle.cancelled())
            self.assertFalse(callback_finished.is_set())
            ev.set()
            self.loop.call_soon_threadsafe(self.loop.stop)

        # block the main loop until the callback is added and cancelled in the
        # other thread
        self.loop.call_soon(ev.wait)
        t = threading.Thread(target=run_in_thread)
        t.start()
        self.loop.run_forever()
        t.join()
        self.assertEqual(results, [])
        self.assertFalse(callback_finished.is_set())

    def test_call_soon_threadsafe_same_thread(self):
        results = []

        def callback(arg):
            results.append(arg)
            if len(results) >= 2:
                self.loop.stop()

        self.loop.call_soon_threadsafe(callback, 'hello')
        self.loop.call_soon(callback, 'world')
        self.loop.run_forever()
        self.assertEqual(results, ['hello', 'world'])

    def test_run_in_executor(self):
        def run(arg):
            return (arg, threading.get_ident())
        f2 = self.loop.run_in_executor(None, run, 'yo')
        res, thread_id = self.loop.run_until_complete(f2)
        self.assertEqual(res, 'yo')
        self.assertNotEqual(thread_id, threading.get_ident())

    def test_run_in_executor_cancel(self):
        called = False

        def patched_call_soon(*args):
            nonlocal called
            called = True

        def run():
            time.sleep(0.05)

        f2 = self.loop.run_in_executor(None, run)
        f2.cancel()
        self.loop.run_until_complete(
                self.loop.shutdown_default_executor())
        self.loop.close()
        self.loop.call_soon = patched_call_soon
        self.loop.call_soon_threadsafe = patched_call_soon
        time.sleep(0.4)
        self.assertFalse(called)

    def test_reader_callback(self):
        r, w = socket.socketpair()
        r.setblocking(False)
        bytes_read = bytearray()

        def reader():
            try:
                data = r.recv(1024)
            except BlockingIOError:
                # Spurious readiness notifications are possible
                # at least on Linux -- see man select.
                return
            if data:
                bytes_read.extend(data)
            else:
                self.assertTrue(self.loop.remove_reader(r.fileno()))
                r.close()

        self.loop.add_reader(r.fileno(), reader)
        self.loop.call_soon(w.send, b'abc')
        test_utils.run_until(self.loop, lambda: len(bytes_read) >= 3)
        self.loop.call_soon(w.send, b'def')
        test_utils.run_until(self.loop, lambda: len(bytes_read) >= 6)
        self.loop.call_soon(w.close)
        self.loop.call_soon(self.loop.stop)
        self.loop.run_forever()
        self.assertEqual(bytes_read, b'abcdef')

    def test_writer_callback(self):
        r, w = socket.socketpair()
        w.setblocking(False)

        def writer(data):
            w.send(data)
            self.loop.stop()

        data = b'x' * 1024
        self.loop.add_writer(w.fileno(), writer, data)
        self.loop.run_forever()

        self.assertTrue(self.loop.remove_writer(w.fileno()))
        self.assertFalse(self.loop.remove_writer(w.fileno()))

        w.close()
        read = r.recv(len(data) * 2)
        r.close()
        self.assertEqual(read, data)

    def test_writelines_empty_chunk(self):
        # gh-155888: an empty chunk can never be drained, so never buffer it
        rsock, wsock = socket.socketpair()
        self.addCleanup(rsock.close)

        async def main():
            reader, writer = await asyncio.open_connection(sock=wsock)
            writer.writelines([b'data', b''])
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), support.SHORT_TIMEOUT)

        self.loop.run_until_complete(main())

    @unittest.skipUnless(hasattr(signal, 'SIGKILL'), 'No SIGKILL')
    def test_add_signal_handler(self):
        caught = 0

        def my_handler():
            nonlocal caught
            caught += 1

        # Check error behavior first.
        self.assertRaises(
            TypeError, self.loop.add_signal_handler, 'boom', my_handler)
        self.assertRaises(
            TypeError, self.loop.remove_signal_handler, 'boom')
        self.assertRaises(
            ValueError, self.loop.add_signal_handler, signal.NSIG+1,
            my_handler)
        self.assertRaises(
            ValueError, self.loop.remove_signal_handler, signal.NSIG+1)
        self.assertRaises(
            ValueError, self.loop.add_signal_handler, 0, my_handler)
        self.assertRaises(
            ValueError, self.loop.remove_signal_handler, 0)
        self.assertRaises(
            ValueError, self.loop.add_signal_handler, -1, my_handler)
        self.assertRaises(
            ValueError, self.loop.remove_signal_handler, -1)
        self.assertRaises(
            RuntimeError, self.loop.add_signal_handler, signal.SIGKILL,
            my_handler)
        # Removing SIGKILL doesn't raise, since we don't call signal().
        self.assertFalse(self.loop.remove_signal_handler(signal.SIGKILL))
        # Now set a handler and handle it.
        self.loop.add_signal_handler(signal.SIGINT, my_handler)

        os.kill(os.getpid(), signal.SIGINT)
        test_utils.run_until(self.loop, lambda: caught)

        # Removing it should restore the default handler.
        self.assertTrue(self.loop.remove_signal_handler(signal.SIGINT))
        self.assertEqual(signal.getsignal(signal.SIGINT),
                         signal.default_int_handler)
        # Removing again returns False.
        self.assertFalse(self.loop.remove_signal_handler(signal.SIGINT))

    @unittest.skipUnless(hasattr(signal, 'SIGALRM'), 'No SIGALRM')
    @unittest.skipUnless(hasattr(signal, 'setitimer'),
                         'need signal.setitimer()')
    def test_signal_handling_while_selecting(self):
        # Test with a signal actually arriving during a select() call.
        caught = 0

        def my_handler():
            nonlocal caught
            caught += 1
            self.loop.stop()

        self.loop.add_signal_handler(signal.SIGALRM, my_handler)

        signal.setitimer(signal.ITIMER_REAL, 0.01, 0)  # Send SIGALRM once.
        self.loop.call_later(60, self.loop.stop)
        self.loop.run_forever()
        self.assertEqual(caught, 1)

    @unittest.skipUnless(hasattr(signal, 'SIGALRM'), 'No SIGALRM')
    @unittest.skipUnless(hasattr(signal, 'setitimer'),
                         'need signal.setitimer()')
    def test_signal_handling_args(self):
        some_args = (42,)
        caught = 0

        def my_handler(*args):
            nonlocal caught
            caught += 1
            self.assertEqual(args, some_args)
            self.loop.stop()

        self.loop.add_signal_handler(signal.SIGALRM, my_handler, *some_args)

        signal.setitimer(signal.ITIMER_REAL, 0.1, 0)  # Send SIGALRM once.
        self.loop.call_later(60, self.loop.stop)
        self.loop.run_forever()
        self.assertEqual(caught, 1)

    def _basetest_create_connection(self, connection_fut, check_sockname=True):
        tr, pr = self.loop.run_until_complete(connection_fut)
        self.assertIsInstance(tr, asyncio.Transport)
        self.assertIsInstance(pr, asyncio.Protocol)
        self.assertIs(pr.transport, tr)
        if check_sockname:
            self.assertIsNotNone(tr.get_extra_info('sockname'))
        self.loop.run_until_complete(pr.done)
        self.assertGreater(pr.nbytes, 0)
        tr.close()

    def test_create_connection(self):
        with test_utils.run_test_server() as httpd:
            conn_fut = self.loop.create_connection(
                lambda: MyProto(loop=self.loop), *httpd.address)
            self._basetest_create_connection(conn_fut)

    @socket_helper.skip_unless_bind_unix_socket
    def test_create_unix_connection(self):
        # Issue #20682: On Mac OS X Tiger, getsockname() returns a
        # zero-length address for UNIX socket.
        check_sockname = not broken_unix_getsockname()

        with test_utils.run_test_unix_server() as httpd:
            conn_fut = self.loop.create_unix_connection(
                lambda: MyProto(loop=self.loop), httpd.address)
            self._basetest_create_connection(conn_fut, check_sockname)

    def check_ssl_extra_info(self, client, check_sockname=True,
                             peername=None, peercert={}):
        if check_sockname:
            self.assertIsNotNone(client.get_extra_info('sockname'))
        if peername:
            self.assertEqual(peername,
                             client.get_extra_info('peername'))
        else:
            self.assertIsNotNone(client.get_extra_info('peername'))
        self.assertEqual(peercert,
                         client.get_extra_info('peercert'))

        # test SSL cipher
        cipher = client.get_extra_info('cipher')
        self.assertIsInstance(cipher, tuple)
        self.assertEqual(len(cipher), 3, cipher)
        self.assertIsInstance(cipher[0], str)
        self.assertIsInstance(cipher[1], str)
        self.assertIsInstance(cipher[2], int)

        # test SSL object
        sslobj = client.get_extra_info('ssl_object')
        self.assertIsNotNone(sslobj)
        self.assertEqual(sslobj.compression(),
                         client.get_extra_info('compression'))
        self.assertEqual(sslobj.cipher(),
                         client.get_extra_info('cipher'))
        self.assertEqual(sslobj.getpeercert(),
                         client.get_extra_info('peercert'))
        self.assertEqual(sslobj.compression(),
                         client.get_extra_info('compression'))

    def _basetest_create_ssl_connection(self, connection_fut,
                                        check_sockname=True,
                                        peername=None):
        tr, pr = self.loop.run_until_complete(connection_fut)
        self.assertIsInstance(tr, asyncio.Transport)
        self.assertIsInstance(pr, asyncio.Protocol)
        self.assertTrue('ssl' in tr.__class__.__name__.lower())
        self.check_ssl_extra_info(tr, check_sockname, peername)
        self.loop.run_until_complete(pr.done)
        self.assertGreater(pr.nbytes, 0)
        tr.close()

    def _test_create_ssl_connection(self, httpd, create_connection,
                                    check_sockname=True, peername=None):
        conn_fut = create_connection(ssl=test_utils.dummy_ssl_context())
        self._basetest_create_ssl_connection(conn_fut, check_sockname,
                                             peername)

        # ssl.Purpose was introduced in Python 3.4
        if hasattr(ssl, 'Purpose'):
            def _dummy_ssl_create_context(purpose=ssl.Purpose.SERVER_AUTH, *,
                                          cafile=None, capath=None,
                                          cadata=None):
                """
                A ssl.create_default_context() replacement that doesn't enable
                cert validation.
                """
                self.assertEqual(purpose, ssl.Purpose.SERVER_AUTH)
                return test_utils.dummy_ssl_context()

            # With ssl=True, ssl.create_default_context() should be called
            with mock.patch('ssl.create_default_context',
                            side_effect=_dummy_ssl_create_context) as m:
                conn_fut = create_connection(ssl=True)
                self._basetest_create_ssl_connection(conn_fut, check_sockname,
                                                     peername)
                self.assertEqual(m.call_count, 1)

        # With the real ssl.create_default_context(), certificate
        # validation will fail
        with self.assertRaises(ssl.SSLError) as cm:
            conn_fut = create_connection(ssl=True)
            # Ignore the "SSL handshake failed" log in debug mode
            with test_utils.disable_logger():
                self._basetest_create_ssl_connection(conn_fut, check_sockname,
                                                     peername)

        self.assertEqual(cm.exception.reason, 'CERTIFICATE_VERIFY_FAILED')

    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_ssl_connection(self):
        with test_utils.run_test_server(use_ssl=True) as httpd:
            create_connection = functools.partial(
                self.loop.create_connection,
                lambda: MyProto(loop=self.loop),
                *httpd.address)
            self._test_create_ssl_connection(httpd, create_connection,
                                             peername=httpd.address)

    @socket_helper.skip_unless_bind_unix_socket
    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_ssl_unix_connection(self):
        # Issue #20682: On Mac OS X Tiger, getsockname() returns a
        # zero-length address for UNIX socket.
        check_sockname = not broken_unix_getsockname()

        with test_utils.run_test_unix_server(use_ssl=True) as httpd:
            create_connection = functools.partial(
                self.loop.create_unix_connection,
                lambda: MyProto(loop=self.loop), httpd.address,
                server_hostname='127.0.0.1')

            self._test_create_ssl_connection(httpd, create_connection,
                                             check_sockname,
                                             peername=httpd.address)

    def test_create_connection_local_addr(self):
        with test_utils.run_test_server() as httpd:
            # The port can be taken by another process before we bind it.
            for try_count in range(5):
                port = socket_helper.find_unused_port()
                f = self.loop.create_connection(
                    lambda: MyProto(loop=self.loop),
                    *httpd.address, local_addr=(httpd.address[0], port))
                try:
                    tr, pr = self.loop.run_until_complete(f)
                except OSError as ex:
                    if ex.errno != errno.EADDRINUSE or try_count == 4:
                        raise
                else:
                    break
            expected = pr.transport.get_extra_info('sockname')[1]
            self.assertEqual(port, expected)
            tr.close()

    @socket_helper.skip_if_tcp_blackhole
    def test_create_connection_local_addr_skip_different_family(self):
        # See https://github.com/python/cpython/issues/86508
        # A bound but non-listening socket reserves a port that refuses
        # connections; find_unused_port() could be grabbed by another test.
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
            if support.is_apple:
                # Apple platforms drop connections to a bound but
                # non-listening port, so connect() would only time out.
                sock.close()
            getaddrinfo_orig = self.loop.getaddrinfo

            async def getaddrinfo(host, port, *args, **kwargs):
                if host == 'localhost':
                    return [(socket.AF_INET6, socket.SOCK_STREAM, 0, '', ('::1', 0, 0, 0)),
                            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', 0))]
                return await getaddrinfo_orig(host, port, *args, **kwargs)

            self.loop.getaddrinfo = getaddrinfo

            f = self.loop.create_connection(
                lambda: MyProto(loop=self.loop),
                '127.0.0.1', port, local_addr=('localhost', 0))

            with self.assertRaises(ConnectionRefusedError):
                self.loop.run_until_complete(f)

    @socket_helper.skip_if_tcp_blackhole
    def test_create_connection_local_addr_nomatch_family(self):
        # See https://github.com/python/cpython/issues/86508
        port1 = socket_helper.find_unused_port()
        port2 = socket_helper.find_unused_port()
        getaddrinfo_orig = self.loop.getaddrinfo

        async def getaddrinfo(host, port, *args, **kwargs):
            if port == port2:
                return [(socket.AF_INET6, socket.SOCK_STREAM, 0, '', ('::1', 0, 0, 0))]
            return await getaddrinfo_orig(host, port, *args, **kwargs)

        self.loop.getaddrinfo = getaddrinfo

        f = self.loop.create_connection(
            lambda: MyProto(loop=self.loop),
            'localhost', port1, local_addr=('localhost', port2))

        with self.assertRaises(OSError):
            self.loop.run_until_complete(f)

    def test_create_connection_local_addr_in_use(self):
        with test_utils.run_test_server() as httpd:
            f = self.loop.create_connection(
                lambda: MyProto(loop=self.loop),
                *httpd.address, local_addr=httpd.address)
            with self.assertRaises(OSError) as cm:
                self.loop.run_until_complete(f)
            self.assertEqual(cm.exception.errno, errno.EADDRINUSE)
            self.assertIn(str(httpd.address), cm.exception.strerror)

    def test_connect_accepted_socket(self, server_ssl=None, client_ssl=None):
        loop = self.loop

        class MyProto(MyBaseProto):

            def connection_lost(self, exc):
                super().connection_lost(exc)
                loop.call_soon(loop.stop)

            def data_received(self, data):
                super().data_received(data)
                self.transport.write(expected_response)

        lsock = socket.create_server(('127.0.0.1', 0), backlog=1)
        addr = lsock.getsockname()

        message = b'test data'
        response = None
        expected_response = b'roger'

        def client():
            nonlocal response
            try:
                csock = socket.socket()
                if client_ssl is not None:
                    csock = client_ssl.wrap_socket(csock)
                csock.connect(addr)
                csock.sendall(message)
                response = csock.recv(99)
                csock.close()
            except Exception as exc:
                print(
                    "Failure in client thread in test_connect_accepted_socket",
                    exc)

        thread = threading.Thread(target=client, daemon=True)
        thread.start()

        conn, _ = lsock.accept()
        proto = MyProto(loop=loop)
        proto.loop = loop
        loop.run_until_complete(
            loop.connect_accepted_socket(
                (lambda: proto), conn, ssl=server_ssl))
        loop.run_forever()
        proto.transport.close()
        lsock.close()

        threading_helper.join_thread(thread)
        self.assertFalse(thread.is_alive())
        self.assertEqual(proto.state, 'CLOSED')
        self.assertEqual(proto.nbytes, len(message))
        self.assertEqual(response, expected_response)

    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_ssl_connect_accepted_socket(self):
        server_context = test_utils.simple_server_sslcontext()
        client_context = test_utils.simple_client_sslcontext()

        self.test_connect_accepted_socket(server_context, client_context)

    def test_connect_accepted_socket_ssl_timeout_for_plain_socket(self):
        sock = socket.socket()
        self.addCleanup(sock.close)
        coro = self.loop.connect_accepted_socket(
            MyProto, sock, ssl_handshake_timeout=support.LOOPBACK_TIMEOUT)
        with self.assertRaisesRegex(
                ValueError,
                'ssl_handshake_timeout is only meaningful with ssl'):
            self.loop.run_until_complete(coro)

    @mock.patch('asyncio.base_events.socket')
    def create_server_multiple_hosts(self, family, hosts, mock_sock):
        async def getaddrinfo(host, port, *args, **kw):
            if family == socket.AF_INET:
                return [(family, socket.SOCK_STREAM, 6, '', (host, port))]
            else:
                return [(family, socket.SOCK_STREAM, 6, '', (host, port, 0, 0))]

        def getaddrinfo_task(*args, **kwds):
            return self.loop.create_task(getaddrinfo(*args, **kwds))

        unique_hosts = set(hosts)

        if family == socket.AF_INET:
            mock_sock.socket().getsockbyname.side_effect = [
                (host, 80) for host in unique_hosts]
        else:
            mock_sock.socket().getsockbyname.side_effect = [
                (host, 80, 0, 0) for host in unique_hosts]
        self.loop.getaddrinfo = getaddrinfo_task
        self.loop._start_serving = mock.Mock()
        self.loop._stop_serving = mock.Mock()
        f = self.loop.create_server(lambda: MyProto(self.loop), hosts, 80)
        server = self.loop.run_until_complete(f)
        self.addCleanup(server.close)
        server_hosts = {sock.getsockbyname()[0] for sock in server.sockets}
        self.assertEqual(server_hosts, unique_hosts)

    def test_create_server_multiple_hosts_ipv4(self):
        self.create_server_multiple_hosts(socket.AF_INET,
                                          ['1.2.3.4', '5.6.7.8', '1.2.3.4'])

    def test_create_server_multiple_hosts_ipv6(self):
        self.create_server_multiple_hosts(socket.AF_INET6,
                                          ['::1', '::2', '::1'])

    def test_create_server(self):
        proto = MyProto(self.loop)
        f = self.loop.create_server(lambda: proto, '0.0.0.0', 0)
        server = self.loop.run_until_complete(f)
        self.assertEqual(len(server.sockets), 1)
        sock = server.sockets[0]
        host, port = sock.getsockname()
        self.assertEqual(host, '0.0.0.0')
        client = socket.socket()
        client.connect(('127.0.0.1', port))
        client.sendall(b'xxx')

        self.loop.run_until_complete(proto.connected)
        self.assertEqual('CONNECTED', proto.state)

        test_utils.run_until(self.loop, lambda: proto.nbytes > 0)
        self.assertEqual(3, proto.nbytes)

        # extra info is available
        self.assertIsNotNone(proto.transport.get_extra_info('sockname'))
        self.assertEqual('127.0.0.1',
                         proto.transport.get_extra_info('peername')[0])

        # close connection
        proto.transport.close()
        self.loop.run_until_complete(proto.done)

        self.assertEqual('CLOSED', proto.state)

        # the client socket must be closed after to avoid ECONNRESET upon
        # recv()/send() on the serving socket
        client.close()

        # close server
        server.close()

    def test_create_server_trsock(self):
        proto = MyProto(self.loop)
        f = self.loop.create_server(lambda: proto, '0.0.0.0', 0)
        server = self.loop.run_until_complete(f)
        self.assertEqual(len(server.sockets), 1)
        sock = server.sockets[0]
        self.assertIsInstance(sock, asyncio.trsock.TransportSocket)
        host, port = sock.getsockname()
        self.assertEqual(host, '0.0.0.0')
        dup = sock.dup()
        self.addCleanup(dup.close)
        self.assertIsInstance(dup, socket.socket)
        self.assertFalse(sock.get_inheritable())
        with self.assertRaises(ValueError):
            sock.settimeout(1)
        sock.settimeout(0)
        self.assertEqual(sock.gettimeout(), 0)
        with self.assertRaises(ValueError):
            sock.setblocking(True)
        sock.setblocking(False)
        server.close()


    @unittest.skipUnless(hasattr(socket, 'SO_REUSEPORT'), 'No SO_REUSEPORT')
    def test_create_server_reuse_port(self):
        proto = MyProto(self.loop)
        f = self.loop.create_server(
            lambda: proto, '0.0.0.0', 0)
        server = self.loop.run_until_complete(f)
        self.assertEqual(len(server.sockets), 1)
        sock = server.sockets[0]
        self.assertFalse(
            sock.getsockopt(
                socket.SOL_SOCKET, socket.SO_REUSEPORT))
        server.close()

        test_utils.run_briefly(self.loop)

        proto = MyProto(self.loop)
        f = self.loop.create_server(
            lambda: proto, '0.0.0.0', 0, reuse_port=True)
        server = self.loop.run_until_complete(f)
        self.assertEqual(len(server.sockets), 1)
        sock = server.sockets[0]
        self.assertTrue(
            sock.getsockopt(
                socket.SOL_SOCKET, socket.SO_REUSEPORT))
        server.close()

    def _make_unix_server(self, factory, **kwargs):
        path = test_utils.gen_unix_socket_path()
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))

        f = self.loop.create_unix_server(factory, path, **kwargs)
        server = self.loop.run_until_complete(f)

        return server, path

    @socket_helper.skip_unless_bind_unix_socket
    def test_create_unix_server(self):
        proto = MyProto(loop=self.loop)
        server, path = self._make_unix_server(lambda: proto)
        self.assertEqual(len(server.sockets), 1)

        client = socket.socket(socket.AF_UNIX)
        client.connect(path)
        client.sendall(b'xxx')

        self.loop.run_until_complete(proto.connected)
        self.assertEqual('CONNECTED', proto.state)
        test_utils.run_until(self.loop, lambda: proto.nbytes > 0)
        self.assertEqual(3, proto.nbytes)

        # close connection
        proto.transport.close()
        self.loop.run_until_complete(proto.done)

        self.assertEqual('CLOSED', proto.state)

        # the client socket must be closed after to avoid ECONNRESET upon
        # recv()/send() on the serving socket
        client.close()

        # close server
        server.close()

    @unittest.skipUnless(hasattr(socket, 'AF_UNIX'), 'No UNIX Sockets')
    def test_create_unix_server_path_socket_error(self):
        proto = MyProto(loop=self.loop)
        sock = socket.socket()
        with sock:
            f = self.loop.create_unix_server(lambda: proto, '/test', sock=sock)
            with self.assertRaisesRegex(ValueError,
                                        'path and sock can not be specified '
                                        'at the same time'):
                self.loop.run_until_complete(f)

    def _create_ssl_context(self, certfile, keyfile=None):
        sslcontext = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        sslcontext.options |= ssl.OP_NO_SSLv2
        sslcontext.load_cert_chain(certfile, keyfile)
        return sslcontext

    def _make_ssl_server(self, factory, certfile, keyfile=None):
        sslcontext = self._create_ssl_context(certfile, keyfile)

        f = self.loop.create_server(factory, '127.0.0.1', 0, ssl=sslcontext)
        server = self.loop.run_until_complete(f)

        sock = server.sockets[0]
        host, port = sock.getsockname()
        self.assertEqual(host, '127.0.0.1')
        return server, host, port

    def _make_ssl_unix_server(self, factory, certfile, keyfile=None):
        sslcontext = self._create_ssl_context(certfile, keyfile)
        return self._make_unix_server(factory, ssl=sslcontext)

    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_server_ssl(self):
        proto = MyProto(loop=self.loop)
        server, host, port = self._make_ssl_server(
            lambda: proto, test_utils.ONLYCERT, test_utils.ONLYKEY)

        f_c = self.loop.create_connection(MyBaseProto, host, port,
                                          ssl=test_utils.dummy_ssl_context())
        client, pr = self.loop.run_until_complete(f_c)

        client.write(b'xxx')
        self.loop.run_until_complete(proto.connected)
        self.assertEqual('CONNECTED', proto.state)

        test_utils.run_until(self.loop, lambda: proto.nbytes > 0)
        self.assertEqual(3, proto.nbytes)

        # extra info is available
        self.check_ssl_extra_info(client, peername=(host, port))

        # close connection
        proto.transport.close()
        self.loop.run_until_complete(proto.done)
        self.assertEqual('CLOSED', proto.state)

        # the client socket must be closed after to avoid ECONNRESET upon
        # recv()/send() on the serving socket
        client.close()

        # stop serving
        server.close()

    @socket_helper.skip_unless_bind_unix_socket
    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_unix_server_ssl(self):
        proto = MyProto(loop=self.loop)
        server, path = self._make_ssl_unix_server(
            lambda: proto, test_utils.ONLYCERT, test_utils.ONLYKEY)

        f_c = self.loop.create_unix_connection(
            MyBaseProto, path, ssl=test_utils.dummy_ssl_context(),
            server_hostname='')

        client, pr = self.loop.run_until_complete(f_c)

        client.write(b'xxx')
        self.loop.run_until_complete(proto.connected)
        self.assertEqual('CONNECTED', proto.state)
        test_utils.run_until(self.loop, lambda: proto.nbytes > 0)
        self.assertEqual(3, proto.nbytes)

        # close connection
        proto.transport.close()
        self.loop.run_until_complete(proto.done)
        self.assertEqual('CLOSED', proto.state)

        # the client socket must be closed after to avoid ECONNRESET upon
        # recv()/send() on the serving socket
        client.close()

        # stop serving
        server.close()

    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_server_ssl_verify_failed(self):
        proto = MyProto(loop=self.loop)
        server, host, port = self._make_ssl_server(
            lambda: proto, test_utils.SIGNED_CERTFILE)

        sslcontext_client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        sslcontext_client.options |= ssl.OP_NO_SSLv2
        sslcontext_client.verify_mode = ssl.CERT_REQUIRED
        if hasattr(sslcontext_client, 'check_hostname'):
            sslcontext_client.check_hostname = True


        # no CA loaded
        f_c = self.loop.create_connection(MyProto, host, port,
                                          ssl=sslcontext_client)
        with mock.patch.object(self.loop, 'call_exception_handler'):
            with test_utils.disable_logger():
                with self.assertRaisesRegex(ssl.SSLError,
                                            '(?i)certificate.verify.failed'):
                    self.loop.run_until_complete(f_c)

            # close connection: wait until the server-side transport of the
            # failed handshake is closed as well, otherwise its socket may
            # still be open when the loop is closed (gh-159123).
            server.close()
            self.loop.run_until_complete(server.wait_closed())

        self.assertIsNone(proto.transport)

    @socket_helper.skip_unless_bind_unix_socket
    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_unix_server_ssl_verify_failed(self):
        proto = MyProto(loop=self.loop)
        server, path = self._make_ssl_unix_server(
            lambda: proto, test_utils.SIGNED_CERTFILE)

        sslcontext_client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        sslcontext_client.options |= ssl.OP_NO_SSLv2
        sslcontext_client.verify_mode = ssl.CERT_REQUIRED
        if hasattr(sslcontext_client, 'check_hostname'):
            sslcontext_client.check_hostname = True

        # no CA loaded
        f_c = self.loop.create_unix_connection(MyProto, path,
                                               ssl=sslcontext_client,
                                               server_hostname='invalid')
        with mock.patch.object(self.loop, 'call_exception_handler'):
            with test_utils.disable_logger():
                with self.assertRaisesRegex(ssl.SSLError,
                                            '(?i)certificate.verify.failed'):
                    self.loop.run_until_complete(f_c)

            # close connection: wait until the server-side transport of the
            # failed handshake is closed as well, otherwise its socket may
            # still be open when the loop is closed (gh-159123).
            server.close()
            self.loop.run_until_complete(server.wait_closed())

        self.assertIsNone(proto.transport)

    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_server_ssl_match_failed(self):
        proto = MyProto(loop=self.loop)
        server, host, port = self._make_ssl_server(
            lambda: proto, test_utils.SIGNED_CERTFILE)

        sslcontext_client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        sslcontext_client.options |= ssl.OP_NO_SSLv2
        sslcontext_client.verify_mode = ssl.CERT_REQUIRED
        sslcontext_client.load_verify_locations(
            cafile=test_utils.SIGNING_CA)
        if hasattr(sslcontext_client, 'check_hostname'):
            sslcontext_client.check_hostname = True

        # incorrect server_hostname
        f_c = self.loop.create_connection(MyProto, host, port,
                                          ssl=sslcontext_client)

        # Allow for flexible libssl error messages.
        regex = re.compile(r"""(
            IP address mismatch, certificate is not valid for '127.0.0.1'   # OpenSSL
            |
            CERTIFICATE_VERIFY_FAILED                                       # AWS-LC
        )""", re.X)
        with mock.patch.object(self.loop, 'call_exception_handler'):
            with test_utils.disable_logger():
                with self.assertRaisesRegex(ssl.CertificateError, regex):
                    self.loop.run_until_complete(f_c)

            # close connection: wait until the server-side transport of the
            # failed handshake is closed as well, otherwise its socket may
            # still be open when the loop is closed (gh-159123).
            server.close()
            self.loop.run_until_complete(server.wait_closed())

        # transport is None because TLS ALERT aborted the handshake
        self.assertIsNone(proto.transport)

    @socket_helper.skip_unless_bind_unix_socket
    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_unix_server_ssl_verified(self):
        proto = MyProto(loop=self.loop)
        server, path = self._make_ssl_unix_server(
            lambda: proto, test_utils.SIGNED_CERTFILE)

        sslcontext_client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        sslcontext_client.options |= ssl.OP_NO_SSLv2
        sslcontext_client.verify_mode = ssl.CERT_REQUIRED
        sslcontext_client.load_verify_locations(cafile=test_utils.SIGNING_CA)
        if hasattr(sslcontext_client, 'check_hostname'):
            sslcontext_client.check_hostname = True

        # Connection succeeds with correct CA and server hostname.
        f_c = self.loop.create_unix_connection(MyProto, path,
                                               ssl=sslcontext_client,
                                               server_hostname='localhost')
        client, pr = self.loop.run_until_complete(f_c)
        self.loop.run_until_complete(proto.connected)

        # close connection
        proto.transport.close()
        client.close()
        server.close()
        self.loop.run_until_complete(proto.done)

    @unittest.skipIf(ssl is None, 'No ssl module')
    def test_create_server_ssl_verified(self):
        proto = MyProto(loop=self.loop)
        server, host, port = self._make_ssl_server(
            lambda: proto, test_utils.SIGNED_CERTFILE)

        sslcontext_client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        sslcontext_client.options |= ssl.OP_NO_SSLv2
        sslcontext_client.verify_mode = ssl.CERT_REQUIRED
        sslcontext_client.load_verify_locations(cafile=test_utils.SIGNING_CA)
        if hasattr(sslcontext_client, 'check_hostname'):
            sslcontext_client.check_hostname = True

        # Connection succeeds with correct CA and server hostname.
        f_c = self.loop.create_connection(MyProto, host, port,
                                          ssl=sslcontext_client,
                                          server_hostname='localhost')
        client, pr = self.loop.run_until_complete(f_c)
        self.loop.run_until_complete(proto.connected)

        # extra info is available
        self.check_ssl_extra_info(client, peername=(host, port),
                                  peercert=test_utils.PEERCERT)

        # close connection
        proto.transport.close()
        client.close()
        server.close()
        self.loop.run_until_complete(proto.done)

    def test_create_server_sock(self):
        proto = self.loop.create_future()

        class TestMyProto(MyProto):
            def connection_made(self, transport):
                super().connection_made(transport)
                proto.set_result(self)

        sock_ob = socket.create_server(('0.0.0.0', 0))

        f = self.loop.create_server(TestMyProto, sock=sock_ob)
        server = self.loop.run_until_complete(f)
        sock = server.sockets[0]
        self.assertEqual(sock.fileno(), sock_ob.fileno())

        host, port = sock.getsockname()
        self.assertEqual(host, '0.0.0.0')
        client = socket.socket()
        client.connect(('127.0.0.1', port))
        client.send(b'xxx')
        client.close()
        server.close()

    def test_create_server_addr_in_use(self):
        sock_ob = socket.create_server(('0.0.0.0', 0))

        f = self.loop.create_server(MyProto, sock=sock_ob)
        server = self.loop.run_until_complete(f)
        sock = server.sockets[0]
        host, port = sock.getsockname()

        f = self.loop.create_server(MyProto, host=host, port=port)
        with self.assertRaises(OSError) as cm:
            self.loop.run_until_complete(f)
        self.assertEqual(cm.exception.errno, errno.EADDRINUSE)

        server.close()

    @unittest.skipUnless(socket_helper.IPV6_ENABLED, 'IPv6 not supported or enabled')
    def test_create_server_dual_stack(self):
        f_proto = self.loop.create_future()

        class TestMyProto(MyProto):
            def connection_made(self, transport):
                super().connection_made(transport)
                f_proto.set_result(self)

        try_count = 0
        while True:
            try:
                port = socket_helper.find_unused_port()
                f = self.loop.create_server(TestMyProto, host=None, port=port)
                server = self.loop.run_until_complete(f)
            except OSError as ex:
                if ex.errno == errno.EADDRINUSE:
                    try_count += 1
                    self.assertGreaterEqual(5, try_count)
                    continue
                else:
                    raise
            else:
                break
        client = socket.socket()
        client.connect(('127.0.0.1', port))
        client.send(b'xxx')
        proto = self.loop.run_until_complete(f_proto)
        proto.transport.close()
        client.close()

        f_proto = self.loop.create_future()
        client = socket.socket(socket.AF_INET6)
        client.connect(('::1', port))
        client.send(b'xxx')
        proto = self.loop.run_until_complete(f_proto)
        proto.transport.close()
        client.close()

        server.close()

    @socket_helper.skip_if_tcp_blackhole
    def test_server_close(self):
        f = self.loop.create_server(MyProto, '0.0.0.0', 0)
        server = self.loop.run_until_complete(f)
        sock = server.sockets[0]
        host, port = sock.getsockname()

        client = socket.socket()
        client.connect(('127.0.0.1', port))
        client.send(b'xxx')
        client.close()

        server.close()

        client = socket.socket()
        self.assertRaises(
            ConnectionRefusedError, client.connect, ('127.0.0.1', port))
        client.close()

    def _test_create_datagram_endpoint(self, local_addr, family):
        class TestMyDatagramProto(MyDatagramProto):
            def __init__(inner_self):
                super().__init__(loop=self.loop)

            def datagram_received(self, data, addr):
                super().datagram_received(data, addr)
                self.transport.sendto(b'resp:'+data, addr)

        coro = self.loop.create_datagram_endpoint(
            TestMyDatagramProto, local_addr=local_addr, family=family)
        s_transport, server = self.loop.run_until_complete(coro)
        sockname = s_transport.get_extra_info('sockname')
        host, port = socket.getnameinfo(
            sockname, socket.NI_NUMERICHOST|socket.NI_NUMERICSERV)

        self.assertIsInstance(s_transport, asyncio.Transport)
        self.assertIsInstance(server, TestMyDatagramProto)
        self.assertEqual('INITIALIZED', server.state)
        self.assertIs(server.transport, s_transport)

        coro = self.loop.create_datagram_endpoint(
            lambda: MyDatagramProto(loop=self.loop),
            remote_addr=(host, port))
        transport, client = self.loop.run_until_complete(coro)

        self.assertIsInstance(transport, asyncio.Transport)
        self.assertIsInstance(client, MyDatagramProto)
        self.assertEqual('INITIALIZED', client.state)
        self.assertIs(client.transport, transport)

        transport.sendto(b'xxx')
        test_utils.run_until(self.loop, lambda: server.nbytes)
        self.assertEqual(3, server.nbytes)
        test_utils.run_until(self.loop, lambda: client.nbytes)

        # received
        self.assertEqual(8, client.nbytes)

        # extra info is available
        self.assertIsNotNone(transport.get_extra_info('sockname'))

        # close connection
        transport.close()
        self.loop.run_until_complete(client.done)
        self.assertEqual('CLOSED', client.state)
        server.transport.close()

    def test_create_datagram_endpoint(self):
        self._test_create_datagram_endpoint(('127.0.0.1', 0), socket.AF_INET)

    @unittest.skipUnless(socket_helper.IPV6_ENABLED, 'IPv6 not supported or enabled')
    def test_create_datagram_endpoint_ipv6(self):
        self._test_create_datagram_endpoint(('::1', 0), socket.AF_INET6)

    def test_create_datagram_endpoint_sock(self):
        sock = None
        local_address = ('127.0.0.1', 0)
        infos = self.loop.run_until_complete(
            self.loop.getaddrinfo(
                *local_address, type=socket.SOCK_DGRAM))
        for family, type, proto, cname, address in infos:
            try:
                sock = socket.socket(family=family, type=type, proto=proto)
                sock.setblocking(False)
                sock.bind(address)
            except:
                pass
            else:
                break
        else:
            self.fail('Can not create socket.')

        f = self.loop.create_datagram_endpoint(
            lambda: MyDatagramProto(loop=self.loop), sock=sock)
        tr, pr = self.loop.run_until_complete(f)
        self.assertIsInstance(tr, asyncio.Transport)
        self.assertIsInstance(pr, MyDatagramProto)
        tr.close()
        self.loop.run_until_complete(pr.done)

    def test_create_datagram_endpoint_sock_raw(self):
        if support.is_resource_enabled('netraw'):
            sock = socket.socket(
                socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
        else:
            sock = FakeRawSocket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(('127.0.0.1', 0))

        self.assertEqual(sock.type, socket.SOCK_RAW)
        with sock:
            f = self.loop.create_datagram_endpoint(
                lambda: MyDatagramProto(loop=self.loop), sock=sock)
            tr, pr = self.loop.run_until_complete(f)
            self.assertIsInstance(tr, asyncio.Transport)
            self.assertIsInstance(pr, MyDatagramProto)
            tr.close()
            self.loop.run_until_complete(pr.done)
            self.assertEqual(sock.fileno(), -1)

    def test_datagram_send_to_non_listening_address(self):
        # see:
        #   https://github.com/python/cpython/issues/91227
        #   https://github.com/python/cpython/issues/88906
        #   https://bugs.python.org/issue47071
        #   https://bugs.python.org/issue44743
        # The Proactor event loop would fail to receive datagram messages after
        # sending a message to an address that wasn't listening.
        loop = self.loop

        class Protocol(asyncio.DatagramProtocol):

            _received_datagram = None

            def connection_made(self, transport):
                self.errors = []
                self.error_received_event = loop.create_future()

            def datagram_received(self, data, addr):
                self._received_datagram.set_result(data)

            def error_received(self, exc):
                self.errors.append(exc)
                if not self.error_received_event.done():
                    self.error_received_event.set_result(None)

            async def wait_for_datagram_received(self):
                self._received_datagram = loop.create_future()
                result = await asyncio.wait_for(self._received_datagram, 10)
                self._received_datagram = None
                return result

        def create_socket():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setblocking(False)
            sock.bind(('127.0.0.1', 0))
            return sock

        socket_1 = create_socket()
        transport_1, protocol_1 = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=socket_1)
        )
        addr_1 = socket_1.getsockname()

        socket_2 = create_socket()
        transport_2, protocol_2 = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=socket_2)
        )
        addr_2 = socket_2.getsockname()

        # creating and immediately closing this to try to get an address that
        # is not listening
        socket_3 = create_socket()
        transport_3, protocol_3 = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=socket_3)
        )
        addr_3 = socket_3.getsockname()
        transport_3.abort()

        transport_1.sendto(b'a', addr=addr_2)
        self.assertEqual(loop.run_until_complete(
            protocol_2.wait_for_datagram_received()
        ), b'a')

        transport_2.sendto(b'b', addr=addr_1)
        self.assertEqual(loop.run_until_complete(
            protocol_1.wait_for_datagram_received()
        ), b'b')

        # this should send to an address that isn't listening
        transport_1.sendto(b'c', addr=addr_3)
        loop.run_until_complete(asyncio.sleep(0))

        # transport 1 should still be able to receive messages after sending to
        # an address that wasn't listening
        transport_2.sendto(b'd', addr=addr_1)
        self.assertEqual(loop.run_until_complete(
            protocol_1.wait_for_datagram_received()
        ), b'd')

        if sys.platform == 'win32':
            # The bad send to addr_3 should be surfaced to the protocol
            # via error_received() instead of being silently dropped,
            # while transport_1 keeps working as shown above.
            loop.run_until_complete(
                asyncio.wait_for(protocol_1.error_received_event, 10))
            self.assertTrue(protocol_1.errors)
            self.assertIsInstance(protocol_1.errors[0], ConnectionResetError)

        transport_1.close()
        transport_2.close()

    def test_datagram_write_error_resumes_paused_protocol(self):
        # See https://github.com/python/cpython/issues/156698: a
        # datagram write error must not strand data left in the write
        # buffer, nor leave a paused protocol paused forever.
        loop = self.loop

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport
                self.paused = False
                self.resumed = False
                self.errors = []
                self.error_received_event = loop.create_future()

            def pause_writing(self):
                self.paused = True

            def resume_writing(self):
                self.resumed = True

            def error_received(self, exc):
                self.errors.append(exc)
                if not self.error_received_event.done():
                    self.error_received_event.set_result(None)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.bind(('127.0.0.1', 0))
        transport, protocol = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=sock))
        addr = sock.getsockname()

        # A high water mark of 0 makes pausing deterministic whenever
        # anything is left in the write buffer.
        transport.set_write_buffer_limits(0)

        # The oversized datagram fails while it is in flight, and the
        # normal datagram behind it is left queued -- queuing is also
        # what trips pause_writing() at a high water mark of 0.
        transport.sendto(b'\x00' * 70000, addr)
        transport.sendto(b'queued', addr)

        loop.run_until_complete(
            asyncio.wait_for(protocol.error_received_event,
                             support.SHORT_TIMEOUT))
        self.assertTrue(protocol.errors)
        self.assertIsInstance(protocol.errors[0], OSError)

        # The write buffer must not be left stranded.
        test_utils.run_until(
            loop, lambda: transport.get_write_buffer_size() == 0)

        # A protocol that got paused must eventually be resumed too --
        # without requiring an unsolicited extra sendto() to un-stick it.
        if protocol.paused:
            test_utils.run_until(loop, lambda: protocol.resumed)

        transport.close()
        test_utils.run_briefly(loop)

    def test_datagram_write_error_reentrant_sendto(self):
        # See https://github.com/python/cpython/issues/156698: an
        # error_received() callback that sends more data synchronously
        # can itself schedule a new write. The write-loop restart scheduled
        # for the failed write must notice that and not try to start a
        # second, conflicting one.
        loop = self.loop
        unhandled = []
        loop.set_exception_handler(lambda loop, context: unhandled.append(context))

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport
                self.sent_extra = False
                self.errors = []
                self.done = loop.create_future()

            def datagram_received(self, data, addr):
                if not self.done.done():
                    self.done.set_result(None)

            def error_received(self, exc):
                self.errors.append(exc)
                if not self.sent_extra:
                    # Reentrantly kicks off another write while the
                    # failing one is still unwinding on the stack.
                    self.sent_extra = True
                    self.transport.sendto(b'extra', self.addr)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.bind(('127.0.0.1', 0))
        transport, protocol = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=sock))
        protocol.addr = addr = sock.getsockname()

        oversized = b'\x00' * 70000
        transport.sendto(oversized, addr)
        transport.sendto(b'queued', addr)

        # The 'extra' datagram sent from error_received() is delivered
        # back to the same socket; waiting for it proves the write loop
        # kept running instead of wedging or crashing.
        loop.run_until_complete(
            asyncio.wait_for(protocol.done, support.SHORT_TIMEOUT))

        test_utils.run_until(
            loop, lambda: transport.get_write_buffer_size() == 0)

        transport.close()
        test_utils.run_briefly(loop)

        self.assertTrue(protocol.errors)
        self.assertFalse(
            unhandled,
            f'unhandled exception in the write loop: {unhandled}')

    def test_datagram_close_flushes_queued_data(self):
        # See https://github.com/python/cpython/issues/156920: _conn_lost
        # used to mean "close() was requested" rather than "no more data
        # will be sent". Since add_done_callback() always defers an
        # already-completed write's callback with call_soon(), a sendto()
        # immediately followed by close() -- with no await in between --
        # leaves a write genuinely outstanding at close() time on every
        # platform, not just a slow one. Closing must let that write (and
        # anything queued behind it) drain and still call connection_lost(),
        # instead of tripping the "no more data will be sent" guard before
        # the drain has actually happened and hanging forever.
        loop = self.loop

        class Receiver(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.received = []

            def datagram_received(self, data, addr):
                self.received.append(data)

        recv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        recv_sock.setblocking(False)
        recv_sock.bind(('127.0.0.1', 0))
        recv_transport, receiver = loop.run_until_complete(
            loop.create_datagram_endpoint(Receiver, sock=recv_sock))
        addr = recv_sock.getsockname()

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.lost = loop.create_future()

            def connection_lost(self, exc):
                if not self.lost.done():
                    self.lost.set_result(exc)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.bind(('127.0.0.1', 0))
        transport, protocol = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=sock))

        # 'first' is still in flight (its completion callback hasn't run
        # yet) and 'second' is queued behind it when close() is called.
        transport.sendto(b'first', addr)
        transport.sendto(b'second', addr)
        transport.close()

        loop.run_until_complete(
            asyncio.wait_for(protocol.lost, support.SHORT_TIMEOUT))

        test_utils.run_until(
            loop, lambda: len(receiver.received) >= 2)
        self.assertEqual(sorted(receiver.received), [b'first', b'second'])

        recv_transport.close()
        test_utils.run_briefly(loop)

    def test_datagram_close_during_write_error_calls_connection_lost(self):
        # See https://github.com/python/cpython/issues/156920: if the
        # write that's outstanding when close() is called goes on to fail
        # (rather than succeed), the failure handler used to only re-schedule
        # the write loop when data was still queued behind it. If that
        # failing write was the last thing in the buffer, nothing re-scheduled
        # the loop, so the close() in progress never got to call
        # connection_lost() -- it hung forever instead of finishing once
        # the buffer was actually empty.
        loop = self.loop

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.lost = loop.create_future()
                self.errors = []

            def error_received(self, exc):
                self.errors.append(exc)

            def connection_lost(self, exc):
                if not self.lost.done():
                    self.lost.set_result(exc)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.bind(('127.0.0.1', 0))
        transport, protocol = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=sock))
        addr = sock.getsockname()

        # 'ok' is still in flight when close() is called; 'oversized' is
        # queued behind it and fails once it reaches the front of the
        # buffer, leaving the buffer empty right as the error is handled.
        oversized = b'\x00' * 70000
        transport.sendto(b'ok', addr)
        transport.sendto(oversized, addr)
        transport.close()

        loop.run_until_complete(
            asyncio.wait_for(protocol.lost, support.SHORT_TIMEOUT))
        self.assertTrue(protocol.errors)

    def test_datagram_write_error_close_from_callback(self):
        # See https://github.com/python/cpython/issues/156920: an
        # error_received() callback that closes the transport must still
        # result in connection_lost() being called eventually, instead of
        # leaving the transport hanging forever. Two failing writes are
        # used so that the first failure's error_received() call closes
        # the transport while the second is still queued (close() defers
        # to the write loop), and the second failure then empties the
        # buffer with self._closing already True and no write in flight
        # -- exercising the `self._closing` half of the
        # `if self._buffer or self._closing:` condition in _loop_writing.
        loop = self.loop

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport
                self.errors = []
                self.lost = loop.create_future()

            def error_received(self, exc):
                self.errors.append(exc)
                self.transport.close()

            def connection_lost(self, exc):
                if not self.lost.done():
                    self.lost.set_result(exc)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.bind(('127.0.0.1', 0))
        transport, protocol = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=sock))
        addr = sock.getsockname()

        oversized = b'\x00' * 70000
        transport.sendto(oversized, addr)
        transport.sendto(oversized, addr)

        loop.run_until_complete(
            asyncio.wait_for(protocol.lost, support.SHORT_TIMEOUT))
        self.assertEqual(len(protocol.errors), 2)

    def test_datagram_recvfrom_connection_reset_recovers(self):
        # gh-127057: a UDP socket that sent a datagram to an address that
        # wasn't listening can raise ConnectionResetError on a later
        # receive.  The transport must keep working afterwards.
        loop = self.loop

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport
                self.errors = []
                self.received = []
                self.datagram_received_event = loop.create_future()

            def error_received(self, exc):
                self.errors.append(exc)

            def datagram_received(self, data, addr):
                self.received.append(data)
                if not self.datagram_received_event.done():
                    self.datagram_received_event.set_result(None)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.bind(('127.0.0.1', 0))
        addr = sock.getsockname()

        # Bind and immediately close a second socket to get an address
        # that is guaranteed not to be listening.
        closed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        closed.bind(('127.0.0.1', 0))
        closed_addr = closed.getsockname()
        closed.close()

        # Trigger the error before the socket is wrapped in a transport,
        # so that the first read raises synchronously.
        sock.sendto(b'x', closed_addr)

        transport, protocol = loop.run_until_complete(
            loop.create_datagram_endpoint(Protocol, sock=sock))

        transport.sendto(b'ping', addr)
        loop.run_until_complete(asyncio.wait_for(
            protocol.datagram_received_event, support.SHORT_TIMEOUT))
        self.assertEqual(protocol.received, [b'ping'])

        if sys.platform == 'win32':
            # Other platforms don't report ICMP errors on an
            # unconnected UDP socket.
            self.assertEqual(len(protocol.errors), 1)
            self.assertIsInstance(protocol.errors[0], ConnectionResetError)

        transport.close()
        test_utils.run_briefly(loop)

    def test_internal_fds(self):
        loop = self.create_event_loop()
        if not isinstance(loop, selector_events.BaseSelectorEventLoop):
            loop.close()
            self.skipTest('loop is not a BaseSelectorEventLoop')

        self.assertEqual(1, loop._internal_fds)
        loop.close()
        self.assertEqual(0, loop._internal_fds)
        self.assertIsNone(loop._csock)
        self.assertIsNone(loop._ssock)

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    def test_read_pipe(self):
        proto = MyReadPipeProto(loop=self.loop)

        rpipe, wpipe = os.pipe()
        pipeobj = io.open(rpipe, 'rb', 1024)

        async def connect():
            t, p = await self.loop.connect_read_pipe(
                lambda: proto, pipeobj)
            self.assertIs(p, proto)
            self.assertIs(t, proto.transport)
            self.assertEqual(['INITIAL', 'CONNECTED'], proto.state)
            self.assertEqual(0, proto.nbytes)

        self.loop.run_until_complete(connect())

        os.write(wpipe, b'1')
        test_utils.run_until(self.loop, lambda: proto.nbytes >= 1)
        self.assertEqual(1, proto.nbytes)

        os.write(wpipe, b'2345')
        test_utils.run_until(self.loop, lambda: proto.nbytes >= 5)
        self.assertEqual(['INITIAL', 'CONNECTED'], proto.state)
        self.assertEqual(5, proto.nbytes)

        os.close(wpipe)
        self.loop.run_until_complete(proto.done)
        self.assertEqual(
            ['INITIAL', 'CONNECTED', 'EOF', 'CLOSED'], proto.state)
        # extra info is available
        self.assertIsNotNone(proto.transport.get_extra_info('pipe'))

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    def test_unclosed_pipe_transport(self):
        # This test reproduces the issue #314 on GitHub
        loop = self.create_event_loop()
        read_proto = MyReadPipeProto(loop=loop)
        write_proto = MyWritePipeProto(loop=loop)

        rpipe, wpipe = os.pipe()
        rpipeobj = io.open(rpipe, 'rb', 1024)
        wpipeobj = io.open(wpipe, 'w', 1024, encoding="utf-8")

        async def connect():
            read_transport, _ = await loop.connect_read_pipe(
                lambda: read_proto, rpipeobj)
            write_transport, _ = await loop.connect_write_pipe(
                lambda: write_proto, wpipeobj)
            return read_transport, write_transport

        # Run and close the loop without closing the transports
        read_transport, write_transport = loop.run_until_complete(connect())
        loop.close()

        # These 'repr' calls used to raise an AttributeError
        # See Issue #314 on GitHub
        self.assertIn('open', repr(read_transport))
        self.assertIn('open', repr(write_transport))

        # Clean up (avoid ResourceWarning)
        rpipeobj.close()
        wpipeobj.close()
        read_transport._pipe = None
        write_transport._pipe = None

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    @unittest.skipUnless(hasattr(os, 'openpty'), 'need os.openpty()')
    def test_read_pty_output(self):
        proto = MyReadPipeProto(loop=self.loop)

        master, slave = os.openpty()
        master_read_obj = io.open(master, 'rb', 0)

        async def connect():
            t, p = await self.loop.connect_read_pipe(lambda: proto,
                                                     master_read_obj)
            self.assertIs(p, proto)
            self.assertIs(t, proto.transport)
            self.assertEqual(['INITIAL', 'CONNECTED'], proto.state)
            self.assertEqual(0, proto.nbytes)

        self.loop.run_until_complete(connect())

        os.write(slave, b'1')
        test_utils.run_until(self.loop, lambda: proto.nbytes)
        self.assertEqual(1, proto.nbytes)

        os.write(slave, b'2345')
        test_utils.run_until(self.loop, lambda: proto.nbytes >= 5)
        self.assertEqual(['INITIAL', 'CONNECTED'], proto.state)
        self.assertEqual(5, proto.nbytes)

        os.close(slave)
        proto.transport.close()
        self.loop.run_until_complete(proto.done)
        self.assertEqual(
            ['INITIAL', 'CONNECTED', 'EOF', 'CLOSED'], proto.state)
        # extra info is available
        self.assertIsNotNone(proto.transport.get_extra_info('pipe'))

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    def test_write_pipe(self):
        rpipe, wpipe = os.pipe()
        pipeobj = io.open(wpipe, 'wb', 1024)

        proto = MyWritePipeProto(loop=self.loop)
        connect = self.loop.connect_write_pipe(lambda: proto, pipeobj)
        transport, p = self.loop.run_until_complete(connect)
        self.assertIs(p, proto)
        self.assertIs(transport, proto.transport)
        self.assertEqual('CONNECTED', proto.state)

        transport.write(b'1')

        data = bytearray()
        def reader(data):
            chunk = os.read(rpipe, 1024)
            data += chunk
            return len(data)

        test_utils.run_until(self.loop, lambda: reader(data) >= 1)
        self.assertEqual(b'1', data)

        transport.write(b'2345')
        test_utils.run_until(self.loop, lambda: reader(data) >= 5)
        self.assertEqual(b'12345', data)
        self.assertEqual('CONNECTED', proto.state)

        os.close(rpipe)

        # extra info is available
        self.assertIsNotNone(proto.transport.get_extra_info('pipe'))

        # close connection
        proto.transport.close()
        self.loop.run_until_complete(proto.done)
        self.assertEqual('CLOSED', proto.state)

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'requires os.mkfifo()')
    def test_write_named_fifo_unread_data(self):
        # gh-145030: on macOS and Solaris, the write end of a named FIFO
        # polls as readable while unread data sits in the FIFO, which made
        # the transport misinterpret the event as the reader hanging up
        # and close itself.
        path = os_helper.TESTFN
        os.mkfifo(path)
        self.assertNotEqual(os.stat(path).st_nlink, 0)
        self.addCleanup(os_helper.unlink, path)
        rfd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, rfd)
        wfd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        pipeobj = io.open(wfd, 'wb', 1024)

        proto = MyWritePipeProto(loop=self.loop)
        connect = self.loop.connect_write_pipe(lambda: proto, pipeobj)
        transport, p = self.loop.run_until_complete(connect)
        self.assertIs(p, proto)
        self.assertEqual('CONNECTED', proto.state)

        transport.write(b'1')
        # Iterate the event loop while the data stays unread in the FIFO;
        # the transport must not detect a false disconnection.
        for _ in range(10):
            test_utils.run_briefly(self.loop)
        self.assertEqual('CONNECTED', proto.state)
        self.assertFalse(transport.is_closing())
        self.assertEqual(b'1', os.read(rfd, 1024))

        transport.write(b'2345')
        for _ in range(10):
            test_utils.run_briefly(self.loop)
        self.assertEqual('CONNECTED', proto.state)
        self.assertEqual(b'2345', os.read(rfd, 1024))

        transport.close()
        self.loop.run_until_complete(proto.done)
        self.assertEqual('CLOSED', proto.state)

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    def test_write_pipe_disconnect_on_close(self):
        rsock, wsock = socket.socketpair()
        rsock.setblocking(False)
        pipeobj = io.open(wsock.detach(), 'wb', 1024)

        proto = MyWritePipeProto(loop=self.loop)
        connect = self.loop.connect_write_pipe(lambda: proto, pipeobj)
        transport, p = self.loop.run_until_complete(connect)
        self.assertIs(p, proto)
        self.assertIs(transport, proto.transport)
        self.assertEqual('CONNECTED', proto.state)

        transport.write(b'1')
        data = self.loop.run_until_complete(self.loop.sock_recv(rsock, 1024))
        self.assertEqual(b'1', data)

        rsock.close()

        self.loop.run_until_complete(proto.done)
        self.assertEqual('CLOSED', proto.state)

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    @unittest.skipUnless(hasattr(os, 'openpty'), 'need os.openpty()')
    # select, poll and kqueue don't support character devices (PTY) on Mac OS X
    # older than 10.6 (Snow Leopard)
    @support.requires_mac_ver(10, 6)
    def test_write_pty(self):
        master, slave = os.openpty()
        slave_write_obj = io.open(slave, 'wb', 0)

        proto = MyWritePipeProto(loop=self.loop)
        connect = self.loop.connect_write_pipe(lambda: proto, slave_write_obj)
        transport, p = self.loop.run_until_complete(connect)
        self.assertIs(p, proto)
        self.assertIs(transport, proto.transport)
        self.assertEqual('CONNECTED', proto.state)

        transport.write(b'1')

        data = bytearray()
        def reader(data):
            chunk = os.read(master, 1024)
            data += chunk
            return len(data)

        test_utils.run_until(self.loop, lambda: reader(data) >= 1,
                             timeout=support.SHORT_TIMEOUT)
        self.assertEqual(b'1', data)

        transport.write(b'2345')
        test_utils.run_until(self.loop, lambda: reader(data) >= 5,
                             timeout=support.SHORT_TIMEOUT)
        self.assertEqual(b'12345', data)
        self.assertEqual('CONNECTED', proto.state)

        os.close(master)

        # extra info is available
        self.assertIsNotNone(proto.transport.get_extra_info('pipe'))

        # close connection
        proto.transport.close()
        self.loop.run_until_complete(proto.done)
        self.assertEqual('CLOSED', proto.state)

    @unittest.skipUnless(sys.platform != 'win32',
                         "Don't support pipes for Windows")
    @unittest.skipUnless(hasattr(os, 'openpty'), 'need os.openpty()')
    # select, poll and kqueue don't support character devices (PTY) on Mac OS X
    # older than 10.6 (Snow Leopard)
    @support.requires_mac_ver(10, 6)
    def test_bidirectional_pty(self):
        master, read_slave = os.openpty()
        write_slave = os.dup(read_slave)
        tty.setraw(read_slave)

        slave_read_obj = io.open(read_slave, 'rb', 0)
        read_proto = MyReadPipeProto(loop=self.loop)
        read_connect = self.loop.connect_read_pipe(lambda: read_proto,
                                                   slave_read_obj)
        read_transport, p = self.loop.run_until_complete(read_connect)
        self.assertIs(p, read_proto)
        self.assertIs(read_transport, read_proto.transport)
        self.assertEqual(['INITIAL', 'CONNECTED'], read_proto.state)
        self.assertEqual(0, read_proto.nbytes)


        slave_write_obj = io.open(write_slave, 'wb', 0)
        write_proto = MyWritePipeProto(loop=self.loop)
        write_connect = self.loop.connect_write_pipe(lambda: write_proto,
                                                     slave_write_obj)
        write_transport, p = self.loop.run_until_complete(write_connect)
        self.assertIs(p, write_proto)
        self.assertIs(write_transport, write_proto.transport)
        self.assertEqual('CONNECTED', write_proto.state)

        data = bytearray()
        def reader(data):
            chunk = os.read(master, 1024)
            data += chunk
            return len(data)

        write_transport.write(b'1')
        test_utils.run_until(self.loop, lambda: reader(data) >= 1,
                             timeout=support.SHORT_TIMEOUT)
        self.assertEqual(b'1', data)
        self.assertEqual(['INITIAL', 'CONNECTED'], read_proto.state)
        self.assertEqual('CONNECTED', write_proto.state)

        os.write(master, b'a')
        test_utils.run_until(self.loop, lambda: read_proto.nbytes >= 1,
                             timeout=support.SHORT_TIMEOUT)
        self.assertEqual(['INITIAL', 'CONNECTED'], read_proto.state)
        self.assertEqual(1, read_proto.nbytes)
        self.assertEqual('CONNECTED', write_proto.state)

        write_transport.write(b'2345')
        test_utils.run_until(self.loop, lambda: reader(data) >= 5,
                             timeout=support.SHORT_TIMEOUT)
        self.assertEqual(b'12345', data)
        self.assertEqual(['INITIAL', 'CONNECTED'], read_proto.state)
        self.assertEqual('CONNECTED', write_proto.state)

        os.write(master, b'bcde')
        test_utils.run_until(self.loop, lambda: read_proto.nbytes >= 5,
                             timeout=support.SHORT_TIMEOUT)
        self.assertEqual(['INITIAL', 'CONNECTED'], read_proto.state)
        self.assertEqual(5, read_proto.nbytes)
        self.assertEqual('CONNECTED', write_proto.state)

        os.close(master)

        read_transport.close()
        self.loop.run_until_complete(read_proto.done)
        self.assertEqual(
            ['INITIAL', 'CONNECTED', 'EOF', 'CLOSED'], read_proto.state)

        write_transport.close()
        self.loop.run_until_complete(write_proto.done)
        self.assertEqual('CLOSED', write_proto.state)

    def test_prompt_cancellation(self):
        r, w = socket.socketpair()
        r.setblocking(False)
        f = self.loop.create_task(self.loop.sock_recv(r, 1))
        ov = getattr(f, 'ov', None)
        if ov is not None:
            self.assertTrue(ov.pending)

        async def main():
            try:
                self.loop.call_soon(f.cancel)
                await f
            except asyncio.CancelledError:
                res = 'cancelled'
            else:
                res = None
            finally:
                self.loop.stop()
            return res

        t = self.loop.create_task(main())
        self.loop.run_forever()

        self.assertEqual(t.result(), 'cancelled')
        self.assertRaises(asyncio.CancelledError, f.result)
        if ov is not None:
            self.assertFalse(ov.pending)
        self.loop._stop_serving(r)

        r.close()
        w.close()

    def test_timeout_rounding(self):
        def _run_once():
            self.loop._run_once_counter += 1
            orig_run_once()

        orig_run_once = self.loop._run_once
        self.loop._run_once_counter = 0
        self.loop._run_once = _run_once

        async def wait():
            await asyncio.sleep(1e-2)
            await asyncio.sleep(1e-4)
            await asyncio.sleep(1e-6)
            await asyncio.sleep(1e-8)
            await asyncio.sleep(1e-10)

        self.loop.run_until_complete(wait())
        # The ideal number of call is 12, but on some platforms, the selector
        # may sleep at little bit less than timeout depending on the resolution
        # of the clock used by the kernel. Tolerate a few useless calls on
        # these platforms.
        self.assertLessEqual(self.loop._run_once_counter, 20,
            {'clock_resolution': constants.CLOCK_RESOLUTION,
             'selector': self.loop._selector.__class__.__name__})

    def test_remove_fds_after_closing(self):
        loop = self.create_event_loop()
        callback = lambda: None
        r, w = socket.socketpair()
        self.addCleanup(r.close)
        self.addCleanup(w.close)
        loop.add_reader(r, callback)
        loop.add_writer(w, callback)
        loop.close()
        self.assertFalse(loop.remove_reader(r))
        self.assertFalse(loop.remove_writer(w))

    def test_add_fds_after_closing(self):
        loop = self.create_event_loop()
        callback = lambda: None
        r, w = socket.socketpair()
        self.addCleanup(r.close)
        self.addCleanup(w.close)
        loop.close()
        with self.assertRaises(RuntimeError):
            loop.add_reader(r, callback)
        with self.assertRaises(RuntimeError):
            loop.add_writer(w, callback)

    def test_close_running_event_loop(self):
        async def close_loop(loop):
            self.loop.close()

        coro = close_loop(self.loop)
        with self.assertRaises(RuntimeError):
            self.loop.run_until_complete(coro)

    def test_close(self):
        self.loop.close()

        async def test():
            pass

        func = lambda: False
        coro = test()
        self.addCleanup(coro.close)

        # operation blocked when the loop is closed
        with self.assertRaises(RuntimeError):
            self.loop.run_forever()
        with self.assertRaises(RuntimeError):
            fut = self.loop.create_future()
            self.loop.run_until_complete(fut)
        with self.assertRaises(RuntimeError):
            self.loop.call_soon(func)
        with self.assertRaises(RuntimeError):
            self.loop.call_soon_threadsafe(func)
        with self.assertRaises(RuntimeError):
            self.loop.call_later(1.0, func)
        with self.assertRaises(RuntimeError):
            self.loop.call_at(self.loop.time() + .0, func)
        with self.assertRaises(RuntimeError):
            self.loop.create_task(coro)
        with self.assertRaises(RuntimeError):
            self.loop.add_signal_handler(signal.SIGTERM, func)

        # run_in_executor test is tricky: the method is a coroutine,
        # but run_until_complete cannot be called on closed loop.
        # Thus iterate once explicitly.
        with self.assertRaises(RuntimeError):
            it = self.loop.run_in_executor(None, func).__await__()
            next(it)


class SubprocessTestsMixin:

    def check_terminated(self, returncode):
        if sys.platform == 'win32':
            self.assertIsInstance(returncode, int)
            # expect 1 but sometimes get 0
        else:
            self.assertEqual(-signal.SIGTERM, returncode)

    def check_killed(self, returncode):
        if sys.platform == 'win32':
            self.assertIsInstance(returncode, int)
            # expect 1 but sometimes get 0
        else:
            self.assertEqual(-signal.SIGKILL, returncode)

    @support.requires_subprocess()
    def test_subprocess_exec(self):
        prog = os.path.join(os.path.dirname(__file__), 'echo.py')

        connect = self.loop.subprocess_exec(
                        functools.partial(MySubprocessProtocol, self.loop),
                        sys.executable, prog)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)
        self.assertEqual('CONNECTED', proto.state)

        stdin = transp.get_pipe_transport(0)
        stdin.write(b'Python The Winner')
        self.loop.run_until_complete(proto.got_data[1].wait())
        with test_utils.disable_logger():
            transp.close()
        self.loop.run_until_complete(proto.completed)
        self.check_killed(proto.returncode)
        self.assertEqual(b'Python The Winner', proto.data[1])

    @support.requires_subprocess()
    def test_subprocess_interactive(self):
        prog = os.path.join(os.path.dirname(__file__), 'echo.py')

        connect = self.loop.subprocess_exec(
                        functools.partial(MySubprocessProtocol, self.loop),
                        sys.executable, prog)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)
        self.assertEqual('CONNECTED', proto.state)

        stdin = transp.get_pipe_transport(0)
        stdin.write(b'Python ')
        self.loop.run_until_complete(proto.got_data[1].wait())
        proto.got_data[1].clear()
        self.assertEqual(b'Python ', proto.data[1])

        stdin.write(b'The Winner')
        self.loop.run_until_complete(proto.got_data[1].wait())
        self.assertEqual(b'Python The Winner', proto.data[1])

        with test_utils.disable_logger():
            transp.close()
        self.loop.run_until_complete(proto.completed)
        self.check_killed(proto.returncode)

    @support.requires_subprocess()
    def test_subprocess_shell(self):
        connect = self.loop.subprocess_shell(
                        functools.partial(MySubprocessProtocol, self.loop),
                        'echo Python')
        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)

        transp.get_pipe_transport(0).close()
        self.loop.run_until_complete(proto.completed)
        self.assertEqual(0, proto.returncode)
        self.assertTrue(all(f.done() for f in proto.disconnects.values()))
        self.assertEqual(proto.data[1].rstrip(b'\r\n'), b'Python')
        self.assertEqual(proto.data[2], b'')
        transp.close()

    @support.requires_subprocess()
    def test_subprocess_exitcode(self):
        connect = self.loop.subprocess_shell(
                        functools.partial(MySubprocessProtocol, self.loop),
                        'exit 7', stdin=None, stdout=None, stderr=None)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.completed)
        self.assertEqual(7, proto.returncode)
        transp.close()

    @support.requires_subprocess()
    def test_subprocess_close_after_finish(self):
        connect = self.loop.subprocess_shell(
                        functools.partial(MySubprocessProtocol, self.loop),
                        'exit 7', stdin=None, stdout=None, stderr=None)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.assertIsNone(transp.get_pipe_transport(0))
        self.assertIsNone(transp.get_pipe_transport(1))
        self.assertIsNone(transp.get_pipe_transport(2))
        self.loop.run_until_complete(proto.completed)
        self.assertEqual(7, proto.returncode)
        self.assertIsNone(transp.close())

    @support.requires_subprocess()
    def test_subprocess_kill(self):
        prog = os.path.join(os.path.dirname(__file__), 'echo.py')

        connect = self.loop.subprocess_exec(
                        functools.partial(MySubprocessProtocol, self.loop),
                        sys.executable, prog)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)

        transp.kill()
        self.loop.run_until_complete(proto.completed)
        self.check_killed(proto.returncode)
        transp.close()

    @support.requires_subprocess()
    def test_subprocess_terminate(self):
        prog = os.path.join(os.path.dirname(__file__), 'echo.py')

        connect = self.loop.subprocess_exec(
                        functools.partial(MySubprocessProtocol, self.loop),
                        sys.executable, prog)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)

        transp.terminate()
        self.loop.run_until_complete(proto.completed)
        self.check_terminated(proto.returncode)
        transp.close()

    @unittest.skipIf(sys.platform == 'win32', "Don't have SIGHUP")
    @support.requires_subprocess()
    def test_subprocess_send_signal(self):
        # bpo-31034: Make sure that we get the default signal handler (killing
        # the process). The parent process may have decided to ignore SIGHUP,
        # and signal handlers are inherited.
        old_handler = signal.signal(signal.SIGHUP, signal.SIG_DFL)
        try:
            prog = os.path.join(os.path.dirname(__file__), 'echo.py')

            connect = self.loop.subprocess_exec(
                            functools.partial(MySubprocessProtocol, self.loop),
                            sys.executable, prog)


            transp, proto = self.loop.run_until_complete(connect)
            self.assertIsInstance(proto, MySubprocessProtocol)
            self.loop.run_until_complete(proto.connected)

            transp.send_signal(signal.SIGHUP)
            self.loop.run_until_complete(proto.completed)
            self.assertEqual(-signal.SIGHUP, proto.returncode)
            transp.close()
        finally:
            signal.signal(signal.SIGHUP, old_handler)

    @support.requires_subprocess()
    def test_subprocess_stderr(self):
        prog = os.path.join(os.path.dirname(__file__), 'echo2.py')

        connect = self.loop.subprocess_exec(
                        functools.partial(MySubprocessProtocol, self.loop),
                        sys.executable, prog)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)

        stdin = transp.get_pipe_transport(0)
        stdin.write(b'test')

        self.loop.run_until_complete(proto.completed)

        transp.close()
        self.assertEqual(b'OUT:test', proto.data[1])
        self.assertStartsWith(proto.data[2], b'ERR:test')
        self.assertEqual(0, proto.returncode)

    @support.requires_subprocess()
    def test_subprocess_stderr_redirect_to_stdout(self):
        prog = os.path.join(os.path.dirname(__file__), 'echo2.py')

        connect = self.loop.subprocess_exec(
                        functools.partial(MySubprocessProtocol, self.loop),
                        sys.executable, prog, stderr=subprocess.STDOUT)


        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)

        stdin = transp.get_pipe_transport(0)
        self.assertIsNotNone(transp.get_pipe_transport(1))
        self.assertIsNone(transp.get_pipe_transport(2))

        stdin.write(b'test')
        self.loop.run_until_complete(proto.completed)
        self.assertStartsWith(proto.data[1], b'OUT:testERR:test')
        self.assertEqual(b'', proto.data[2])

        transp.close()
        self.assertEqual(0, proto.returncode)

    @support.requires_subprocess()
    def test_subprocess_close_client_stream(self):
        prog = os.path.join(os.path.dirname(__file__), 'echo3.py')

        connect = self.loop.subprocess_exec(
                        functools.partial(MySubprocessProtocol, self.loop),
                        sys.executable, prog)

        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.connected)

        stdin = transp.get_pipe_transport(0)
        stdout = transp.get_pipe_transport(1)
        stdin.write(b'test')
        self.loop.run_until_complete(proto.got_data[1].wait())
        self.assertEqual(b'OUT:test', proto.data[1])

        stdout.close()
        self.loop.run_until_complete(proto.disconnects[1])
        stdin.write(b'xxx')
        self.loop.run_until_complete(proto.got_data[2].wait())
        if sys.platform != 'win32':
            self.assertEqual(b'ERR:BrokenPipeError', proto.data[2])
        else:
            # After closing the read-end of a pipe, writing to the
            # write-end using os.write() fails with errno==EINVAL and
            # GetLastError()==ERROR_INVALID_NAME on Windows!?!  (Using
            # WriteFile() we get ERROR_BROKEN_PIPE as expected.)
            self.assertEqual(b'ERR:OSError', proto.data[2])
        with test_utils.disable_logger():
            transp.close()
        self.loop.run_until_complete(proto.completed)
        self.check_killed(proto.returncode)

    @support.requires_subprocess()
    def test_subprocess_wait_no_same_group(self):
        # start the new process in a new session
        connect = self.loop.subprocess_shell(
                        functools.partial(MySubprocessProtocol, self.loop),
                        'exit 7', stdin=None, stdout=None, stderr=None,
                        start_new_session=True)
        transp, proto = self.loop.run_until_complete(connect)
        self.assertIsInstance(proto, MySubprocessProtocol)
        self.loop.run_until_complete(proto.completed)
        self.assertEqual(7, proto.returncode)
        transp.close()

    @support.requires_subprocess()
    def test_subprocess_exec_invalid_args(self):
        async def connect(**kwds):
            await self.loop.subprocess_exec(
                asyncio.SubprocessProtocol,
                'pwd', **kwds)

        with self.assertRaises(ValueError):
            self.loop.run_until_complete(connect(universal_newlines=True))
        with self.assertRaises(ValueError):
            self.loop.run_until_complete(connect(bufsize=4096))
        with self.assertRaises(ValueError):
            self.loop.run_until_complete(connect(shell=True))

    @support.requires_subprocess()
    def test_subprocess_shell_invalid_args(self):

        async def connect(cmd=None, **kwds):
            if not cmd:
                cmd = 'pwd'
            await self.loop.subprocess_shell(
                asyncio.SubprocessProtocol,
                cmd, **kwds)

        with self.assertRaises(ValueError):
            self.loop.run_until_complete(connect(['ls', '-l']))
        with self.assertRaises(ValueError):
            self.loop.run_until_complete(connect(universal_newlines=True))
        with self.assertRaises(ValueError):
            self.loop.run_until_complete(connect(bufsize=4096))
        with self.assertRaises(ValueError):
            self.loop.run_until_complete(connect(shell=False))


class ReaderWriterTestsMixin:
    # Behaviour of add_reader() and add_writer() shared by all event loops
    # that implement them (gh-81554).

    def assertNoFdRegistrations(self):
        # Only the loop's self-pipe is left
        fds = {key.fd for key in self.loop._selector.get_map().values()}
        self.assertEqual(fds, {self.loop._ssock.fileno()})

    def socketpair(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.setblocking(False)
        b.setblocking(False)
        return a, b

    def fill_send_buffer(self, sock):
        try:
            while True:
                sock.send(b'x' * 65536)
        except BlockingIOError:
            pass

    def drain(self, sock):
        try:
            while sock.recv(65536):
                pass
        except BlockingIOError:
            pass

    def run_briefly(self, n=10):
        for _ in range(n):
            test_utils.run_briefly(self.loop)

    def test_reader_level_triggered(self):
        a, b = self.socketpair()
        calls = []
        self.loop.add_reader(a, calls.append, None)
        self.run_briefly()
        self.assertEqual(calls, [])

        b.send(b'data')
        test_utils.run_until(self.loop, lambda: calls)
        # The data was not consumed: the reader keeps being called
        test_utils.run_until(self.loop, lambda: len(calls) >= 3)

        self.assertTrue(self.loop.remove_reader(a))
        self.assertFalse(self.loop.remove_reader(a))
        del calls[:]
        self.run_briefly()
        self.assertEqual(calls, [])
        self.assertNoFdRegistrations()

    def test_reader_called_in_iteration_that_sees_it(self):
        # Like the selector event loop, the reader runs in the loop iteration
        # that finds the socket ready, not in a later one.
        a, b = self.socketpair()
        b.send(b'x')
        iterations = 0
        seen = []

        def tick():
            nonlocal iterations
            iterations += 1
            if not seen:
                self.loop.call_soon(tick)

        def reader():
            seen.append(iterations)
            a.recv(1)

        self.loop.call_soon(tick)
        self.loop.add_reader(a, reader)
        test_utils.run_until(self.loop, lambda: seen)
        self.loop.remove_reader(a)
        self.assertEqual(seen, [1])

    def test_reader_no_spurious_call_after_draining(self):
        a, b = self.socketpair()
        received = []
        spurious = []

        def reader():
            try:
                received.append(a.recv(1024))
            except BlockingIOError:
                spurious.append(None)

        self.loop.add_reader(a, reader)
        for i in range(5):
            b.send(b'%d' % i)
            test_utils.run_until(self.loop, lambda: len(received) > i)
            self.run_briefly()
        self.loop.remove_reader(a)
        self.assertEqual(b''.join(received), b'01234')
        self.assertEqual(spurious, [])

    def test_reader_eof(self):
        a, b = self.socketpair()
        got = []

        def reader():
            got.append(a.recv(1024))
            if not got[-1]:
                self.loop.remove_reader(a)

        self.loop.add_reader(a, reader)
        b.send(b'abc')
        b.close()
        test_utils.run_until(self.loop, lambda: got and got[-1] == b'')
        self.assertEqual(b''.join(got), b'abc')

    def test_reader_listening_socket(self):
        with socket.create_server((socket_helper.HOST, 0)) as server:
            server.setblocking(False)
            accepted = []

            def reader():
                conn, _ = server.accept()
                accepted.append(conn)
                self.loop.remove_reader(server)

            self.loop.add_reader(server, reader)
            with socket.create_connection(server.getsockname()):
                test_utils.run_until(self.loop, lambda: accepted)
            accepted[0].close()

    def test_writer_waits_for_buffer_space(self):
        a, b = self.socketpair()
        self.fill_send_buffer(b)
        called = []
        self.loop.add_writer(b, called.append, None)
        self.run_briefly()
        self.assertEqual(called, [])

        self.loop.add_reader(a, self.drain, a)
        test_utils.run_until(self.loop, lambda: called)
        self.loop.remove_reader(a)
        self.loop.remove_writer(b)

    def test_writer_connect(self):
        with socket.create_server((socket_helper.HOST, 0)) as server:
            sock = socket.socket()
            self.addCleanup(sock.close)
            sock.setblocking(False)
            try:
                sock.connect(server.getsockname())
            except BlockingIOError:
                pass
            called = []
            self.loop.add_writer(sock, called.append, None)
            test_utils.run_until(self.loop, lambda: called)
            self.loop.remove_writer(sock)
            self.assertEqual(sock.getsockopt(socket.SOL_SOCKET,
                                             socket.SO_ERROR), 0)

    def test_reader_and_writer_same_socket(self):
        a, b = self.socketpair()
        self.fill_send_buffer(a)
        reads = []
        writes = []
        self.loop.add_reader(a, reads.append, None)
        self.loop.add_writer(a, writes.append, None)
        self.run_briefly()
        self.assertEqual((reads, writes), ([], []))

        b.send(b'x')
        test_utils.run_until(self.loop, lambda: reads)
        self.assertEqual(writes, [])

        # Removing the reader keeps the writer registered
        self.assertTrue(self.loop.remove_reader(a))
        self.loop.add_reader(b, self.drain, b)
        test_utils.run_until(self.loop, lambda: writes)
        self.assertTrue(self.loop.remove_writer(a))
        self.assertTrue(self.loop.remove_reader(b))
        self.assertNoFdRegistrations()

    def test_remove_writer_keeps_reader(self):
        a, b = self.socketpair()
        self.fill_send_buffer(a)
        reads = []
        writes = []
        self.loop.add_reader(a, lambda: reads.append(a.recv(100)))
        self.loop.add_writer(a, writes.append, None)
        self.run_briefly()
        self.assertEqual((reads, writes), ([], []))

        self.assertTrue(self.loop.remove_writer(a))
        b.send(b'x')
        test_utils.run_until(self.loop, lambda: reads)
        self.assertEqual(reads, [b'x'])
        self.assertEqual(writes, [])

        # The writer can be added back
        self.loop.add_reader(b, self.drain, b)
        self.loop.add_writer(a, writes.append, None)
        test_utils.run_until(self.loop, lambda: writes)
        self.assertTrue(self.loop.remove_writer(a))
        self.assertTrue(self.loop.remove_reader(a))
        self.assertTrue(self.loop.remove_reader(b))
        self.assertNoFdRegistrations()

    def test_remove_writer_or_reader_not_registered(self):
        # removing one of the two callbacks on a registered socket, when
        # that particular callback was never added, returns False without
        # disturbing the one that is registered.
        a, b = self.socketpair()
        self.loop.add_reader(a, lambda: None)
        self.assertFalse(self.loop.remove_writer(a))
        self.assertTrue(self.loop.remove_reader(a))
        self.assertNoFdRegistrations()

        self.loop.add_writer(a, lambda: None)
        self.assertFalse(self.loop.remove_reader(a))
        self.assertTrue(self.loop.remove_writer(a))
        self.assertNoFdRegistrations()

    def test_many_readers(self):
        pairs = [self.socketpair() for _ in range(5)]
        received = []

        def reader(sock):
            received.append(sock.recv(100))

        for _ in range(2):
            del received[:]
            for a, b in pairs:
                self.loop.add_reader(a, reader, a)
            for i, (a, b) in enumerate(pairs):
                b.send(b'%d' % i)
            test_utils.run_until(self.loop, lambda: len(received) == 5)
            self.run_briefly()
            self.assertEqual(sorted(received), [b'0', b'1', b'2', b'3', b'4'])

            # All can be removed, and then added again
            for a, b in pairs:
                self.assertTrue(self.loop.remove_reader(a))
            self.assertNoFdRegistrations()

    def test_add_reader_replaces_callback(self):
        a, b = self.socketpair()
        first = []
        second = []
        self.loop.add_reader(a, first.append, None)
        self.loop.add_reader(a, second.append, None)
        b.send(b'x')
        test_utils.run_until(self.loop, lambda: second)
        self.assertEqual(first, [])
        self.loop.remove_reader(a)

    def test_remove_reader_from_writer_callback(self):
        a, b = self.socketpair()
        reads = []

        def writer():
            self.loop.remove_reader(a)
            self.loop.remove_writer(a)

        b.send(b'x')
        self.loop.add_reader(a, reads.append, None)
        self.loop.add_writer(a, writer)
        self.run_briefly()
        self.assertLessEqual(len(reads), 1)
        self.assertNoFdRegistrations()

    def test_remove_closed_socket(self):
        a, b = self.socketpair()
        self.loop.add_reader(a, lambda: None)
        a.close()
        self.assertTrue(self.loop.remove_reader(a))
        self.run_briefly()
        self.assertNoFdRegistrations()
        # Once it is no longer registered, a closed file object cannot be
        # looked up any more
        with self.assertRaisesRegex(ValueError, "Invalid file descriptor"):
            self.loop.remove_reader(a)

    def test_socket_used_by_transport(self):
        a, b = self.socketpair()
        transport, _ = self.loop.run_until_complete(
            self.loop.connect_accepted_socket(asyncio.Protocol, a))

        def cb():
            pass

        msg = 'is used by transport'
        with self.assertRaisesRegex(RuntimeError, msg):
            self.loop.add_reader(a, cb)
        with self.assertRaisesRegex(RuntimeError, msg):
            self.loop.add_writer(a, cb)
        with self.assertRaisesRegex(RuntimeError, msg):
            self.loop.remove_reader(a)
        with self.assertRaisesRegex(RuntimeError, msg):
            self.loop.remove_writer(a)

        # Once the transport is closing, the socket is not refused any more
        transport.close()
        self.assertFalse(self.loop.remove_reader(a))
        self.assertFalse(self.loop.remove_writer(a))
        self.run_briefly()
        self.assertNoFdRegistrations()

    def test_transport_replaces_reader(self):
        # A reader registered before a transport is created for the socket
        # is replaced by the transport: it is not called any more, even
        # while the transport is paused and data is pending.
        a, b = self.socketpair()
        calls = []
        self.loop.add_reader(a, calls.append, None)
        transport, _ = self.loop.run_until_complete(
            self.loop.connect_accepted_socket(asyncio.Protocol, a))
        transport.pause_reading()
        b.send(b'data')
        self.run_briefly()
        self.assertEqual(calls, [])

        transport.close()
        self.run_briefly()
        self.assertEqual(calls, [])
        self.assertNoFdRegistrations()

    def test_cancelled_reader_handle_is_removed(self):
        # A reader whose handle was cancelled directly is removed when its
        # file descriptor becomes readable, rather than left registered (and
        # polled in a busy loop).
        a, b = self.socketpair()
        calls = []
        handle = self.loop._add_reader(a, calls.append, None)
        handle.cancel()
        b.send(b'data')

        def removed():
            try:
                self.assertNoFdRegistrations()
            except AssertionError:
                return False
            return True

        test_utils.run_until(self.loop, removed)
        self.assertEqual(calls, [])
        self.assertFalse(self.loop.remove_reader(a))

    def test_cancelled_writer_handle_is_removed(self):
        # The mirror image of test_cancelled_reader_handle_is_removed(): a
        # writer whose handle was cancelled directly is removed when its
        # file descriptor becomes writable, rather than left registered
        # (and polled in a busy loop).
        a, b = self.socketpair()
        self.fill_send_buffer(b)
        calls = []
        handle = self.loop._add_writer(b, calls.append, None)
        handle.cancel()
        self.drain(a)  # frees up b's send buffer, making it writable again

        def removed():
            try:
                self.assertNoFdRegistrations()
            except AssertionError:
                return False
            return True

        test_utils.run_until(self.loop, removed)
        self.assertEqual(calls, [])
        self.assertFalse(self.loop.remove_writer(b))

    def test_server_replaces_reader(self):
        # Likewise, a server replaces a reader registered before for its
        # listening socket: the reader is not called for new connections.
        listener = socket.create_server((socket_helper.HOST, 0))
        self.addCleanup(listener.close)
        calls = []
        self.loop.add_reader(listener, calls.append, None)
        connected = []

        class Proto(asyncio.Protocol):
            def connection_made(self, transport):
                connected.append(transport)
                transport.close()

        server = self.loop.run_until_complete(
            self.loop.create_server(Proto, sock=listener))
        with socket.create_connection(listener.getsockname()):
            test_utils.run_until(self.loop, lambda: connected)
        self.assertEqual(calls, [])

        server.close()
        self.loop.run_until_complete(server.wait_closed())
        self.assertNoFdRegistrations()

    def test_writer_woken_by_failed_connect(self):
        # As with select(), a connect() which fails makes the socket
        # writable, so that the writer can find out the error.
        # Nothing is bound to the port, so the connection is refused.  (macOS
        # drops a connection to a socket which is bound but not listening.)
        port = socket_helper.find_unused_port()
        sock = socket.socket()
        self.addCleanup(sock.close)
        sock.setblocking(False)
        with self.assertRaises(BlockingIOError):
            sock.connect((socket_helper.HOST, port))
        calls = []
        self.loop.add_writer(sock, calls.append, None)
        test_utils.run_until(self.loop, lambda: calls)
        self.assertTrue(self.loop.remove_writer(sock))
        self.assertNotEqual(
            sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR), 0)
        self.assertNoFdRegistrations()

    def test_udp_socket(self):
        a = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(a.close)
        b = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(b.close)
        a.bind((socket_helper.HOST, 0))
        a.setblocking(False)

        writes = []
        self.loop.add_writer(a, writes.append, None)
        test_utils.run_until(self.loop, lambda: writes)
        self.assertTrue(self.loop.remove_writer(a))

        received = []
        self.loop.add_reader(a, lambda: received.append(a.recv(100)))
        self.run_briefly()
        self.assertEqual(received, [])
        b.sendto(b'data', a.getsockname())
        test_utils.run_until(self.loop, lambda: received)
        self.assertEqual(received, [b'data'])
        self.assertTrue(self.loop.remove_reader(a))
        self.assertNoFdRegistrations()

    # The following tests are adapted from GH-141834.

    def test_add_reader_invalid_argument(self):
        def cb():
            pass

        with self.assertRaisesRegex(ValueError, "Invalid file object"):
            self.loop.add_reader(object(), cb)
        with self.assertRaisesRegex(ValueError, "Invalid file object"):
            self.loop.add_writer(object(), cb)
        with self.assertRaisesRegex(ValueError, "Invalid file object"):
            self.loop.remove_reader(object())
        with self.assertRaisesRegex(ValueError, "Invalid file object"):
            self.loop.remove_writer(object())

    def test_slow_reader(self):
        # While the loop is blocked, readiness is not reported repeatedly:
        # the reader is called once, when the loop gets to run again.
        a, b = self.socketpair()
        received = []

        def reader():
            received.append(b.recv(100))

        a.sendall(b'msg')
        self.loop.add_reader(b, reader)
        # The socket is ready, but the loop is blocked for a while
        time.sleep(0.1)
        test_utils.run_until(self.loop, lambda: received)
        self.run_briefly()
        self.assertTrue(self.loop.remove_reader(b))
        self.assertEqual(received, [b'msg'])

    def test_reader_error(self):
        # Exceptions raised by a reader callback are passed to the exception
        # handler and do not stop the reader from being called again.
        a, b = self.socketpair()
        a.sendall(b'to_b')
        n_failures = 5
        calls = 0
        done = []
        errors = []

        def bad_recv(sock):
            nonlocal calls
            calls += 1
            if calls > n_failures:
                sock.recv(10)
                done.append(None)
                return
            raise Exception('Testing reader error')

        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        self.loop.add_reader(b, bad_recv, b)
        test_utils.run_until(self.loop, lambda: done)
        self.loop.remove_reader(b)
        self.assertEqual(calls, n_failures + 1)
        self.assertEqual(len(errors), n_failures)
        for context in errors:
            self.assertEqual(str(context['exception']), 'Testing reader error')

    def test_read_write(self):
        a, b = self.socketpair()
        sent = b'asdf'
        received = []

        def write():
            a.sendall(sent)
            self.assertTrue(self.loop.remove_writer(a))

        def read():
            received.append(b.recv(100))

        self.loop.add_reader(b, read)
        self.loop.add_writer(a, write)
        test_utils.run_until(self.loop, lambda: received)
        self.assertFalse(self.loop.remove_writer(a))
        self.assertTrue(self.loop.remove_reader(b))
        self.assertEqual(received, [sent])
        self.assertNoFdRegistrations()


if sys.platform == 'win32':

    class SelectEventLoopTests(EventLoopTestsMixin,
                               ReaderWriterTestsMixin,
                               test_utils.TestCase):

        def create_event_loop(self):
            return asyncio.SelectorEventLoop()

    class ProactorEventLoopTests(EventLoopTestsMixin,
                                 ReaderWriterTestsMixin,
                                 SubprocessTestsMixin,
                                 test_utils.TestCase):

        def create_event_loop(self):
            return asyncio.ProactorEventLoop()

        def assertNoFdRegistrations(self):
            self.assertEqual(self.loop._fd_polls, {})
else:
    import selectors

    if hasattr(selectors, 'KqueueSelector'):
        class KqueueEventLoopTests(EventLoopTestsMixin,
                                   ReaderWriterTestsMixin,
                                   SubprocessTestsMixin,
                                   test_utils.TestCase):

            def create_event_loop(self):
                return asyncio.SelectorEventLoop(
                    selectors.KqueueSelector())

            # kqueue doesn't support character devices (PTY) on Mac OS X older
            # than 10.9 (Maverick)
            @support.requires_mac_ver(10, 9)
            # Issue #20667: KqueueEventLoopTests.test_read_pty_output()
            # hangs on OpenBSD 5.5
            @unittest.skipIf(sys.platform.startswith('openbsd'),
                             'test hangs on OpenBSD')
            def test_read_pty_output(self):
                super().test_read_pty_output()

            # kqueue doesn't support character devices (PTY) on Mac OS X older
            # than 10.9 (Maverick)
            @support.requires_mac_ver(10, 9)
            def test_write_pty(self):
                super().test_write_pty()

    if hasattr(selectors, 'EpollSelector'):
        class EPollEventLoopTests(EventLoopTestsMixin,
                                  ReaderWriterTestsMixin,
                                  SubprocessTestsMixin,
                                  test_utils.TestCase):

            def create_event_loop(self):
                return asyncio.SelectorEventLoop(selectors.EpollSelector())

    if hasattr(selectors, 'PollSelector'):
        class PollEventLoopTests(EventLoopTestsMixin,
                                 ReaderWriterTestsMixin,
                                 SubprocessTestsMixin,
                                 test_utils.TestCase):

            def create_event_loop(self):
                return asyncio.SelectorEventLoop(selectors.PollSelector())

    # Should always exist.
    class SelectEventLoopTests(EventLoopTestsMixin,
                               ReaderWriterTestsMixin,
                               SubprocessTestsMixin,
                               test_utils.TestCase):

        def create_event_loop(self):
            return asyncio.SelectorEventLoop(selectors.SelectSelector())


def noop(*args, **kwargs):
    pass


class HandleTests(test_utils.TestCase):

    def setUp(self):
        super().setUp()
        self.loop = mock.Mock()
        self.loop.get_debug.return_value = True

    def test_handle(self):
        def callback(*args):
            return args

        args = ()
        h = asyncio.Handle(callback, args, self.loop)
        self.assertIs(h._callback, callback)
        self.assertIs(h._args, args)
        self.assertFalse(h.cancelled())

        h.cancel()
        self.assertTrue(h.cancelled())

    def test_callback_with_exception(self):
        def callback():
            raise ValueError()

        self.loop = mock.Mock()
        self.loop.call_exception_handler = mock.Mock()

        h = asyncio.Handle(callback, (), self.loop)
        h._run()

        self.loop.call_exception_handler.assert_called_with({
            'message': test_utils.MockPattern('Exception in callback.*'),
            'exception': mock.ANY,
            'handle': h,
            'source_traceback': h._source_traceback,
        })

        # the exception must not be part of a reference cycle
        exc = self.loop.call_exception_handler.call_args[0][0]['exception']
        self.loop.reset_mock()
        self.assertEqual(gc.get_referrers(exc), [])

    def test_handle_weakref(self):
        wd = weakref.WeakValueDictionary()
        h = asyncio.Handle(lambda: None, (), self.loop)
        wd['h'] = h  # Would fail without __weakref__ slot.

    def test_handle_repr(self):
        self.loop.get_debug.return_value = False

        # simple function
        h = asyncio.Handle(noop, (1, 2), self.loop)
        filename, lineno = test_utils.get_function_source(noop)
        self.assertEqual(repr(h),
                        '<Handle noop() at %s:%s>'
                        % (filename, lineno))

        # cancelled handle
        h.cancel()
        self.assertEqual(repr(h),
                        '<Handle cancelled>')

        # decorated function
        cb = types.coroutine(noop)
        h = asyncio.Handle(cb, (), self.loop)
        self.assertEqual(repr(h),
                        '<Handle noop() at %s:%s>'
                        % (filename, lineno))

        # partial function
        cb = functools.partial(noop, 1, 2)
        h = asyncio.Handle(cb, (3,), self.loop)
        regex = (r'^<Handle noop\(\)\(\) at %s:%s>$'
                 % (re.escape(filename), lineno))
        self.assertRegex(repr(h), regex)

        # partial function with keyword args
        cb = functools.partial(noop, x=1)
        h = asyncio.Handle(cb, (2, 3), self.loop)
        regex = (r'^<Handle noop\(\)\(\) at %s:%s>$'
                 % (re.escape(filename), lineno))
        self.assertRegex(repr(h), regex)

        # partial method
        method = HandleTests.test_handle_repr
        cb = functools.partialmethod(method)
        filename, lineno = test_utils.get_function_source(method)
        h = asyncio.Handle(cb, (), self.loop)

        cb_regex = r'<function HandleTests.test_handle_repr .*>'
        cb_regex = fr'functools.partialmethod\({cb_regex}\)\(\)'
        regex = fr'^<Handle {cb_regex} at {re.escape(filename)}:{lineno}>$'
        self.assertRegex(repr(h), regex)

    def test_handle_repr_debug(self):
        self.loop.get_debug.return_value = True

        # simple function
        create_filename = __file__
        create_lineno = sys._getframe().f_lineno + 1
        h = asyncio.Handle(noop, (1, 2), self.loop)
        filename, lineno = test_utils.get_function_source(noop)
        self.assertEqual(repr(h),
                        '<Handle noop(1, 2) at %s:%s created at %s:%s>'
                        % (filename, lineno, create_filename, create_lineno))

        # cancelled handle
        h.cancel()
        self.assertEqual(
            repr(h),
            '<Handle cancelled noop(1, 2) at %s:%s created at %s:%s>'
            % (filename, lineno, create_filename, create_lineno))

        # double cancellation won't overwrite _repr
        h.cancel()
        self.assertEqual(
            repr(h),
            '<Handle cancelled noop(1, 2) at %s:%s created at %s:%s>'
            % (filename, lineno, create_filename, create_lineno))

        # partial function
        cb = functools.partial(noop, 1, 2)
        create_lineno = sys._getframe().f_lineno + 1
        h = asyncio.Handle(cb, (3,), self.loop)
        regex = (r'^<Handle noop\(1, 2\)\(3\) at %s:%s created at %s:%s>$'
                 % (re.escape(filename), lineno,
                    re.escape(create_filename), create_lineno))
        self.assertRegex(repr(h), regex)

        # partial function with keyword args
        cb = functools.partial(noop, x=1)
        create_lineno = sys._getframe().f_lineno + 1
        h = asyncio.Handle(cb, (2, 3), self.loop)
        regex = (r'^<Handle noop\(x=1\)\(2, 3\) at %s:%s created at %s:%s>$'
                 % (re.escape(filename), lineno,
                    re.escape(create_filename), create_lineno))
        self.assertRegex(repr(h), regex)

    def test_handle_source_traceback(self):
        loop = asyncio.new_event_loop()
        loop.set_debug(True)
        self.set_event_loop(loop)

        def check_source_traceback(h):
            lineno = sys._getframe(1).f_lineno - 1
            self.assertIsInstance(h._source_traceback, list)
            self.assertEqual(h._source_traceback[-1][:3],
                             (__file__,
                              lineno,
                              'test_handle_source_traceback'))

        # call_soon
        h = loop.call_soon(noop)
        check_source_traceback(h)

        # call_soon_threadsafe
        h = loop.call_soon_threadsafe(noop)
        check_source_traceback(h)

        # call_later
        h = loop.call_later(0, noop)
        check_source_traceback(h)

        # call_at
        h = loop.call_later(0, noop)
        check_source_traceback(h)

    def test_coroutine_like_object_debug_formatting(self):
        # Test that asyncio can format coroutines that are instances of
        # collections.abc.Coroutine, but lack cr_core or gi_code attributes
        # (such as ones compiled with Cython).

        coro = CoroLike()
        coro.__name__ = 'AAA'
        self.assertTrue(asyncio.iscoroutine(coro))
        self.assertEqual(coroutines._format_coroutine(coro), 'AAA()')

        coro.__qualname__ = 'BBB'
        self.assertEqual(coroutines._format_coroutine(coro), 'BBB()')

        coro.cr_running = True
        self.assertEqual(coroutines._format_coroutine(coro), 'BBB() running')

        coro.__name__ = coro.__qualname__ = None
        self.assertEqual(coroutines._format_coroutine(coro),
                         '<CoroLike without __name__>() running')

        coro = CoroLike()
        coro.__qualname__ = 'CoroLike'
        # Some coroutines might not have '__name__', such as
        # built-in async_gen.asend().
        self.assertEqual(coroutines._format_coroutine(coro), 'CoroLike()')

        coro = CoroLike()
        coro.__qualname__ = 'AAA'
        coro.cr_code = None
        self.assertEqual(coroutines._format_coroutine(coro), 'AAA()')


class TimerTests(unittest.TestCase):

    def setUp(self):
        super().setUp()
        self.loop = mock.Mock()

    def test_hash(self):
        when = time.monotonic()
        h = asyncio.TimerHandle(when, lambda: False, (),
                                mock.Mock())
        self.assertEqual(hash(h), hash(when))

    def test_when(self):
        when = time.monotonic()
        h = asyncio.TimerHandle(when, lambda: False, (),
                                mock.Mock())
        self.assertEqual(when, h.when())

    def test_timer(self):
        def callback(*args):
            return args

        args = (1, 2, 3)
        when = time.monotonic()
        h = asyncio.TimerHandle(when, callback, args, mock.Mock())
        self.assertIs(h._callback, callback)
        self.assertIs(h._args, args)
        self.assertFalse(h.cancelled())

        # cancel
        h.cancel()
        self.assertTrue(h.cancelled())
        self.assertIsNone(h._callback)
        self.assertIsNone(h._args)


    def test_timer_repr(self):
        self.loop.get_debug.return_value = False

        # simple function
        h = asyncio.TimerHandle(123, noop, (), self.loop)
        src = test_utils.get_function_source(noop)
        self.assertEqual(repr(h),
                        '<TimerHandle when=123 noop() at %s:%s>' % src)

        # cancelled handle
        h.cancel()
        self.assertEqual(repr(h),
                        '<TimerHandle cancelled when=123>')

    def test_timer_repr_debug(self):
        self.loop.get_debug.return_value = True

        # simple function
        create_filename = __file__
        create_lineno = sys._getframe().f_lineno + 1
        h = asyncio.TimerHandle(123, noop, (), self.loop)
        filename, lineno = test_utils.get_function_source(noop)
        self.assertEqual(repr(h),
                        '<TimerHandle when=123 noop() '
                        'at %s:%s created at %s:%s>'
                        % (filename, lineno, create_filename, create_lineno))

        # cancelled handle
        h.cancel()
        self.assertEqual(repr(h),
                        '<TimerHandle cancelled when=123 noop() '
                        'at %s:%s created at %s:%s>'
                        % (filename, lineno, create_filename, create_lineno))


    def test_timer_comparison(self):
        def callback(*args):
            return args

        when = time.monotonic()

        h1 = asyncio.TimerHandle(when, callback, (), self.loop)
        h2 = asyncio.TimerHandle(when, callback, (), self.loop)
        with self.assertRaises(AssertionError):
            self.assertLess(h1, h2)
        with self.assertRaises(AssertionError):
            self.assertLess(h2, h1)
        with self.assertRaises(AssertionError):
            self.assertGreater(h1, h2)
        with self.assertRaises(AssertionError):
            self.assertGreater(h2, h1)
        with self.assertRaises(AssertionError):
            self.assertNotEqual(h1, h2)

        self.assertLessEqual(h1, h2)
        self.assertLessEqual(h2, h1)
        self.assertGreaterEqual(h1, h2)
        self.assertGreaterEqual(h2, h1)
        self.assertEqual(h1, h2)

        h2.cancel()
        with self.assertRaises(AssertionError):
            self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h2)

        h1 = asyncio.TimerHandle(when, callback, (), self.loop)
        h2 = asyncio.TimerHandle(when + 10.0, callback, (), self.loop)
        with self.assertRaises(AssertionError):
            self.assertLess(h2, h1)
        with self.assertRaises(AssertionError):
            self.assertLessEqual(h2, h1)
        with self.assertRaises(AssertionError):
            self.assertGreater(h1, h2)
        with self.assertRaises(AssertionError):
            self.assertGreaterEqual(h1, h2)
        with self.assertRaises(AssertionError):
            self.assertEqual(h1, h2)

        self.assertLess(h1, h2)
        self.assertGreater(h2, h1)
        self.assertLessEqual(h1, h2)
        self.assertGreaterEqual(h2, h1)
        self.assertNotEqual(h1, h2)

        h3 = asyncio.Handle(callback, (), self.loop)
        self.assertIs(NotImplemented, h1.__eq__(h3))
        self.assertIs(NotImplemented, h1.__ne__(h3))

        with self.assertRaises(TypeError):
            h1 < ()
        with self.assertRaises(TypeError):
            h1 > ()
        with self.assertRaises(TypeError):
            h1 <= ()
        with self.assertRaises(TypeError):
            h1 >= ()
        with self.assertRaises(AssertionError):
            self.assertEqual(h1, ())
        with self.assertRaises(AssertionError):
            self.assertNotEqual(h1, ALWAYS_EQ)
        with self.assertRaises(AssertionError):
            self.assertGreater(h1, LARGEST)
        with self.assertRaises(AssertionError):
            self.assertGreaterEqual(h1, LARGEST)
        with self.assertRaises(AssertionError):
            self.assertLess(h1, SMALLEST)
        with self.assertRaises(AssertionError):
            self.assertLessEqual(h1, SMALLEST)

        self.assertNotEqual(h1, ())
        self.assertEqual(h1, ALWAYS_EQ)
        self.assertLess(h1, LARGEST)
        self.assertLessEqual(h1, LARGEST)
        self.assertGreaterEqual(h1, SMALLEST)
        self.assertGreater(h1, SMALLEST)


class AbstractEventLoopTests(unittest.TestCase):

    def test_not_implemented(self):
        f = mock.Mock()
        loop = asyncio.AbstractEventLoop()
        self.assertRaises(
            NotImplementedError, loop.run_forever)
        self.assertRaises(
            NotImplementedError, loop.run_until_complete, None)
        self.assertRaises(
            NotImplementedError, loop.stop)
        self.assertRaises(
            NotImplementedError, loop.is_running)
        self.assertRaises(
            NotImplementedError, loop.is_closed)
        self.assertRaises(
            NotImplementedError, loop.close)
        self.assertRaises(
            NotImplementedError, loop.create_task, None)
        self.assertRaises(
            NotImplementedError, loop.call_later, None, None)
        self.assertRaises(
            NotImplementedError, loop.call_at, f, f)
        self.assertRaises(
            NotImplementedError, loop.call_soon, None)
        self.assertRaises(
            NotImplementedError, loop.time)
        self.assertRaises(
            NotImplementedError, loop.call_soon_threadsafe, None)
        self.assertRaises(
            NotImplementedError, loop.set_default_executor, f)
        self.assertRaises(
            NotImplementedError, loop.add_reader, 1, f)
        self.assertRaises(
            NotImplementedError, loop.remove_reader, 1)
        self.assertRaises(
            NotImplementedError, loop.add_writer, 1, f)
        self.assertRaises(
            NotImplementedError, loop.remove_writer, 1)
        self.assertRaises(
            NotImplementedError, loop.add_signal_handler, 1, f)
        self.assertRaises(
            NotImplementedError, loop.remove_signal_handler, 1)
        self.assertRaises(
            NotImplementedError, loop.remove_signal_handler, 1)
        self.assertRaises(
            NotImplementedError, loop.set_exception_handler, f)
        self.assertRaises(
            NotImplementedError, loop.default_exception_handler, f)
        self.assertRaises(
            NotImplementedError, loop.call_exception_handler, f)
        self.assertRaises(
            NotImplementedError, loop.get_debug)
        self.assertRaises(
            NotImplementedError, loop.set_debug, f)

    def test_not_implemented_async(self):

        async def inner():
            f = mock.Mock()
            loop = asyncio.AbstractEventLoop()

            with self.assertRaises(NotImplementedError):
                await loop.run_in_executor(f, f)
            with self.assertRaises(NotImplementedError):
                await loop.getaddrinfo('localhost', 8080)
            with self.assertRaises(NotImplementedError):
                await loop.getnameinfo(('localhost', 8080))
            with self.assertRaises(NotImplementedError):
                await loop.create_connection(f)
            with self.assertRaises(NotImplementedError):
                await loop.create_server(f)
            with self.assertRaises(NotImplementedError):
                await loop.create_datagram_endpoint(f)
            with self.assertRaises(NotImplementedError):
                await loop.sock_recv(f, 10)
            with self.assertRaises(NotImplementedError):
                await loop.sock_recv_into(f, 10)
            with self.assertRaises(NotImplementedError):
                await loop.sock_sendall(f, 10)
            with self.assertRaises(NotImplementedError):
                await loop.sock_connect(f, f)
            with self.assertRaises(NotImplementedError):
                await loop.sock_accept(f)
            with self.assertRaises(NotImplementedError):
                await loop.sock_sendfile(f, f)
            with self.assertRaises(NotImplementedError):
                await loop.sendfile(f, f)
            with self.assertRaises(NotImplementedError):
                await loop.connect_read_pipe(f, mock.sentinel.pipe)
            with self.assertRaises(NotImplementedError):
                await loop.connect_write_pipe(f, mock.sentinel.pipe)
            with self.assertRaises(NotImplementedError):
                await loop.subprocess_shell(f, mock.sentinel)
            with self.assertRaises(NotImplementedError):
                await loop.subprocess_exec(f)

        loop = asyncio.new_event_loop()
        loop.run_until_complete(inner())
        loop.close()


class PolicyTests(unittest.TestCase):

    def test_get_event_loop(self):
        old_loop = asyncio.events._local._loop
        try:
            asyncio.set_event_loop(None)
            self.assertIsNone(asyncio.events._local._loop)

            with self.assertRaises(RuntimeError):
                asyncio.get_event_loop()
            self.assertIsNone(asyncio.events._local._loop)
        finally:
            asyncio.events._local._loop = old_loop

    def test_get_event_loop_does_not_call_set_event_loop(self):
        old_loop = asyncio.events._local._loop
        try:
            asyncio.set_event_loop(None)

            with mock.patch(
                    'asyncio.events.set_event_loop',
                    wraps=asyncio.events.set_event_loop) as m_set_event_loop:

                with self.assertRaises(RuntimeError):
                    asyncio.get_event_loop()

                m_set_event_loop.assert_not_called()

            self.assertIsNone(asyncio.events._local._loop)
        finally:
            asyncio.events._local._loop = old_loop

    def test_get_event_loop_after_set_none(self):
        old_loop = asyncio.events._local._loop
        try:
            asyncio.set_event_loop(None)
            self.assertRaises(RuntimeError, asyncio.get_event_loop)
        finally:
            asyncio.events._local._loop = old_loop

    def test_get_event_loop_thread(self):

        def f():
            self.assertRaises(RuntimeError, asyncio.get_event_loop)

        th = threading.Thread(target=f)
        th.start()
        th.join()

    def test_new_event_loop(self):
        loop = asyncio.new_event_loop()
        self.assertIsInstance(loop, asyncio.AbstractEventLoop)
        loop.close()

    def test_set_event_loop(self):
        old_loop = asyncio.events._local._loop
        loop = None
        try:
            self.assertRaises(TypeError, asyncio.set_event_loop, object())

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self.assertIs(loop, asyncio.get_event_loop())

            asyncio.set_event_loop(None)
            self.assertRaises(RuntimeError, asyncio.get_event_loop)
        finally:
            asyncio.events._local._loop = old_loop
            if loop is not None:
                loop.close()


class GetEventLoopTestsMixin:

    _get_running_loop_impl = None
    _set_running_loop_impl = None
    get_running_loop_impl = None
    get_event_loop_impl = None

    Task = None
    Future = None

    def setUp(self):
        self._get_running_loop_saved = events._get_running_loop
        self._set_running_loop_saved = events._set_running_loop
        self.get_running_loop_saved = events.get_running_loop
        self.get_event_loop_saved = events.get_event_loop
        self._Task_saved = asyncio.Task
        self._Future_saved = asyncio.Future

        events._get_running_loop = type(self)._get_running_loop_impl
        events._set_running_loop = type(self)._set_running_loop_impl
        events.get_running_loop = type(self).get_running_loop_impl
        events.get_event_loop = type(self).get_event_loop_impl

        asyncio._get_running_loop = type(self)._get_running_loop_impl
        asyncio._set_running_loop = type(self)._set_running_loop_impl
        asyncio.get_running_loop = type(self).get_running_loop_impl
        asyncio.get_event_loop = type(self).get_event_loop_impl

        asyncio.Task = asyncio.tasks.Task = type(self).Task
        asyncio.Future = asyncio.futures.Future = type(self).Future
        super().setUp()

        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

    def tearDown(self):
        try:
            super().tearDown()
        finally:
            self.loop.close()
            asyncio.set_event_loop(None)

            events._get_running_loop = self._get_running_loop_saved
            events._set_running_loop = self._set_running_loop_saved
            events.get_running_loop = self.get_running_loop_saved
            events.get_event_loop = self.get_event_loop_saved

            asyncio._get_running_loop = self._get_running_loop_saved
            asyncio._set_running_loop = self._set_running_loop_saved
            asyncio.get_running_loop = self.get_running_loop_saved
            asyncio.get_event_loop = self.get_event_loop_saved

            asyncio.Task = asyncio.tasks.Task = self._Task_saved
            asyncio.Future = asyncio.futures.Future = self._Future_saved

    if sys.platform != 'win32':
        def test_get_event_loop_new_process(self):
            # bpo-32126: The multiprocessing module used by
            # ProcessPoolExecutor is not functional when the
            # multiprocessing.synchronize module cannot be imported.
            support.skip_if_broken_multiprocessing_synchronize()

            self.addCleanup(multiprocessing_cleanup_tests)

            async def main():
                if multiprocessing.get_start_method() == 'fork':
                    # Avoid 'fork' DeprecationWarning.
                    mp_context = multiprocessing.get_context('forkserver')
                else:
                    mp_context = None
                pool = concurrent.futures.ProcessPoolExecutor(
                        mp_context=mp_context)
                result = await self.loop.run_in_executor(
                    pool, _test_get_event_loop_new_process__sub_proc)
                pool.shutdown()
                return result

            self.assertEqual(
                self.loop.run_until_complete(main()),
                'hello')

    def test_get_running_loop_already_running(self):
        async def main():
            running_loop = asyncio.get_running_loop()
            with contextlib.closing(asyncio.new_event_loop()) as loop:
                try:
                    loop.run_forever()
                except RuntimeError:
                    pass
                else:
                    self.fail("RuntimeError not raised")

            self.assertIs(asyncio.get_running_loop(), running_loop)

        self.loop.run_until_complete(main())


    def test_get_event_loop_returns_running_loop(self):
        old_loop = asyncio.events._local._loop
        loop = None
        try:
            asyncio.set_event_loop(None)
            loop = asyncio.new_event_loop()

            # No running loop and no loop set for the thread: the running
            # loop is checked first, then get_event_loop() falls back to
            # the per-thread loop and raises RuntimeError.
            with self.assertRaisesRegex(RuntimeError, 'no current'):
                asyncio.get_event_loop()

            with self.assertRaisesRegex(RuntimeError, 'no running'):
                asyncio.get_running_loop()
            self.assertIs(asyncio._get_running_loop(), None)

            # While a loop is running, get_event_loop() returns it
            # without consulting the per-thread loop.
            async def func():
                self.assertIs(asyncio.get_event_loop(), loop)
                self.assertIs(asyncio.get_running_loop(), loop)
                self.assertIs(asyncio._get_running_loop(), loop)

            loop.run_until_complete(func())

            # Back outside the running loop with no loop set: raises again.
            asyncio.set_event_loop(None)
            with self.assertRaisesRegex(RuntimeError, 'no current'):
                asyncio.get_event_loop()

        finally:
            asyncio.events._local._loop = old_loop
            if loop is not None:
                loop.close()

        with self.assertRaisesRegex(RuntimeError, 'no running'):
            asyncio.get_running_loop()

        self.assertIs(asyncio._get_running_loop(), None)

    def test_get_event_loop_returns_running_loop2(self):
        old_loop = asyncio.events._local._loop
        loop = None
        try:
            asyncio.set_event_loop(None)
            loop = asyncio.new_event_loop()
            self.addCleanup(loop.close)

            with self.assertRaisesRegex(RuntimeError, 'no current'):
                asyncio.get_event_loop()

            asyncio.set_event_loop(None)
            with self.assertRaisesRegex(RuntimeError, 'no current'):
                asyncio.get_event_loop()

            async def func():
                self.assertIs(asyncio.get_event_loop(), loop)
                self.assertIs(asyncio.get_running_loop(), loop)
                self.assertIs(asyncio._get_running_loop(), loop)

            loop.run_until_complete(func())

            asyncio.set_event_loop(loop)
            self.assertIs(asyncio.get_event_loop(), loop)

            asyncio.set_event_loop(None)
            with self.assertRaisesRegex(RuntimeError, 'no current'):
                asyncio.get_event_loop()

        finally:
            asyncio.events._local._loop = old_loop
            if loop is not None:
                loop.close()

        with self.assertRaisesRegex(RuntimeError, 'no running'):
            asyncio.get_running_loop()

        self.assertIs(asyncio._get_running_loop(), None)


class TestPyGetEventLoop(GetEventLoopTestsMixin, unittest.TestCase):

    _get_running_loop_impl = events._py__get_running_loop
    _set_running_loop_impl = events._py__set_running_loop
    get_running_loop_impl = events._py_get_running_loop
    get_event_loop_impl = events._py_get_event_loop

    Task = asyncio.tasks._PyTask
    Future = asyncio.futures._PyFuture

try:
    import _asyncio  # NoQA
except ImportError:
    pass
else:

    class TestCGetEventLoop(GetEventLoopTestsMixin, unittest.TestCase):

        _get_running_loop_impl = events._c__get_running_loop
        _set_running_loop_impl = events._c__set_running_loop
        get_running_loop_impl = events._c_get_running_loop
        get_event_loop_impl = events._c_get_event_loop

        Task = asyncio.tasks._CTask
        Future = asyncio.futures._CFuture

class UnclosedEventLoopTests(unittest.TestCase):

    def check_unclosed_warning(self, code):
        rc, out, err = script_helper.assert_python_ok(
            '-W', 'always::ResourceWarning', '-c', code)
        self.assertEqual(err.count(b'ResourceWarning: unclosed event loop'),
                         1, err)
        self.assertNotIn(b'Exception ignored', err)

    def test_unclosed_loop_at_exit(self):
        self.check_unclosed_warning(textwrap.dedent("""
            import asyncio
            loop = asyncio.new_event_loop()
            loop.run_until_complete(asyncio.sleep(0))
        """))

    def test_unclosed_current_loop_at_exit(self):
        # gh-141262: an unclosed loop set as the current event loop
        # must emit a ResourceWarning at interpreter exit
        self.check_unclosed_warning(textwrap.dedent("""
            import asyncio
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(asyncio.sleep(0))
        """))


class TestServer(unittest.TestCase):

    def test_get_loop(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        proto = MyProto(loop)
        server = loop.run_until_complete(loop.create_server(lambda: proto, '0.0.0.0', 0))
        self.assertEqual(server.get_loop(), loop)
        server.close()
        loop.run_until_complete(server.wait_closed())


class TestAbstractServer(unittest.TestCase):

    def test_close(self):
        with self.assertRaises(NotImplementedError):
            events.AbstractServer().close()

    def test_wait_closed(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)

        with self.assertRaises(NotImplementedError):
            loop.run_until_complete(events.AbstractServer().wait_closed())

    def test_get_loop(self):
        with self.assertRaises(NotImplementedError):
            events.AbstractServer().get_loop()


@unittest.skipIf(sys.platform == 'win32', 'Unix pipe transport semantics')
class UnixPipeObjectSupportTests(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.loop = asyncio.SelectorEventLoop()
        self.addCleanup(self.loop.close)

    def check_accepted(self, connect, pipeobj):
        lost = self.loop.create_future()

        class Proto(asyncio.Protocol):
            def connection_lost(self, exc):
                if not lost.done():
                    lost.set_result(exc)

        async def run():
            transport, protocol = await connect(Proto, pipeobj)
            self.assertIsInstance(protocol, Proto)
            self.assertFalse(pipeobj.closed)
            transport.close()
            self.assertIsNone(await lost)

        self.loop.run_until_complete(run())
        self.assertTrue(pipeobj.closed)

    def check_rejected(self, connect, pipeobj):
        self.addCleanup(pipeobj.close)
        with self.assertRaisesRegex(ValueError, 'Pipe transport is'):
            self.loop.run_until_complete(connect(asyncio.Protocol, pipeobj))

    def test_read_pipe(self):
        rfd, wfd = os.pipe()
        self.addCleanup(os.close, wfd)
        self.check_accepted(self.loop.connect_read_pipe, open(rfd, 'rb', 0))

    def test_write_pipe(self):
        rfd, wfd = os.pipe()
        self.addCleanup(os.close, rfd)
        self.check_accepted(self.loop.connect_write_pipe, open(wfd, 'wb', 0))

    def test_read_fifo(self):
        path = os_helper.TESTFN
        os.mkfifo(path)
        self.addCleanup(os_helper.unlink, path)
        rfd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        wfd = os.open(path, os.O_WRONLY)
        self.addCleanup(os.close, wfd)
        self.check_accepted(self.loop.connect_read_pipe, open(rfd, 'rb', 0))

    def test_write_fifo(self):
        path = os_helper.TESTFN
        os.mkfifo(path)
        self.addCleanup(os_helper.unlink, path)
        rfd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, rfd)
        wfd = os.open(path, os.O_WRONLY)
        self.check_accepted(self.loop.connect_write_pipe, open(wfd, 'wb', 0))

    def test_read_socket(self):
        rsock, wsock = socket.socketpair()
        self.addCleanup(wsock.close)
        self.check_accepted(self.loop.connect_read_pipe,
                            open(rsock.detach(), 'rb', 0))

    def test_write_socket(self):
        rsock, wsock = socket.socketpair()
        self.addCleanup(rsock.close)
        self.check_accepted(self.loop.connect_write_pipe,
                            open(wsock.detach(), 'wb', 0))

    @unittest.skipUnless(hasattr(os, 'openpty'), 'need os.openpty()')
    def test_read_character_device(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, slave)
        self.check_accepted(self.loop.connect_read_pipe, open(master, 'rb', 0))

    @unittest.skipUnless(hasattr(os, 'openpty'), 'need os.openpty()')
    def test_write_character_device(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.check_accepted(self.loop.connect_write_pipe, open(slave, 'wb', 0))

    def test_read_regular_file(self):
        self.addCleanup(os_helper.unlink, os_helper.TESTFN)
        with open(os_helper.TESTFN, 'wb') as f:
            f.write(b'spam')
        self.check_rejected(self.loop.connect_read_pipe,
                            open(os_helper.TESTFN, 'rb', 0))

    def test_write_regular_file(self):
        self.addCleanup(os_helper.unlink, os_helper.TESTFN)
        self.check_rejected(self.loop.connect_write_pipe,
                            open(os_helper.TESTFN, 'wb', 0))


if __name__ == '__main__':
    unittest.main()
