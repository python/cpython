# Test the Windows-only _winapi module

import errno
import os
import pathlib
import re
import threading
import unittest
from test import support
from test.support import import_helper, os_helper, requires_resource

_winapi = import_helper.import_module('_winapi', required_on=['win'])

MAXIMUM_WAIT_OBJECTS = 64
MAXIMUM_BATCHED_WAIT_OBJECTS = (MAXIMUM_WAIT_OBJECTS - 1) ** 2


def close_events(events):
    for handle in events:
        _winapi.CloseHandle(handle)


class WinAPIBatchedWaitForMultipleObjectsTests(unittest.TestCase):
    def _events_waitall_test(self, n):
        evts = [_winapi.CreateEventW(0, False, False, None) for _ in range(n)]
        self.addCleanup(close_events, evts)

        with self.assertRaises(TimeoutError):
            _winapi.BatchedWaitForMultipleObjects(evts, True, 100)

        # Ensure no errors raised when all are triggered
        for e in evts:
            _winapi.SetEvent(e)
        try:
            _winapi.BatchedWaitForMultipleObjects(evts, True, 100)
        except TimeoutError:
            self.fail("expected wait to complete immediately")

        # Choose 8 events to set, distributed throughout the list, to make sure
        # we don't always have them in the first chunk
        chosen = [i * (len(evts) // 8) for i in range(8)]

        # Replace events with invalid handles to make sure we fail
        for i in chosen:
            old_evt = evts[i]
            evts[i] = -1
            with self.assertRaises(OSError):
                _winapi.BatchedWaitForMultipleObjects(evts, True, 100)
            evts[i] = old_evt


    def _events_waitany_test(self, n):
        evts = [_winapi.CreateEventW(0, False, False, None) for _ in range(n)]
        self.addCleanup(close_events, evts)

        with self.assertRaises(TimeoutError):
            _winapi.BatchedWaitForMultipleObjects(evts, False, 100)

        # Choose 8 events to set, distributed throughout the list, to make sure
        # we don't always have them in the first chunk
        chosen = [i * (len(evts) // 8) for i in range(8)]

        # Trigger one by one. They are auto-reset events, so will only trigger once
        for i in chosen:
            with self.subTest(f"trigger event {i} of {len(evts)}"):
                _winapi.SetEvent(evts[i])
                triggered = _winapi.BatchedWaitForMultipleObjects(evts, False, 10000)
                self.assertSetEqual(set(triggered), {i})

        # Trigger all at once. This may require multiple calls
        for i in chosen:
            _winapi.SetEvent(evts[i])
        triggered = set()
        while len(triggered) < len(chosen):
            triggered.update(_winapi.BatchedWaitForMultipleObjects(evts, False, 10000))
        self.assertSetEqual(triggered, set(chosen))

        # Replace events with invalid handles to make sure we fail
        for i in chosen:
            with self.subTest(f"corrupt event {i} of {len(evts)}"):
                old_evt = evts[i]
                evts[i] = -1
                with self.assertRaises(OSError):
                    _winapi.BatchedWaitForMultipleObjects(evts, False, 100)
                evts[i] = old_evt


    def test_few_events_waitall(self):
        self._events_waitall_test(16)

    def test_many_events_waitall(self):
        self._events_waitall_test(256)

    def test_max_events_waitall(self):
        self._events_waitall_test(MAXIMUM_BATCHED_WAIT_OBJECTS)


    def test_few_events_waitany(self):
        self._events_waitany_test(16)

    def test_many_events_waitany(self):
        self._events_waitany_test(256)

    def test_max_events_waitany(self):
        self._events_waitany_test(MAXIMUM_BATCHED_WAIT_OBJECTS)


class WinAPITests(unittest.TestCase):
    def test_getlongpathname(self):
        testfn = pathlib.Path(os.getenv("ProgramFiles")).parents[-1] / "PROGRA~1"
        if not os.path.isdir(testfn):
            raise unittest.SkipTest("require x:\\PROGRA~1 to test")

        # pathlib.Path will be rejected - only str is accepted
        with self.assertRaises(TypeError):
            _winapi.GetLongPathName(testfn)

        actual = _winapi.GetLongPathName(os.fsdecode(testfn))

        # Can't assume that PROGRA~1 expands to any particular variation, so
        # ensure it matches any one of them.
        candidates = set(testfn.parent.glob("Progra*"))
        self.assertIn(pathlib.Path(actual), candidates)

    def test_getshortpathname(self):
        testfn = pathlib.Path(os.getenv("ProgramFiles"))
        if not os.path.isdir(testfn):
            raise unittest.SkipTest("require '%ProgramFiles%' to test")

        # pathlib.Path will be rejected - only str is accepted
        with self.assertRaises(TypeError):
            _winapi.GetShortPathName(testfn)

        actual = _winapi.GetShortPathName(os.fsdecode(testfn))

        # Should contain "PROGRA~" but we can't predict the number
        self.assertIsNotNone(re.match(r".\:\\PROGRA~\d", actual.upper()), actual)

    def test_namedpipe(self):
        pipe_name = rf"\\.\pipe\LOCAL\{os_helper.TESTFN}"

        # Pipe does not exist, so this raises
        with self.assertRaises(FileNotFoundError):
            _winapi.WaitNamedPipe(pipe_name, 0)

        pipe = _winapi.CreateNamedPipe(
            pipe_name,
            _winapi.PIPE_ACCESS_DUPLEX,
            8, # 8=PIPE_REJECT_REMOTE_CLIENTS
            2, # two instances available
            32, 32, 0, 0)
        self.addCleanup(_winapi.CloseHandle, pipe)

        # Pipe instance is available, so this passes
        _winapi.WaitNamedPipe(pipe_name, 0)

        with open(pipe_name, 'w+b', buffering=0) as pipe2:
            # No instances available, so this times out
            # (WinError 121 does not get mapped to TimeoutError)
            with self.assertRaises(OSError):
                _winapi.WaitNamedPipe(pipe_name, 0)

            _winapi.WriteFile(pipe, b'testdata')
            self.assertEqual(b'testdata', pipe2.read(8))

            self.assertEqual((b'', 0), _winapi.PeekNamedPipe(pipe, 8)[:2])
            pipe2.write(b'testdata')
            pipe2.flush()
            self.assertEqual((b'testdata', 8), _winapi.PeekNamedPipe(pipe, 8)[:2])

    def test_cancelioex(self):
        rh, wh = _winapi.CreatePipe(None, 0)
        self.addCleanup(_winapi.CloseHandle, rh)
        self.addCleanup(_winapi.CloseHandle, wh)

        # No pending I/O
        with self.assertRaises(OSError) as cm:
            _winapi.CancelIoEx(rh)
        self.assertEqual(cm.exception.winerror, 1168)  # ERROR_NOT_FOUND

        # Cancel a synchronous read blocked in other thread
        result = []
        def reader():
            try:
                result.append(_winapi.ReadFile(rh, 10))
            except OSError as exc:
                result.append(exc)
        thread = threading.Thread(target=reader)
        thread.start()
        try:
            for _ in support.sleeping_retry(support.SHORT_TIMEOUT):
                try:
                    _winapi.CancelIoEx(rh)
                except OSError as exc:
                    # ERROR_NOT_FOUND if the read was not started yet
                    self.assertEqual(exc.winerror, 1168)
                else:
                    break
        finally:
            thread.join()
        exc, = result
        self.assertIsInstance(exc, OSError)
        self.assertEqual(exc.winerror, _winapi.ERROR_OPERATION_ABORTED)

    def test_console_non_console_handle(self):
        rfd, wfd = _winapi.CreatePipe(None, 0)
        self.addCleanup(_winapi.CloseHandle, rfd)
        self.addCleanup(_winapi.CloseHandle, wfd)

        with self.assertRaises(OSError):
            _winapi.GetConsoleMode(rfd)
        with self.assertRaises(OSError):
            _winapi.SetConsoleMode(rfd, 0)
        with self.assertRaises(OSError):
            _winapi.FlushConsoleInputBuffer(rfd)
        with self.assertRaises(OSError):
            _winapi.GetConsoleScreenBufferInfo(wfd)

    def open_console(self, name):
        try:
            handle = _winapi.CreateFile(
                name,
                _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
                3,  # 3=FILE_SHARE_READ|FILE_SHARE_WRITE
                _winapi.NULL,
                _winapi.OPEN_EXISTING,
                0,
                _winapi.NULL)
        except OSError:
            self.skipTest("requires a console")
        self.addCleanup(_winapi.CloseHandle, handle)
        return handle

    @requires_resource('console')
    def test_console_mode(self):
        handle = self.open_console("CONIN$")

        mode = _winapi.GetConsoleMode(handle)
        self.assertIsInstance(mode, int)
        self.assertIsNone(_winapi.SetConsoleMode(handle, mode))
        self.assertEqual(_winapi.GetConsoleMode(handle), mode)
        self.assertIsNone(_winapi.FlushConsoleInputBuffer(handle))

    @requires_resource('console')
    def test_console_screen_buffer_info(self):
        handle = self.open_console("CONOUT$")

        size, cursor, attributes, window, max_window_size = (
            _winapi.GetConsoleScreenBufferInfo(handle))
        size_x, size_y = size
        cursor_x, cursor_y = cursor
        left, top, right, bottom = window
        max_x, max_y = max_window_size
        self.assertIsInstance(attributes, int)
        self.assertTrue(0 <= cursor_x < size_x)
        self.assertTrue(0 <= cursor_y < size_y)
        self.assertTrue(0 <= left <= right < size_x)
        self.assertTrue(0 <= top <= bottom < size_y)
        self.assertGreater(max_x, 0)
        self.assertGreater(max_y, 0)

    def test_event_source_registration(self):
        source_name = "PythonTestEventSource"

        handle = _winapi.RegisterEventSource(None, source_name)
        self.addCleanup(_winapi.DeregisterEventSource, handle)
        self.assertNotEqual(handle, _winapi.INVALID_HANDLE_VALUE)

        with self.assertRaises(OSError) as cm:
            _winapi.RegisterEventSource(None, "")
        self.assertEqual(cm.exception.errno, errno.EINVAL)

        with self.assertRaises(OSError) as cm:
            _winapi.DeregisterEventSource(_winapi.INVALID_HANDLE_VALUE)
        self.assertEqual(cm.exception.errno, errno.EBADF)

    def test_report_event(self):
        source_name = "PythonTestEventSource"

        handle = _winapi.RegisterEventSource(None, source_name)
        self.assertNotEqual(handle, _winapi.INVALID_HANDLE_VALUE)
        self.addCleanup(_winapi.DeregisterEventSource, handle)

        _winapi.ReportEvent(handle, _winapi.EVENTLOG_SUCCESS, 1, 1002,
                            "Test message 1")

        with self.assertRaises(TypeError):
            _winapi.ReportEvent(handle, _winapi.EVENTLOG_SUCCESS, 1, 1002, 42)

        with self.assertRaises(TypeError):
            _winapi.ReportEvent(handle, _winapi.EVENTLOG_SUCCESS, 1, 1002, None)

        with self.assertRaises(ValueError):
            _winapi.ReportEvent(handle, _winapi.EVENTLOG_SUCCESS, 1, 1002,
                                "Test message \0 with embedded null character")
