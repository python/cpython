"""Tests for the sampling profiler control transports."""

import errno
import os
import selectors
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test.support import (
    SHORT_TIMEOUT, busy_retry, captured_stderr, captured_stdout, os_helper,
    requires_subprocess, socket_helper,
)

try:
    from profiling.sampling import _control, cli
    from profiling.sampling._control import (
        ControlServer,
        NamedPipeTransport,
        _MAX_CONNECTIONS,
        _MAX_INBUF_BYTES,
        _MAX_OUTBUF_BYTES,
    )
    from profiling.sampling.errors import (
        SamplingControlError, SamplingControlAddressError,
    )
except ImportError:
    raise unittest.SkipTest(
        "Test only runs when profiling.sampling is available"
    )

from .mocks import MockFrameInfo, MockInterpreterInfo, MockThreadInfo


if os.name == "nt":
    import _winapi


class ControlServerTests:
    """Run the same protocol tests against each transport."""

    def start_server(self):
        server = ControlServer(self.address)
        self.addCleanup(server.stop)
        server.start()
        return server

    def request(self, server, client, command, *, lines=1):
        if command:
            client.sendall(command)
        reply = bytearray()
        for _ in busy_retry(SHORT_TIMEOUT, "waiting for control reply"):
            server.poll(timeout=0.01)
            try:
                chunk = client.recv(4096)
            except BlockingIOError:
                continue
            if not chunk:
                self.fail("connection closed before the reply")
            reply.extend(chunk)
            if reply.count(b"\n") >= lines:
                return bytes(reply)

    def test_occupied_endpoint_preserves_output(self):
        self.start_server()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp, "original.bin")
            original = b"existing profile"
            output.write_bytes(original)
            script = Path(tmp, "target.py")
            script.touch()
            cases = (("attach", str(os.getpid())), ("run", str(script)))
            for command, target in cases:
                argv = ["profiler", command, "--binary", "-o", str(output),
                        "--control", self.address, target]
                with (
                    self.subTest(command=command),
                    mock.patch("sys.argv", argv),
                    mock.patch.object(cli, "_run_with_sync") as launch,
                    self.assertRaisesRegex(SystemExit, "failed to start"),
                ):
                    cli.main()
                launch.assert_not_called()
                self.assertEqual(output.read_bytes(), original)

    def test_dispatch_basic_commands(self):
        server = self.start_server()
        client = self.connect()
        cases = [
            (b"status\n", b"ok enabled=True\n", True),
            (b"enable\n", b"ok\n", True),
            (b"disable\n", b"ok\n", False),
            (b"ping\n", b"ok\n", False),
            (b"pingu extra\n", b"err unknown_command\n", False),
        ]
        for command, reply, expected_enabled in cases:
            with self.subTest(command=command):
                self.assertEqual(self.request(server, client, command), reply)
                self.assertEqual(server.enabled, expected_enabled)

    def test_dispatch_quit_sets_running_and_closes(self):
        """quit replies ok, sets running=False and disconnects."""
        server = self.start_server()
        client = self.connect()
        self.assertEqual(
            self.request(server, client, b"quit\ndisable\n"), b"ok\n"
        )
        for _ in busy_retry(SHORT_TIMEOUT, "waiting for EOF after quit"):
            server.poll(timeout=0.05)
            try:
                chunk = client.recv(4096)
            except BlockingIOError:
                continue
            self.assertEqual(chunk, b"")
            break
        self.assertFalse(server.running)
        # Ignore commands pipelined after quit on this connection.
        self.assertTrue(server.enabled)

    def test_fragmented_command(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        client.sendall(b"dis")
        server.poll(timeout=0.05)
        self.assertTrue(server.enabled)
        self.assertEqual(self.request(server, client, b"able\n"), b"ok\n")
        self.assertFalse(server.enabled)

    def test_pipelined_commands(self):
        server = self.start_server()
        client = self.connect()
        commands = b"disable\nstatus\nenable\n"
        reply = self.request(server, client, commands, lines=3)
        self.assertEqual(reply, b"ok\nok enabled=False\nok\n")
        self.assertTrue(server.enabled)

    @mock.patch("profiling.sampling._control._MAX_INBUF_BYTES", 8)
    def test_inbuf_limit_applies_per_command(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\np"), b"ok\n")
        self.assertEqual(
            self.request(server, client, b"ing\nping\n", lines=2), b"ok\nok\n"
        )

    def test_idle_client_does_not_block_other_clients(self):
        server = self.start_server()
        idle = self.connect()
        self.assertEqual(self.request(server, idle, b"ping\n"), b"ok\n")
        client = self.connect()
        self.assertEqual(self.request(server, client, b"disable\n"), b"ok\n")
        self.assertEqual(
            self.request(server, idle, b"status\n"), b"ok enabled=False\n"
        )

    def test_inbuf_overflow_drops_connection(self):
        server = self.start_server()
        for suffix in (b"x", b"\n"):
            with self.subTest(suffix=suffix):
                client = self.connect()
                reply = self.request(server, client, b"ping\n")
                self.assertEqual(reply, b"ok\n")
                client.sendall(b"x" * _MAX_INBUF_BYTES + suffix)
                for _ in busy_retry(SHORT_TIMEOUT, "waiting for disconnect"):
                    server.poll(timeout=0.01)
                    if not server._transport._connections:
                        break

    def test_outbuf_overflow_drops_connection(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        transport = server._transport
        conn, = transport._connections
        with mock.patch.object(transport, "_send", return_value=None):
            transport.send(conn, b"x" * _MAX_OUTBUF_BYTES)
            self.assertFalse(conn.closed)
            transport.send(conn, b"x")
        self.assertTrue(conn.closed)

    def test_close_after_flush(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        transport = server._transport
        conn, = transport._connections
        with mock.patch.object(transport, "_send", return_value=None):
            transport.send(conn, b"hello\n")
            transport.close_connection(conn, after_flush=True)
        self.assertFalse(conn.closed)
        transport._flush(conn)
        self.assertEqual(self.request(server, client, b""), b"hello\n")
        self.assertTrue(conn.closed)
        transport.close_connection(conn)

    def test_connection_limit(self):
        server = self.start_server()
        clients = []
        for _ in range(_MAX_CONNECTIONS):
            client = self.connect()
            self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
            clients.append(client)

        extra = self.connect()
        for _ in busy_retry(SHORT_TIMEOUT, "waiting for client rejection"):
            server.poll(timeout=0.01)
            try:
                data = extra.recv(1)
            except BlockingIOError:
                continue
            except ConnectionResetError:
                break
            self.assertEqual(data, b"")
            break

        for client in clients:
            self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")

    def test_stop_with_idle_client(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        conn, = server._transport._connections
        server.stop()
        self.assertTrue(conn.closed)
        self.assertFalse(server._transport._connections)
        server.stop()

    def test_client_disconnect_keeps_profiler_running(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        conn, = server._transport._connections
        client.close()
        for _ in busy_retry(SHORT_TIMEOUT, "waiting for client disconnect"):
            server.poll(timeout=0.01)
            if not server._transport._connections:
                break
        self.assertTrue(server.running)
        self.assertTrue(conn.closed)

    def test_quit_stops_sampling_before_reply(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        # Keep the reply queued, as if the client stopped reading.
        with mock.patch.object(server._transport, "_flush"):
            client.sendall(b"quit\n")
            for _ in busy_retry(SHORT_TIMEOUT, "waiting for quit"):
                server.poll(timeout=0.01)
                if server._quit_connection is not None:
                    break
            self.assertFalse(server.running)
            self.assertFalse(server._quit_connection.closed)
            with mock.patch.object(_control, "_QUIT_TIMEOUT", 0):
                server.flush_quit_reply()
        self.assertTrue(server._quit_connection.closed)
        self.assertFalse(server._transport._connections)


@unittest.skipIf(os.name == "nt", "Unix transport")
@socket_helper.skip_unless_bind_unix_socket
class UnixControlServerTests(ControlServerTests, unittest.TestCase):
    def setUp(self):
        self.path = socket_helper.create_unix_domain_name()
        self.address = f"unix:{self.path}"
        self.addCleanup(os_helper.unlink, self.path)

    def connect(self):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(self.path)
        client.setblocking(False)
        self.addCleanup(client.close)
        return client

    def test_stop_after_chdir(self):
        original = os.path.abspath(self.path)
        server = self.start_server()
        with os_helper.temp_cwd():
            server.stop()
        self.assertFalse(os.path.exists(original))

    @requires_subprocess()
    def test_sigterm_releases_control_socket(self):
        code = (
            "import signal, sys\n"
            "from profiling.sampling._control import open_control\n"
            "with open_control(sys.argv[1]):\n"
            "    signal.raise_signal(signal.SIGTERM)\n"
        )
        proc = subprocess.run([sys.executable, "-c", code, self.address],
                              timeout=SHORT_TIMEOUT)
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
        self.assertFalse(os.path.exists(self.path))
        self.start_server()

    def test_start_reports_selector_error(self):
        error = OSError(errno.EMFILE, "too many open files")
        with mock.patch("selectors.DefaultSelector", side_effect=error):
            server = ControlServer(self.address)
            self.addCleanup(server.stop)
            with self.assertRaisesRegex(
                SamplingControlError, "failed to start"
            ) as cm:
                server.start()
        self.assertIs(cm.exception.__cause__, error)
        self.assertFalse(os.path.exists(self.path))

    def test_start_fails_on_occupied_path(self):
        squatter = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        socket_helper.bind_unix_socket(squatter, self.path)
        self.addCleanup(squatter.close)
        with self.assertRaisesRegex(SamplingControlError, "failed to start"):
            server = ControlServer(self.address)
            self.addCleanup(server.stop)
            server.start()
        self.assertIsNone(server._transport._selector.get_map())

    def test_stop_reports_unlink_error(self):
        server = self.start_server()
        with (
            mock.patch(
                "profiling.sampling._control.os.unlink",
                side_effect=PermissionError,
            ),
            captured_stderr() as stderr,
        ):
            server.stop()
        self.assertIn("failed to remove control socket", stderr.getvalue())

    def test_close_server_preserves_replaced_path(self):
        """stop() leaves a replacement file at the same path intact."""
        server = self.start_server()
        os.unlink(self.path)
        replacement = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        socket_helper.bind_unix_socket(replacement, self.path)
        self.addCleanup(replacement.close)
        server.stop()
        self.assertTrue(os.path.exists(self.path))

    def test_literal_socket_path(self):
        self.path += ":a?b#c%20"
        self.address = f"unix:{self.path}"
        self.addCleanup(os_helper.unlink, self.path)
        server = self.start_server()
        self.assertTrue(os.path.exists(self.path))
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        server.stop()
        self.assertFalse(os.path.exists(self.path))

    def test_send_resumes_without_more_input(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        transport = server._transport
        conn, = transport._connections
        handle = conn.handle
        sizes = iter((2, None, 4))

        def send(data):
            size = next(sizes)
            if size is None:
                raise BlockingIOError
            return handle.send(data[:size])

        with mock.patch.object(conn, "handle", wraps=handle) as wrapped:
            wrapped.send.side_effect = send
            transport.send(conn, b"hello\n")
            self.assertEqual(conn.outbuf, b"llo\n")
            self.assertEqual(
                transport._selector.get_key(handle).events,
                selectors.EVENT_READ | selectors.EVENT_WRITE,
            )
            self.assertEqual(self.request(server, client, b""), b"hello\n")
        self.assertFalse(conn.outbuf)
        self.assertEqual(
            transport._selector.get_key(handle).events, selectors.EVENT_READ
        )

    def test_half_close_flushes_queued_reply(self):
        for command in (b"ping\n", b"quit\n"):
            with self.subTest(command=command):
                server = self.start_server()
                client = self.connect()
                server.poll(SHORT_TIMEOUT)
                conn, = server._transport._connections
                handle = conn.handle
                with mock.patch.object(conn, "handle", wraps=handle) as sock:
                    sock.send.side_effect = BlockingIOError
                    client.sendall(command)
                    client.shutdown(socket.SHUT_WR)
                    server.poll(SHORT_TIMEOUT)  # Read command, queue reply.
                    server.poll(SHORT_TIMEOUT)  # EOF while blocked.
                    self.assertEqual(conn.outbuf, b"ok\n")
                    sock.send.side_effect = handle.send
                    if command == b"quit\n":
                        server.flush_quit_reply()
                        reply = client.recv(4096)
                    else:
                        reply = self.request(server, client, b"")
                    self.assertEqual(reply, b"ok\n")
                    self.assertTrue(conn.closed)
                server.stop()

    def test_wait_failure_stops_paused_session(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"disable\n"), b"ok\n")
        error = OSError(errno.EBADF, "bad descriptor")
        with (
            mock.patch.object(
                server._transport._selector, "select", side_effect=error
            ),
            captured_stderr() as stderr,
        ):
            server.poll(timeout=0)
        self.assertIn("control socket failed", stderr.getvalue())
        self.assertFalse(server.running)
        self.assertFalse(server.enabled)

    def test_accept_failure_keeps_sampling(self):
        server = self.start_server()
        self.connect()
        error = OSError(errno.EMFILE, "too many files")
        with (
            mock.patch.object(server._transport, "_accept", side_effect=error),
            captured_stderr() as stderr,
        ):
            server.poll(timeout=SHORT_TIMEOUT)
            server.poll(timeout=0)
        self.assertEqual(stderr.getvalue().count("control socket failed"), 1)
        self.assertTrue(server.running)
        self.assertFalse(os.path.exists(self.path))

    def test_accept_ignores_transient_errors(self):
        server = self.start_server()
        with mock.patch.object(server._transport, "_listener") as listener:
            for error in (
                BlockingIOError, InterruptedError, ConnectionAbortedError,
            ):
                with self.subTest(error=error):
                    listener.accept.side_effect = error
                    self.assertIsNone(server._transport._accept())


class PipeClient:
    """Expose socket-like methods for the shared protocol tests."""

    def __init__(self, path):
        self.handle = _winapi.CreateFile(
            path, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
            0, _winapi.NULL, _winapi.OPEN_EXISTING,
            _winapi.FILE_FLAG_OVERLAPPED, _winapi.NULL,
        )
        self.operations = []
        self.read = None

    def sendall(self, data):
        operation, _ = _winapi.WriteFile(self.handle, data, overlapped=True)
        self.operations.append(operation)

    def recv(self, size):
        try:
            if self.read is None:
                self.read, _ = _winapi.ReadFile(
                    self.handle, size, overlapped=True
                )
                self.operations.append(self.read)
            if (_winapi.WaitForSingleObject(self.read.event, 0)
                    != _winapi.WAIT_OBJECT_0):
                raise BlockingIOError
            _, error = self.read.GetOverlappedResult(False)
            if error:
                raise OSError(error, "pipe read failed")
            data = self.read.getbuffer()
            self.read = None
            return data
        except OSError as exc:
            if getattr(exc, "winerror", None) == _winapi.ERROR_BROKEN_PIPE:
                return b""
            raise

    def close(self):
        if self.handle is None:
            return
        try:
            for operation in self.operations:
                try:
                    operation.cancel()
                finally:
                    try:
                        operation.GetOverlappedResult(True)
                    except OSError:
                        pass
        finally:
            _winapi.CloseHandle(self.handle)
            self.handle = None


@unittest.skipUnless(os.name == "nt", "Windows named pipes")
class NamedPipeControlServerTests(ControlServerTests, unittest.TestCase):
    def setUp(self):
        self.path = rf"\\.\pipe\{os_helper.TESTFN}"
        self.address = f"pipe:{os_helper.TESTFN}"

    def connect(self):
        client = PipeClient(self.path)
        self.addCleanup(client.close)
        return client

    def test_stop_with_pending_accept(self):
        server = self.start_server()
        server.stop()
        server.stop()
        self.assertIsNone(server._transport._listener)
        replacement = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(replacement, client, b"ping\n"), b"ok\n")

    def test_stop_with_pending_write(self):
        server = self.start_server()
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")
        conn, = server._transport._connections
        chunk = b"x" * (_MAX_OUTBUF_BYTES * 3 // 4)
        server._transport.send(conn, chunk)
        server._transport.send(conn, chunk)
        self.assertIsNotNone(conn.write_op)
        server.stop()
        self.assertTrue(conn.closed)
        self.assertIsNone(conn.read_op)
        self.assertIsNone(conn.write_op)

    def test_disconnected_client_does_not_stop_server(self):
        server = self.start_server()
        client = self.connect()
        client.close()
        server.poll(timeout=0.05)
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")

    def test_start_retries_disconnected_client(self):
        connect = _winapi.ConnectNamedPipe

        def disconnect(handle, *, overlapped):
            self.connect().close()
            return connect(handle, overlapped=overlapped)

        with mock.patch.object(_winapi, "ConnectNamedPipe", disconnect):
            server = self.start_server()
        server.poll(timeout=0)
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")

    def test_relisten_retries_disconnected_client(self):
        server = self.start_server()
        self.connect()
        error = OSError("client disconnected")
        error.winerror = _winapi.ERROR_NO_DATA
        with mock.patch.object(_winapi, "ConnectNamedPipe", side_effect=error):
            server.poll(timeout=SHORT_TIMEOUT)
        self.assertIsNone(server._transport._listener)
        server.poll(timeout=0)
        self.assertIsNotNone(server._transport._listener)
        client = self.connect()
        self.assertEqual(self.request(server, client, b"ping\n"), b"ok\n")

    def test_relisten_failure_closes_both_pipe_handles(self):
        server = self.start_server()
        self.connect()
        transport = server._transport
        handle = transport._listener
        error = OSError("access denied")
        error.winerror = _winapi.ERROR_ACCESS_DENIED
        with (
            mock.patch.object(_winapi, "ConnectNamedPipe", side_effect=error),
            mock.patch.object(
                _winapi, "CloseHandle", wraps=_winapi.CloseHandle
            ) as close,
            captured_stderr() as stderr,
        ):
            server.poll(timeout=SHORT_TIMEOUT)
        self.assertIn("control pipe failed", stderr.getvalue())
        self.assertTrue(server.running)
        self.assertEqual(close.call_count, 2)
        self.assertEqual(close.call_args, mock.call(handle))
        self.assertIsNone(transport._listener)
        self.assertFalse(transport._connections)

    def test_read_failure_closes_accepted_pipe(self):
        server = self.start_server()
        client = self.connect()
        error = OSError("access denied")
        error.winerror = _winapi.ERROR_ACCESS_DENIED
        with (
            mock.patch.object(_winapi, "ReadFile", side_effect=error),
            captured_stderr() as stderr,
        ):
            server.poll(timeout=SHORT_TIMEOUT)
            server.poll(timeout=0)
        self.assertIn("control pipe failed", stderr.getvalue())
        self.assertTrue(server.running)
        client.close()
        self.start_server()


class ControlAddressTests(unittest.TestCase):
    def test_missing_path_or_name(self):
        for address in ("", "tachyon", ":path", "unix:", "pipe:"):
            with self.subTest(address=address):
                with self.assertRaisesRegex(
                    SamplingControlAddressError, "expected unix:PATH"
                ):
                    ControlServer(address)

    def test_unsupported_transport(self):
        address = "unix:/tmp/sock" if os.name == "nt" else "pipe:tachyon"
        with self.assertRaisesRegex(
            SamplingControlAddressError, "unsupported transport"
        ):
            ControlServer(address)

    @unittest.skipIf(os.name == "nt", "Unix byte paths")
    def test_unix_path_preserves_bytes(self):
        path = b"/tmp/tachyon-\xff.sock"
        server = ControlServer(f"unix:{os.fsdecode(path)}")
        self.assertEqual(os.fsencode(server._transport._address), path)

    def test_pipe_name_rejects_paths(self):
        for name in (r"\\.\pipe\tachyon", r"\\remote\pipe\tachyon", r"a\b"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(
                    SamplingControlAddressError, "backslash"
                ):
                    NamedPipeTransport(name, None)


class ControlCLITests(unittest.TestCase):
    address = "pipe:tachyon" if os.name == "nt" else "unix:/tmp/ignored.sock"

    def assert_cli_error(self, message, *args):
        with (
            mock.patch("sys.argv", ["profiler", *args]),
            captured_stderr() as stderr,
            self.assertRaises(SystemExit) as cm,
        ):
            cli.main()
        self.assertEqual(cm.exception.code, 2)
        self.assertIn(message, stderr.getvalue())

    def test_cli_rejects_control_with_subprocesses(self):
        self.assert_cli_error(
            "--control: not allowed with argument --subprocesses",
            "attach", "--subprocesses", "--control", self.address, "123",
        )

    def test_cli_rejects_bad_address(self):
        self.assert_cli_error(
            "--control: unsupported transport",
            "attach", "--control", "fifo:/tmp/x", "123",
        )

    def check_control_forwarded(self, sampler, *options):
        for command, target in (("attach", "123"), ("run", __file__)):
            argv = ["profiler", command, "--control", self.address,
                    *options, target]
            with (
                self.subTest(command=command),
                mock.patch("sys.argv", argv),
                mock.patch("profiling.sampling._control.ControlServer") as cls,
                mock.patch.object(
                    cli, "_is_process_running", return_value=True
                ),
                mock.patch.object(cli, "_run_with_sync") as launch,
                mock.patch.object(cli, "_handle_output"),
                mock.patch.object(cli, sampler) as sample,
            ):
                launch.return_value.pid = 123
                launch.return_value.stderr = None
                cli.main()
                cls.assert_called_once_with(self.address)
                sample.assert_called_once()
                self.assertIs(
                    sample.call_args.kwargs.get("control_server"),
                    cls.return_value,
                )

    def test_cli_forwards_control(self):
        self.check_control_forwarded("sample")

    @unittest.skipIf(cli.LiveStatsCollector is None, "requires curses")
    def test_cli_forwards_control_with_live(self):
        self.check_control_forwarded("sample_live", "--live")

    def test_cli_saves_profile_after_control_failure(self):
        frame = MockFrameInfo("script.py", 10, "work")
        stack = [MockInterpreterInfo(0, [MockThreadInfo(1, [frame])])]
        argv = ["profiler", "attach", "--control", self.address,
                "--collapsed", "-o", "profile.txt", str(os.getpid())]
        with (
            os_helper.temp_cwd(),
            mock.patch("sys.argv", argv),
            mock.patch("_remote_debugging.RemoteUnwinder") as unwinder,
            mock.patch.object(_control, "_create_transport") as create,
            captured_stdout(),
            captured_stderr() as stderr,
        ):
            unwinder.return_value.get_stack_trace.side_effect = [
                stack, ProcessLookupError,
            ]
            transport = create.return_value
            transport.poll.side_effect = SamplingControlError("channel failed")
            cli.main()
            profile = Path("profile.txt").read_text(encoding="utf-8")
        self.assertIn("channel failed", stderr.getvalue())
        self.assertIn("script.py:work:10", profile)
        transport.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
