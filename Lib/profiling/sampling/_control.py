"""Control runtime for the sampling profiler."""

import os
import selectors
import signal
import socket
import sys
import threading
import time
from contextlib import ExitStack, contextmanager

from .errors import SamplingControlError, SamplingControlAddressError

if os.name == "nt":
    import _winapi


_MAX_OUTBUF_BYTES = 16 * 1024
_MAX_INBUF_BYTES = 4 * 1024
_MAX_CONNECTIONS = 4
_SOCKET_PERMISSIONS = 0o600
_QUIT_TIMEOUT = 1.0
_PIPE_REJECT_REMOTE_CLIENTS = 0x8  # not exported by _winapi


def _create_transport(address, on_data):
    kind, _, path = address.partition(":")
    if not kind or not path:
        raise SamplingControlAddressError("expected unix:PATH or pipe:NAME")

    if kind == "unix" and os.name != "nt":
        return SocketTransport(path, on_data)
    if kind == "pipe" and os.name == "nt":
        return NamedPipeTransport(path, on_data)
    raise SamplingControlAddressError(
        f"unsupported transport {kind!r} on this platform"
    )


_ACCEPT = sentinel("_ACCEPT")  # event source for the listener


class _Connection:
    def __init__(self, handle):
        self.handle = handle
        self.inbuf = bytearray()
        self.outbuf = bytearray()
        self.close_after_write = False

    @property
    def closed(self):
        return self.handle is None


class Transport:
    """Non-blocking transport for the sampling profiler.

    Subclasses handle I/O. The base class manages connections,
    queues unsent data and passes incoming data to on_data(conn, chunk).
    """

    def __init__(self, address, on_data):
        self._address = address
        self._on_data = on_data
        self._connections = set()

    def _listen(self):
        """Start accepting clients. Raise OSError on failure."""
        raise NotImplementedError

    def _close_server(self):
        raise NotImplementedError

    def _wait(self, timeout):
        """Return (conn, events) pairs. Use _ACCEPT for the listener."""
        raise NotImplementedError

    def _accept(self):
        """Return a new connection, or None if no client is waiting."""
        raise NotImplementedError

    def _recv(self, conn):
        """Return bytes, b"" at EOF, or None when nothing is ready."""
        raise NotImplementedError

    def _send(self, conn):
        """Return the number of bytes sent, or None if still pending.

        Arrange for write notifications while data remains unsent.
        The caller may append to conn.outbuf between calls, but must
        leave the unsent prefix intact until the write completes.
        """
        raise NotImplementedError

    def _close(self, conn):
        raise NotImplementedError

    def start(self):
        try:
            self._listen()
        except OSError as exc:
            self._close_server()
            raise SamplingControlError(
                f"failed to start {self._description} {self._address!r}: {exc}"
            ) from exc

    def stop(self):
        with ExitStack() as stack:
            stack.callback(self._close_server)
            for conn in self._connections:
                stack.callback(self.close_connection, conn)

    def poll(self, timeout):
        try:
            for conn, events in self._wait(timeout):
                if conn is _ACCEPT:
                    self._accept_connection()
                    continue
                if events & selectors.EVENT_READ and not conn.closed:
                    self._read(conn)
                if events & selectors.EVENT_WRITE and not conn.closed:
                    self._flush(conn)
        except OSError as exc:
            raise SamplingControlError(
                f"{self._description} failed: {exc}"
            ) from exc

    def send(self, conn, data):
        conn.outbuf.extend(data)
        if len(conn.outbuf) > _MAX_OUTBUF_BYTES:
            self.close_connection(conn)
            return
        self._flush(conn)

    def close_connection(self, conn, *, after_flush=False):
        if conn not in self._connections:
            return
        if after_flush and conn.outbuf:
            conn.close_after_write = True
            return
        self._connections.discard(conn)
        self._close(conn)

    def _accept_connection(self):
        conn = self._accept()
        if conn is None:
            return
        if len(self._connections) >= _MAX_CONNECTIONS:
            self._close(conn)
            return
        self._connections.add(conn)

    def _read(self, conn):
        try:
            chunk = self._recv(conn)
        except OSError:
            self.close_connection(conn)
            return
        if chunk is None:
            return
        if not chunk:
            self.close_connection(conn)
            return
        if not conn.close_after_write:
            self._on_data(conn, chunk)

    def _flush(self, conn):
        while conn.outbuf:
            try:
                sent = self._send(conn)
            except OSError:
                self.close_connection(conn)
                return
            if sent is None:
                return
            if sent == 0:
                self.close_connection(conn)
                return
            del conn.outbuf[:sent]

        if conn.close_after_write:
            self.close_connection(conn)


class SocketTransport(Transport):
    _description = "control socket"

    def __init__(self, address, on_data):
        super().__init__(address, on_data)
        self._selector = None
        self._listener = None
        self._created_stat = None

    def _listen(self):
        self._selector = selectors.DefaultSelector()
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._cleanup_path = self._address
        if not os.path.isabs(self._address):
            self._cleanup_path = os.path.join(os.getcwd(), self._address)
        self._listener.bind(self._address)
        self._created_stat = os.lstat(self._cleanup_path)
        os.chmod(self._cleanup_path, _SOCKET_PERMISSIONS)
        self._listener.listen(socket.SOMAXCONN)
        self._listener.setblocking(False)
        self._selector.register(self._listener, selectors.EVENT_READ, _ACCEPT)

    def _close_server(self):
        if self._selector is not None:
            self._selector.close()
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.close()

        created_stat, self._created_stat = self._created_stat, None
        if created_stat is None:
            return
        try:
            current_stat = os.lstat(self._cleanup_path)
            if os.path.samestat(current_stat, created_stat):
                os.unlink(self._cleanup_path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise SamplingControlError(
                f"failed to remove control socket "
                f"{self._cleanup_path!r}: {exc}"
            ) from exc

    def _wait(self, timeout):
        ready = self._selector.select(timeout)
        return [(key.data, events) for key, events in ready]

    def _accept(self):
        try:
            sock, _addr = self._listener.accept()
        except (BlockingIOError, InterruptedError, ConnectionAbortedError):
            return None
        conn = _Connection(sock)
        try:
            sock.setblocking(False)
            self._selector.register(sock, selectors.EVENT_READ, conn)
        except OSError:
            self._close(conn)
            return None
        return conn

    def _recv(self, conn):
        try:
            chunk = conn.handle.recv(_MAX_INBUF_BYTES)
        except (BlockingIOError, InterruptedError):
            return None
        if not chunk and conn.outbuf:
            # The peer may still expect a reply after shutdown(SHUT_WR).
            conn.close_after_write = True
            self._selector.modify(conn.handle, selectors.EVENT_WRITE, conn)
            return None
        return chunk

    def _send(self, conn):
        try:
            sent = conn.handle.send(conn.outbuf)
        except (BlockingIOError, InterruptedError):
            sent = None

        if conn.close_after_write:
            events = selectors.EVENT_WRITE
        elif sent is None or sent < len(conn.outbuf):
            events = selectors.EVENT_READ | selectors.EVENT_WRITE
        else:
            events = selectors.EVENT_READ
        self._selector.modify(conn.handle, events, conn)
        return sent

    def _close(self, conn):
        handle, conn.handle = conn.handle, None
        try:
            self._selector.unregister(handle)
        except KeyError:
            pass
        finally:
            handle.close()


class _PipeConnection(_Connection):
    def __init__(self, handle):
        super().__init__(handle)
        self.read_op = None
        self.write_op = None


class NamedPipeTransport(Transport):
    _description = "control pipe"

    def __init__(self, name, on_data):
        if "\\" in name:
            raise SamplingControlAddressError(
                "pipe name must not contain a backslash"
            )
        super().__init__(rf"\\.\pipe\{name}", on_data)
        self._listener = None
        self._accept_op = None

    def _listen(self, *, first=True):
        flags = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
        if first:
            flags |= _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE
        handle = _winapi.CreateNamedPipe(
            self._address, flags,
            _PIPE_REJECT_REMOTE_CLIENTS,
            _winapi.PIPE_UNLIMITED_INSTANCES,
            _MAX_OUTBUF_BYTES, _MAX_INBUF_BYTES, 0, _winapi.NULL,
        )
        try:
            accept_op = _winapi.ConnectNamedPipe(handle, overlapped=True)
        except BaseException as exc:
            _winapi.CloseHandle(handle)
            # A client may have connected and already closed its end
            # of the pipe. Try again on the next poll.
            if (isinstance(exc, OSError)
                    and exc.winerror == _winapi.ERROR_NO_DATA):
                return
            raise
        self._listener = handle
        self._accept_op = accept_op

    def _close_server(self):
        listener, self._listener = self._listener, None
        accept_op, self._accept_op = self._accept_op, None
        if listener is not None:
            self._close_handle(listener, accept_op)

    @staticmethod
    def _close_handle(handle, *operations):
        try:
            for operation in operations:
                if operation is None:
                    continue
                try:
                    operation.cancel()
                finally:
                    try:
                        operation.GetOverlappedResult(True)
                    except OSError:
                        pass
        finally:
            _winapi.CloseHandle(handle)

    @staticmethod
    def _completed(operation):
        return (_winapi.WaitForSingleObject(operation.event, 0)
                == _winapi.WAIT_OBJECT_0)

    def _wait(self, timeout):
        if self._accept_op is None:
            self._listen(first=not self._connections)
        ready = []
        handles = []
        if self._accept_op is not None:
            handles.append(self._accept_op.event)
        for conn in self._connections:
            if conn.read_op is None:
                conn.read_op = self._start_read(conn)
            if conn.read_op is not None:
                handles.append(conn.read_op.event)
            else:
                ready.append((conn, selectors.EVENT_READ))
            if conn.write_op is not None:
                handles.append(conn.write_op.event)
        if not handles:
            if not ready and timeout > 0:
                time.sleep(timeout)
            return ready

        milliseconds = 0 if ready else max(0, int(timeout * 1000))
        result = _winapi.WaitForMultipleObjects(handles, False, milliseconds)
        if result == _winapi.WAIT_TIMEOUT:
            return ready

        if self._accept_op is not None and self._completed(self._accept_op):
            ready.append((_ACCEPT, selectors.EVENT_READ))
        for conn in self._connections:
            events = 0
            if conn.read_op is not None and self._completed(conn.read_op):
                events |= selectors.EVENT_READ
            if conn.write_op is not None and self._completed(conn.write_op):
                events |= selectors.EVENT_WRITE
            if events:
                ready.append((conn, events))
        return ready

    def _accept(self):
        handle, accept_op = self._listener, self._accept_op
        try:
            _, error = accept_op.GetOverlappedResult(False)
        except OSError:
            error = True
        # Keep the pipe name in use while creating the next instance.
        self._listener = self._accept_op = None
        try:
            self._listen(first=False)
        except BaseException:
            self._close_handle(handle, accept_op)
            raise
        if error:
            _winapi.CloseHandle(handle)
            return None
        return _PipeConnection(handle)

    @staticmethod
    def _start_read(conn):
        try:
            op, _ = _winapi.ReadFile(
                conn.handle, _MAX_INBUF_BYTES, overlapped=True
            )
        except OSError as exc:
            if exc.winerror in (
                _winapi.ERROR_BROKEN_PIPE,
                _winapi.ERROR_NO_DATA,
            ):
                return None
            raise
        return op

    def _recv(self, conn):
        op = conn.read_op
        if op is None:
            return b""
        _, error = op.GetOverlappedResult(False)
        if error:
            raise OSError(error, "pipe read failed")
        conn.read_op = None
        # A zero-byte write can complete a read without signaling EOF.
        return op.getbuffer() or None

    def _send(self, conn):
        op = conn.write_op
        if op is None:
            # Copy the buffer because more replies can arrive while
            # the overlapped write is pending.
            op, error = _winapi.WriteFile(
                conn.handle, bytes(conn.outbuf), overlapped=True
            )
            if error:
                conn.write_op = op
                return None
        elif not self._completed(op):
            return None
        conn.write_op = None
        sent, error = op.GetOverlappedResult(False)
        if error:
            raise OSError(error, "pipe write failed")
        return sent

    def _close(self, conn):
        try:
            self._close_handle(conn.handle, conn.read_op, conn.write_op)
        finally:
            conn.handle = conn.read_op = conn.write_op = None


@contextmanager
def open_control(address):
    """Serve the control endpoint while the CLI command runs."""
    if address is None:
        yield None
        return

    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    server = ControlServer(address)
    with ExitStack() as stack:
        if (os.name == "posix"
                and threading.current_thread() is threading.main_thread()
                and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL):
            handler = signal.signal(signal.SIGTERM, terminate)
            stack.callback(signal.signal, signal.SIGTERM, handler)
        stack.callback(server.stop)
        server.start()
        yield server


class ControlServer:
    def __init__(self, address):
        self.enabled = True
        self.running = True
        self._quit_connection = None
        self._transport = _create_transport(address, self._process_input)

    def start(self):
        self._transport.start()

    def stop(self):
        if self._transport is None:
            return
        try:
            self._transport.stop()
        except (OSError, SamplingControlError) as exc:
            print(f"Warning: {exc}", file=sys.stderr)

    def poll(self, timeout):
        if self._transport is None:
            # The sampler also uses poll() to wait for the next sample.
            if timeout:
                time.sleep(timeout)
            return

        try:
            self._transport.poll(timeout)
        except (OSError, SamplingControlError) as exc:
            self.stop()
            self._transport = None
            # A paused session can no longer receive an enable command.
            if not self.enabled or not self.running:
                self.running = False
                action = "Stopping sampling."
            else:
                action = "Sampling will continue without the control channel."
            print(f"Warning: {exc}. {action}", file=sys.stderr)

    def flush_quit_reply(self):
        """Send any pending quit reply after sampling stops."""
        conn = self._quit_connection
        if conn is None or conn.closed:
            return
        deadline = time.monotonic() + _QUIT_TIMEOUT
        while not conn.closed:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.stop()
                break
            self.poll(remaining)

    def _process_input(self, conn, chunk):
        if not self.running:
            return
        conn.inbuf.extend(chunk)
        while (newline := conn.inbuf.find(b"\n", 0, _MAX_INBUF_BYTES)) != -1:
            raw = conn.inbuf.take_bytes(newline + 1)
            line = raw.decode("utf-8", "replace").strip()
            if not self._dispatch(conn, line):
                return
        if len(conn.inbuf) > _MAX_INBUF_BYTES:
            self._transport.close_connection(conn)

    def _dispatch(self, conn, command):
        """Handle one command and return whether to keep reading."""
        match command:
            case "enable" | "disable":
                self.enabled = command == "enable"
                reply = b"ok\n"
            case "quit":
                self.running = False
                self._quit_connection = conn
                self._transport.send(conn, b"ok\n")
                self._transport.close_connection(conn, after_flush=True)
                return False
            case "ping":
                reply = b"ok\n"
            case "status":
                reply = f"ok enabled={self.enabled}\n".encode("ascii")
            case _:
                reply = b"err unknown_command\n"

        self._transport.send(conn, reply)
        return not conn.closed
