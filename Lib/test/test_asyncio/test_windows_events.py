import os
import signal
import socket
import struct
import sys
import time
import threading
import unittest
import warnings
from unittest import mock

if sys.platform != 'win32':
    raise unittest.SkipTest('Windows only')

import _overlapped
import _winapi
import msvcrt

import asyncio
from asyncio import base_events
from asyncio import windows_events
from asyncio import windows_utils
from test import support
from test.support import os_helper
from test.support import socket_helper
from test.test_asyncio import utils as test_utils


def tearDownModule():
    asyncio.set_event_loop(None)


class UpperProto(asyncio.Protocol):
    def __init__(self):
        self.buf = []

    def connection_made(self, trans):
        self.trans = trans

    def data_received(self, data):
        self.buf.append(data)
        if b'\n' in data:
            self.trans.write(b''.join(self.buf).upper())
            self.trans.close()


class WindowsEventsTestCase(test_utils.TestCase):
    def _unraisablehook(self, unraisable):
        # Storing unraisable.object can resurrect an object which is being
        # finalized. Storing unraisable.exc_value creates a reference cycle.
        self._unraisable = unraisable
        print(unraisable)

    def setUp(self):
        self._prev_unraisablehook = sys.unraisablehook
        self._unraisable = None
        sys.unraisablehook = self._unraisablehook

    def tearDown(self):
        sys.unraisablehook = self._prev_unraisablehook
        self.assertIsNone(self._unraisable)

class LoopCtrlCTestsMixin:

    def test_ctrl_c(self):

        def SIGINT_after_delay():
            time.sleep(0.1)
            signal.raise_signal(signal.SIGINT)

        thread = threading.Thread(target=SIGINT_after_delay)
        loop = self.loop_factory()
        try:
            # only start the loop once the event loop is running
            loop.call_soon(thread.start)
            loop.run_forever()
            self.fail("should not fall through 'run_forever'")
        except KeyboardInterrupt:
            pass
        finally:
            self.close_loop(loop)
        thread.join()


class ProactorLoopCtrlC(LoopCtrlCTestsMixin, WindowsEventsTestCase):
    loop_factory = asyncio.ProactorEventLoop


class SelectorLoopCtrlC(LoopCtrlCTestsMixin, WindowsEventsTestCase):
    loop_factory = asyncio.SelectorEventLoop


class LoopMultithreadingTestsMixin:

    def test_run_from_nonmain_thread(self):
        finished = False

        async def coro():
            await asyncio.sleep(0)

        def func():
            nonlocal finished
            loop = self.loop_factory()
            loop.run_until_complete(coro())
            # the loop must not call signal.set_wakeup_fd()
            loop.close()
            finished = True

        thread = threading.Thread(target=func)
        thread.start()
        thread.join()
        self.assertTrue(finished)


class ProactorMultithreading(LoopMultithreadingTestsMixin,
                             WindowsEventsTestCase):
    loop_factory = asyncio.ProactorEventLoop


class SelectorMultithreading(LoopMultithreadingTestsMixin,
                             WindowsEventsTestCase):
    loop_factory = asyncio.SelectorEventLoop


class ProactorTests(WindowsEventsTestCase):

    def setUp(self):
        super().setUp()
        self.loop = asyncio.ProactorEventLoop()
        self.set_event_loop(self.loop)

    def test_close(self):
        a, b = socket.socketpair()
        trans = self.loop._make_socket_transport(a, asyncio.Protocol())
        f = asyncio.ensure_future(self.loop.sock_recv(b, 100), loop=self.loop)
        trans.close()
        self.loop.run_until_complete(f)
        self.assertEqual(f.result(), b'')
        b.close()

    def test_close_unconnected_socket(self):
        # gh-163645: shutdown() of a socket that was never connected fails
        # with WSAENOTCONN (errno.ENOTCONN); the transport must still close
        # the socket.
        sock = socket.socket()
        sock.setblocking(False)
        self.addCleanup(sock.close)
        errors = []
        self.loop.set_exception_handler(lambda loop, ctx: errors.append(ctx))

        async def main():
            lost = self.loop.create_future()

            class Proto(asyncio.Protocol):
                def connection_lost(self, exc):
                    lost.set_result(None)

            trans, proto = await self.loop.connect_accepted_socket(
                Proto, sock)
            trans.close()
            # The socket is closed in the same callback, right after
            # connection_lost().
            await lost

        self.loop.run_until_complete(main())
        self.assertEqual(sock.fileno(), -1)
        self.assertEqual(errors, [])

    def test_accept_connection_reset(self):
        # gh-93821: a connection reset while it waits in the listen queue
        # makes AcceptEx fail with ERROR_NETNAME_DELETED.  The server must
        # keep accepting.
        async def handle(reader, writer):
            writer.close()

        async def main():
            server = await asyncio.start_server(handle, socket_helper.HOSTv4, 0)
            port = server.sockets[0].getsockname()[1]
            # Both connects complete while the loop is blocked here: the
            # first is taken by the pending AcceptEx, the second waits in
            # the listen queue and is reset there.
            first = socket.create_connection((socket_helper.HOSTv4, port))
            second = socket.create_connection((socket_helper.HOSTv4, port))
            second.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                              struct.pack('HH', 1, 0))
            second.close()
            try:
                await asyncio.sleep(0.5)
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(socket_helper.HOSTv4, port),
                    support.SHORT_TIMEOUT)
                writer.close()
                await writer.wait_closed()
            finally:
                first.close()
                server.close()
                await server.wait_closed()

        self.loop.run_until_complete(main())

    def test_double_bind(self):
        ADDRESS = r'\\.\pipe\test_double_bind-%s' % os.getpid()
        server1 = windows_events.PipeServer(ADDRESS)
        with self.assertRaises(PermissionError):
            windows_events.PipeServer(ADDRESS)
        server1.close()

    def test_pipe(self):
        res = self.loop.run_until_complete(self._test_pipe())
        self.assertEqual(res, 'done')

    async def _test_pipe(self):
        ADDRESS = r'\\.\pipe\_test_pipe-%s' % os.getpid()

        with self.assertRaises(FileNotFoundError):
            await self.loop.create_pipe_connection(
                asyncio.Protocol, ADDRESS)

        [server] = await self.loop.start_serving_pipe(
            UpperProto, ADDRESS)
        self.assertIsInstance(server, windows_events.PipeServer)

        clients = []
        for i in range(5):
            stream_reader = asyncio.StreamReader(loop=self.loop)
            protocol = asyncio.StreamReaderProtocol(stream_reader,
                                                    loop=self.loop)
            trans, proto = await self.loop.create_pipe_connection(
                lambda: protocol, ADDRESS)
            self.assertIsInstance(trans, asyncio.Transport)
            self.assertEqual(protocol, proto)
            clients.append((stream_reader, trans))

        for i, (r, w) in enumerate(clients):
            w.write('lower-{}\n'.format(i).encode())

        for i, (r, w) in enumerate(clients):
            response = await r.readline()
            self.assertEqual(response, 'LOWER-{}\n'.format(i).encode())
            w.close()

        server.close()

        with self.assertRaises(FileNotFoundError):
            await self.loop.create_pipe_connection(
                asyncio.Protocol, ADDRESS)

        return 'done'

    def test_connect_pipe_cancel(self):
        exc = OSError()
        exc.winerror = _overlapped.ERROR_PIPE_BUSY
        with mock.patch.object(_overlapped, 'ConnectPipe',
                               side_effect=exc) as connect:
            coro = self.loop._proactor.connect_pipe('pipe_address')
            task = self.loop.create_task(coro)

            # check that it's possible to cancel connect_pipe()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                self.loop.run_until_complete(task)

    def test_wait_for_handle(self):
        event = _overlapped.CreateEvent(None, True, False, None)
        self.addCleanup(_winapi.CloseHandle, event)

        # Wait for unset event with 0.5s timeout;
        # result should be False at timeout
        timeout = 0.5
        fut = self.loop._proactor.wait_for_handle(event, timeout)
        start = self.loop.time()
        done = self.loop.run_until_complete(fut)
        elapsed = self.loop.time() - start

        self.assertEqual(done, False)
        self.assertFalse(fut.result())
        self.assertGreaterEqual(elapsed, timeout - test_utils.CLOCK_RES)

        _overlapped.SetEvent(event)

        # Wait for set event;
        # result should be True immediately
        fut = self.loop._proactor.wait_for_handle(event, 10)
        done = self.loop.run_until_complete(fut)

        self.assertEqual(done, True)
        self.assertTrue(fut.result())

        # asyncio issue #195: cancelling a done _WaitHandleFuture
        # must not crash
        fut.cancel()

    def test_wait_for_handle_cancel(self):
        event = _overlapped.CreateEvent(None, True, False, None)
        self.addCleanup(_winapi.CloseHandle, event)

        # Wait for unset event with a cancelled future;
        # CancelledError should be raised immediately
        fut = self.loop._proactor.wait_for_handle(event, 10)
        fut.cancel()
        with self.assertRaises(asyncio.CancelledError):
            self.loop.run_until_complete(fut)

        # asyncio issue #195: cancelling a _WaitHandleFuture twice
        # must not crash
        fut = self.loop._proactor.wait_for_handle(event)
        fut.cancel()
        fut.cancel()

    def test_read_self_pipe_restart(self):
        # Regression test for https://bugs.python.org/issue39010
        # Previously, restarting a proactor event loop in certain states
        # would lead to spurious ConnectionResetErrors being logged.
        self.loop.call_exception_handler = mock.Mock()
        # Start an operation in another thread so that the self-pipe is used.
        # This is theoretically timing-dependent (the task in the executor
        # must complete before our start/stop cycles), but in practice it
        # seems to work every time.
        f = self.loop.run_in_executor(None, lambda: None)
        self.loop.stop()
        self.loop.run_forever()
        self.loop.stop()
        self.loop.run_forever()

        # Shut everything down cleanly. This is an important part of the
        # test - in issue 39010, the error occurred during loop.close(),
        # so we want to close the loop during the test instead of leaving
        # it for tearDown.
        #
        # First wait for f to complete to avoid a "future's result was never
        # retrieved" error.
        self.loop.run_until_complete(f)
        # Now shut down the loop itself (self.close_loop also shuts down the
        # loop's default executor).
        self.close_loop(self.loop)
        self.assertFalse(self.loop.call_exception_handler.called)

    def test_address_argument_type_error(self):
        # Regression test for https://github.com/python/cpython/issues/98793
        proactor = self.loop._proactor
        sock = socket.socket(type=socket.SOCK_DGRAM)
        bad_address = None
        with self.assertRaises(TypeError):
            proactor.connect(sock, bad_address)
        with self.assertRaises(TypeError):
            proactor.sendto(sock, b'abc', addr=bad_address)
        sock.close()

    def test_client_pipe_stat(self):
        res = self.loop.run_until_complete(self._test_client_pipe_stat())
        self.assertEqual(res, 'done')

    async def _test_client_pipe_stat(self):
        # Regression test for https://github.com/python/cpython/issues/100573
        ADDRESS = r'\\.\pipe\test_client_pipe_stat-%s' % os.getpid()

        async def probe():
            # See https://github.com/python/cpython/pull/100959#discussion_r1068533658
            h = _overlapped.ConnectPipe(ADDRESS)
            try:
                _winapi.CloseHandle(_overlapped.ConnectPipe(ADDRESS))
            except OSError as e:
                if e.winerror != _overlapped.ERROR_PIPE_BUSY:
                    raise
            finally:
                _winapi.CloseHandle(h)

        with self.assertRaises(FileNotFoundError):
            await probe()

        [server] = await self.loop.start_serving_pipe(asyncio.Protocol, ADDRESS)
        self.assertIsInstance(server, windows_events.PipeServer)

        errors = []
        self.loop.set_exception_handler(lambda _, data: errors.append(data))

        for i in range(5):
            await self.loop.create_task(probe())

        self.assertEqual(len(errors), 0, errors)

        server.close()

        with self.assertRaises(FileNotFoundError):
            await probe()

        return "done"

    def test_loop_restart(self):
        # We're fishing for the "RuntimeError: <_overlapped.Overlapped object at XXX>
        # still has pending operation at deallocation, the process may crash" error
        stop = threading.Event()
        def threadMain():
            while not stop.is_set():
                self.loop.call_soon_threadsafe(lambda: None)
                time.sleep(0.01)
        thr = threading.Thread(target=threadMain)

        # In 10 60-second runs of this test prior to the fix:
        # time in seconds until failure: (none), 15.0, 6.4, (none), 7.6, 8.3, 1.7, 22.2, 23.5, 8.3
        # 10 seconds had a 50% failure rate but longer would be more costly
        end_time = time.time() + 10 # Run for 10 seconds
        self.loop.call_soon(thr.start)
        while not self._unraisable: # Stop if we got an unraisable exc
            self.loop.stop()
            self.loop.run_forever()
            if time.time() >= end_time:
                break

        stop.set()
        thr.join()

    def test_custom_poll_integration(self):
        # gh-154971: a caller can wait on the completion port and process statuses itself
        proactor = self.loop._proactor

        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)

        fut = proactor.recv(a, 100)
        self.assertFalse(fut.done())

        b.send(b'data')

        deadline = time.monotonic() + support.SHORT_TIMEOUT
        while not fut.done() and time.monotonic() < deadline:
            status = _overlapped.GetQueuedCompletionStatus(proactor._iocp, 100)
            if status is not None:
                proactor._process_completion_status(status)

        self.assertTrue(fut.done())
        self.assertEqual(fut.result(), b'data')

    def test_poll_events_only_waits(self):
        # gh-145342: _poll_events() doesn't process completions, as it may
        # run on another thread in guest mode: _process_polled_events()
        # does, on the loop's thread.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)

        fut = self.loop._proactor.recv(a, 100)
        b.send(b'data')
        statuses = self.loop._poll_events(support.SHORT_TIMEOUT)
        self.assertTrue(statuses)
        self.assertFalse(fut.done())

        self.loop._process_polled_events(statuses)
        self.assertEqual(fut.result(), b'data')

    def test_wait_for_completion_statuses_keeps_statuses_on_error(self):
        # gh-145342: statuses already taken off the port aren't lost when
        # a later GetQueuedCompletionStatus() fails: the error carries
        # them, and _poll() processes them before raising it.
        proactor = self.loop._proactor
        status = (0, 4, 0, 0x1234)

        error = OSError(22, 'invalid')
        with mock.patch.object(
                windows_events._overlapped, 'GetQueuedCompletionStatus',
                side_effect=[status, error]):
            with self.assertRaises(OSError) as cm:
                proactor._wait_for_completion_statuses(0)
        self.assertIs(cm.exception, error)
        self.assertEqual(base_events._events_from(error), [status])

        error = OSError(22, 'invalid')
        with (mock.patch.object(
                  windows_events._overlapped, 'GetQueuedCompletionStatus',
                  side_effect=[status, error]),
              mock.patch.object(proactor, '_process_completion_status')
              as process):
            with self.assertRaises(OSError) as cm:
                proactor._poll(0)
        self.assertIs(cm.exception, error)
        process.assert_called_once_with(status)

        error = OSError(22, 'invalid')
        with mock.patch.object(
                windows_events._overlapped, 'GetQueuedCompletionStatus',
                side_effect=error):
            with self.assertRaises(OSError):
                proactor._wait_for_completion_statuses(0)
        self.assertFalse(base_events._events_from(error))

    def test_run_once_polls_with_select(self):
        # gh-145342: outside asyncio guest mode, the loop polls through
        # IocpProactor.select(), which GUI integrations override.
        timeouts = []

        class Proactor(windows_events.IocpProactor):
            def select(self, timeout=None):
                timeouts.append(timeout)
                return super().select(timeout)

        loop = asyncio.ProactorEventLoop(Proactor())
        try:
            loop.run_until_complete(asyncio.sleep(0))
        finally:
            loop.close()
        self.assertTrue(timeouts)


class ProactorReadinessTests(WindowsEventsTestCase):
    # gh-81554: details of add_reader() and add_writer() specific to
    # ProactorEventLoop.  The shared behaviour is tested in test_events.

    def setUp(self):
        super().setUp()
        self.loop = asyncio.ProactorEventLoop()
        self.set_event_loop(self.loop)

    def test_add_reader_not_a_socket(self):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        handle = msvcrt.get_osfhandle(r)
        with self.assertRaises(OSError):
            self.loop.add_reader(handle, lambda: None)
        self.assertEqual(self.loop._fd_polls, {})

    def test_close_socket_while_registered(self):
        a, b = socket.socketpair()
        self.addCleanup(b.close)
        fd = a.fileno()
        calls = []
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        self.loop.add_reader(a, calls.append, None)
        test_utils.run_briefly(self.loop)
        a.close()

        # The callback is told once; the closed handle is not polled again
        test_utils.run_until(self.loop, lambda: calls)
        for _ in range(10):
            test_utils.run_briefly(self.loop)
        self.assertEqual(calls, [None])
        self.assertEqual(errors, [])
        state = self.loop._fd_polls[fd]
        self.assertTrue(state.closed)
        self.assertIsNone(state.future)

        # The callback stays registered until it is removed
        self.assertTrue(self.loop.remove_reader(a))
        self.assertEqual(self.loop._fd_polls, {})

    def complete_poll(self, fd, complete):
        # Complete the poll in flight in place of AFD.  The real poll is
        # cancelled first, so that its completion is ignored as stale.
        state = self.loop._fd_polls[fd]
        real_poll = state.future
        fut = self.loop.create_future()
        state.future = fut
        real_poll.cancel()
        complete(fut)
        self.loop._fd_poll_done(fd, state, fut)
        return state

    def register_blocked(self, sock, consume=False):
        # Register a reader and a writer on sock, neither of which is ready.
        # With consume, the reader receives the data it is woken for, so
        # that it is not woken again for the same data.
        reads = []
        writes = []
        self.fill_send_buffer(sock)
        if consume:
            self.loop.add_reader(sock, lambda: reads.append(sock.recv(100)))
        else:
            self.loop.add_reader(sock, reads.append, None)
        self.loop.add_writer(sock, writes.append, None)
        test_utils.run_briefly(self.loop)
        self.assertEqual((reads, writes), ([], []))
        return reads, writes

    def test_poll_completing_without_events(self):
        # A poll that completes without any event, as when another poll
        # with Exclusive set is issued for the same socket, is re-armed.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        reads, writes = self.register_blocked(a)

        state = self.complete_poll(a.fileno(), lambda fut: fut.set_result(0))
        test_utils.run_briefly(self.loop)
        self.assertEqual((reads, writes), ([], []))
        self.assertFalse(state.closed)
        self.assertIsNotNone(state.future)
        self.assertFalse(state.future.done())

        # The socket is still polled
        b.send(b'x')
        test_utils.run_until(self.loop, lambda: reads)
        self.assertEqual(writes, [])
        self.assertEqual(errors, [])
        self.assertTrue(self.loop.remove_reader(a))
        self.assertTrue(self.loop.remove_writer(a))
        self.assertEqual(self.loop._fd_polls, {})

    def test_poll_failing(self):
        # A poll that fails wakes the callbacks, so that they find out from
        # their next I/O call, and is re-armed: the socket is still open.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        reads, writes = self.register_blocked(a)

        state = self.complete_poll(
            a.fileno(), lambda fut: fut.set_exception(OSError('poll failed')))
        for _ in range(10):
            test_utils.run_briefly(self.loop)
        self.assertEqual((reads, writes), ([None], [None]))
        self.assertEqual(errors, [])
        self.assertFalse(state.closed)
        self.assertIsNotNone(state.future)

        # The new poll still works
        b.send(b'data')
        test_utils.run_until(self.loop, lambda: len(reads) > 1)

        self.assertTrue(self.loop.remove_reader(a))
        self.assertTrue(self.loop.remove_writer(a))
        self.assertEqual(self.loop._fd_polls, {})

    def test_poll_failing_with_invalid_handle(self):
        # A poll that fails because the socket handle is gone: the callbacks
        # are woken once and the handle is not polled again.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        reads, writes = self.register_blocked(a)

        exc = OSError(0, 'The handle is invalid', None,
                      windows_events.ERROR_INVALID_HANDLE)
        state = self.complete_poll(
            a.fileno(), lambda fut: fut.set_exception(exc))
        for _ in range(10):
            test_utils.run_briefly(self.loop)
        self.assertEqual((reads, writes), ([None], [None]))
        self.assertEqual(errors, [])
        self.assertTrue(state.closed)
        self.assertIsNone(state.future)

        self.assertTrue(self.loop.remove_reader(a))
        self.assertTrue(self.loop.remove_writer(a))
        self.assertEqual(self.loop._fd_polls, {})

    def test_callback_closes_socket(self):
        # A reader callback closes its socket without removing itself.
        # Re-arming the poll then finds the handle gone: the callback is
        # woken once more, the handle is not polled again, and the
        # exception handler is not called.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        fd = a.fileno()
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        calls = []

        def reader():
            calls.append(None)
            if len(calls) == 1:
                a.recv(100)
                a.close()

        self.loop.add_reader(a, reader)
        b.send(b'x')
        test_utils.run_until(self.loop, lambda: calls)
        for _ in range(10):
            test_utils.run_briefly(self.loop)

        self.assertEqual(len(calls), 2)
        self.assertEqual(errors, [])
        self.assertTrue(self.loop._fd_polls[fd].closed)
        self.assertTrue(self.loop.remove_reader(a))
        self.assertEqual(self.loop._fd_polls, {})

    def test_add_writer_after_close(self):
        # A socket is closed while its reader is registered, and a writer is
        # added (by file descriptor number) before the loop notices.  The
        # reader is woken once and the handle is not polled again.  AFD may
        # refuse the new poll at once, in which case add_writer() raises,
        # or fail it later.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        fd = a.fileno()
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        reads = []
        writes = []
        self.loop.add_reader(a, reads.append, None)
        test_utils.run_briefly(self.loop)

        a.close()
        try:
            self.loop.add_writer(fd, writes.append, None)
        except OSError:
            refused = True
        else:
            refused = False
        for _ in range(10):
            test_utils.run_briefly(self.loop)

        self.assertEqual(reads, [None])
        self.assertEqual(writes, [] if refused else [None])
        self.assertEqual(errors, [])
        self.assertTrue(self.loop._fd_polls[fd].closed)
        self.assertTrue(self.loop.remove_reader(a))
        self.assertEqual(self.loop.remove_writer(fd), not refused)
        self.assertEqual(self.loop._fd_polls, {})

    def test_add_reader_after_close(self):
        # The mirror image of test_add_writer_after_close(): a socket is
        # closed while its writer is registered, and a reader is added (by
        # file descriptor number) before the loop notices.  The writer is
        # woken once and the handle is not polled again.  AFD may refuse
        # the new poll at once, in which case add_reader() raises, or fail
        # it later.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        fd = a.fileno()
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        reads = []
        writes = []
        self.fill_send_buffer(a)  # so the writer is not immediately called
        self.loop.add_writer(a, writes.append, None)
        test_utils.run_briefly(self.loop)

        a.close()
        try:
            self.loop.add_reader(fd, reads.append, None)
        except OSError:
            refused = True
        else:
            refused = False
        for _ in range(10):
            test_utils.run_briefly(self.loop)

        self.assertEqual(writes, [None])
        self.assertEqual(reads, [] if refused else [None])
        self.assertEqual(errors, [])
        self.assertTrue(self.loop._fd_polls[fd].closed)
        self.assertTrue(self.loop.remove_writer(a))
        self.assertEqual(self.loop.remove_reader(fd), not refused)
        self.assertEqual(self.loop._fd_polls, {})

    def test_narrowing_interest_keeps_poll(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        reads, writes = self.register_blocked(a, consume=True)
        state = self.loop._fd_polls[a.fileno()]
        both = state.future
        both_mask = state.poll_mask

        # Removing the writer does not cancel the poll in flight
        self.assertTrue(self.loop.remove_writer(a))
        self.assertIs(state.future, both)
        self.assertFalse(both.done())
        self.assertEqual(state.poll_mask, both_mask)

        # The reader is still called, and the poll is then re-armed for
        # the reader only
        b.send(b'x')
        test_utils.run_until(self.loop, lambda: reads)
        test_utils.run_briefly(self.loop)
        self.assertEqual(reads, [b'x'])
        self.assertEqual(writes, [])
        self.assertIsNot(state.future, both)
        self.assertIsNotNone(state.future)
        self.assertEqual(state.poll_mask, windows_events._AFD_POLL_READABLE)

        # Widening the interest again replaces the poll
        reader_only = state.future
        self.loop.add_writer(a, writes.append, None)
        self.assertTrue(reader_only.cancelled())
        self.assertEqual(state.poll_mask, both_mask)

        # Removing the last callback cancels the poll
        last = state.future
        self.assertTrue(self.loop.remove_reader(a))
        self.assertTrue(self.loop.remove_writer(a))
        self.assertTrue(last.cancelled())
        self.assertEqual(self.loop._fd_polls, {})

    def test_narrowed_poll_ignores_unwanted_event(self):
        # A poll kept after narrowing the interest may complete with an
        # event for the removed callback: nobody is called, and the poll
        # is re-armed with the narrower mask.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        reads, writes = self.register_blocked(a)
        state = self.loop._fd_polls[a.fileno()]
        self.assertTrue(self.loop.remove_writer(a))

        self.complete_poll(
            a.fileno(),
            lambda fut: fut.set_result(_overlapped.AFD_POLL_SEND))
        test_utils.run_briefly(self.loop)
        test_utils.run_briefly(self.loop)
        self.assertEqual((reads, writes), ([], []))
        self.assertIsNotNone(state.future)
        self.assertEqual(state.poll_mask, windows_events._AFD_POLL_READABLE)
        self.assertTrue(self.loop.remove_reader(a))

    def fill_send_buffer(self, sock):
        sock.setblocking(False)
        try:
            while True:
                sock.send(b'x' * 65536)
        except BlockingIOError:
            pass

    def test_add_reader_after_close_replaces_registration(self):
        a, b = socket.socketpair()
        self.addCleanup(b.close)
        fd = a.fileno()
        calls = []
        self.loop.add_reader(a, calls.append, None)
        test_utils.run_briefly(self.loop)
        a.close()
        test_utils.run_until(self.loop, lambda: calls)
        self.assertTrue(self.loop._fd_polls[fd].closed)

        # A new registration for the same handle number does not reuse the
        # stale state; here the handle is invalid, so it fails cleanly.
        with self.assertRaises(OSError):
            self.loop.add_reader(fd, calls.append, None)
        self.assertEqual(self.loop._fd_polls, {})

    def test_adding_callback_submits_new_poll(self):
        # Adding a callback always submits a new poll, for the file object
        # it was given: if the registered socket was closed without removing
        # its callbacks, the handle may already belong to a new socket, before
        # AFD_POLL_LOCAL_CLOSE is processed.  Removing one keeps the poll.
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        fd = a.fileno()
        errors = []
        self.loop.set_exception_handler(
            lambda loop, context: errors.append(context))
        received = []

        def reader():
            try:
                received.append(a.recv(100))
            except BlockingIOError:
                pass

        self.fill_send_buffer(a)  # so that a is not writable
        self.loop.add_reader(a, reader)
        test_utils.run_briefly(self.loop)
        state = self.loop._fd_polls[fd]
        first = state.future
        self.assertIsNotNone(first)

        # The same interest, given by another file object for the handle
        self.loop.add_reader(fd, reader)
        self.assertIs(self.loop._fd_polls[fd], state)
        self.assertIs(state.fileobj, fd)
        second = state.future
        self.assertIsNotNone(second)
        self.assertIsNot(second, first)
        self.assertTrue(first.cancelled())

        # The poll in flight is kept when the interest narrows
        self.loop.add_writer(fd, lambda: None)
        third = state.future
        self.assertIsNot(third, second)
        self.assertTrue(self.loop.remove_writer(fd))
        self.assertIs(state.future, third)

        b.send(b'data')
        test_utils.run_until(self.loop, lambda: received)
        self.assertEqual(received, [b'data'])
        self.assertEqual(errors, [])
        self.assertTrue(self.loop.remove_reader(fd))
        self.assertEqual(self.loop._fd_polls, {})

    def test_afd_handle_pool(self):
        # Polls are spread over a pool of AFD handles, a limited number per
        # handle, and handles are reused once polls finish.
        proactor = self.loop._proactor
        proactor._afd_group_size = 2
        pairs = []
        for _ in range(5):
            a, b = socket.socketpair()
            self.addCleanup(a.close)
            self.addCleanup(b.close)
            pairs.append((a, b))

        received = []

        def reader(sock):
            received.append(sock.recv(100))

        for a, b in pairs:
            self.loop.add_reader(a, reader, a)
        test_utils.run_briefly(self.loop)
        self.assertEqual(sorted(g.size for g in proactor._afd_groups),
                         [1, 2, 2])

        for i, (a, b) in enumerate(pairs):
            b.send(b'%d' % i)
        test_utils.run_until(self.loop, lambda: len(received) == 5)
        self.assertEqual(sorted(received), [b'0', b'1', b'2', b'3', b'4'])

        # Readers re-armed after their callbacks still fit in the pool
        for _ in range(5):
            test_utils.run_briefly(self.loop)
        groups = list(proactor._afd_groups)
        self.assertEqual(len(groups), 3)
        self.assertEqual(sum(g.size for g in groups), 5)

        for a, b in pairs:
            self.assertTrue(self.loop.remove_reader(a))
        test_utils.run_briefly(self.loop)
        self.assertEqual([g.size for g in groups], [0, 0, 0])

        # The handles are reused rather than new ones being opened
        for a, b in pairs:
            self.loop.add_reader(a, reader, a)
        test_utils.run_briefly(self.loop)
        self.assertEqual(proactor._afd_groups, groups)
        for a, b in pairs:
            self.loop.remove_reader(a)

    def test_close_loop_with_pending_poll(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        proactor = self.loop._proactor
        self.loop.add_reader(a, lambda: None)
        self.loop.add_writer(b, lambda: None)
        test_utils.run_briefly(self.loop)
        self.loop.close()
        self.assertEqual(proactor._cache, {})
        self.assertEqual(proactor._afd_groups, [])


class ProactorPipeObjectSupportTests(unittest.TestCase):

    def setUp(self):
        super().setUp()
        self.loop = asyncio.ProactorEventLoop()
        self.addCleanup(self.loop.close)
        self.errors = []
        self.loop.set_exception_handler(
            lambda loop, context: self.errors.append(context))

    def check_read_rejected(self, pipe):
        self.addCleanup(pipe.close)
        lost = self.loop.create_future()

        class Proto(asyncio.Protocol):
            def connection_lost(self, exc):
                if not lost.done():
                    lost.set_result(exc)

        async def run():
            transport, _ = await self.loop.connect_read_pipe(Proto, pipe)
            exc = await lost
            transport.close()
            return exc

        exc = self.loop.run_until_complete(run())
        self.assertIsInstance(exc, OSError)

    def check_write_rejected(self, pipe):
        self.addCleanup(pipe.close)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', ResourceWarning)
            with self.assertRaises(OSError):
                self.loop.run_until_complete(
                    self.loop.connect_write_pipe(asyncio.BaseProtocol, pipe))
            support.gc_collect()

    def check_accepted(self, rpipe, wpipe):
        self.addCleanup(rpipe.close)
        self.addCleanup(wpipe.close)

        chunks = []
        lost = self.loop.create_future()

        class ReadProto(asyncio.Protocol):
            def data_received(self, data):
                chunks.append(data)

            def connection_lost(self, exc):
                if not lost.done():
                    lost.set_result(exc)

        async def run():
            rtransport, _ = await self.loop.connect_read_pipe(ReadProto, rpipe)
            wtransport, _ = await self.loop.connect_write_pipe(
                asyncio.BaseProtocol, wpipe)
            wtransport.write(b'spam')
            wtransport.close()
            await lost
            rtransport.close()

        self.loop.run_until_complete(run())
        self.assertEqual(b''.join(chunks), b'spam')
        self.assertFalse(self.errors)

    def test_overlapped_pipe(self):
        rhandle, whandle = windows_utils.pipe(duplex=True, overlapped=(True, True))
        self.check_accepted(windows_utils.PipeHandle(rhandle),
                            windows_utils.PipeHandle(whandle))

    def test_socketpair(self):
        rsock, wsock = socket.socketpair()
        self.check_accepted(rsock, wsock)

    def test_read_non_overlapped_pipe(self):
        rhandle, whandle = windows_utils.pipe(overlapped=(False, False))
        self.addCleanup(windows_utils.PipeHandle(whandle).close)
        self.check_read_rejected(windows_utils.PipeHandle(rhandle))

    def test_write_non_overlapped_pipe(self):
        rhandle, whandle = windows_utils.pipe(overlapped=(False, False))
        self.addCleanup(windows_utils.PipeHandle(rhandle).close)
        self.check_write_rejected(windows_utils.PipeHandle(whandle))

    def test_read_regular_file(self):
        self.addCleanup(os_helper.unlink, os_helper.TESTFN)
        with open(os_helper.TESTFN, 'wb') as f:
            f.write(b'spam')
        self.check_read_rejected(open(os_helper.TESTFN, 'rb', 0))

    def test_write_regular_file(self):
        self.addCleanup(os_helper.unlink, os_helper.TESTFN)
        self.check_write_rejected(open(os_helper.TESTFN, 'wb', 0))

    def test_read_os_pipe(self):
        rfd, wfd = os.pipe()
        self.addCleanup(os.close, wfd)
        self.check_read_rejected(open(rfd, 'rb', 0))

    def test_write_os_pipe(self):
        rfd, wfd = os.pipe()
        self.addCleanup(os.close, rfd)
        self.check_write_rejected(open(wfd, 'wb', 0))


if __name__ == '__main__':
    unittest.main()
