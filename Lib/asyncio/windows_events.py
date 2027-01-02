"""Selector and proactor event loops for Windows."""

import sys

if sys.platform != 'win32':  # pragma: no cover
    raise ImportError('win32 only')

import _overlapped
import _winapi
import errno
import math
import msvcrt
import selectors
import signal
import socket
import struct
import threading
import time
import weakref

from . import base_events
from . import base_subprocess
from . import events
from . import futures
from . import exceptions
from . import proactor_events
from . import selector_events
from . import tasks
from . import windows_utils
from .log import logger


__all__ = (
    'SelectorEventLoop', 'ProactorEventLoop', 'IocpProactor',
    'EventLoop',
)


NULL = _winapi.NULL
INFINITE = _winapi.INFINITE
ERROR_INVALID_HANDLE = 6
WSAENOTSOCK = 10038
ERROR_CONNECTION_REFUSED = 1225
ERROR_CONNECTION_ABORTED = 1236

# Initial delay in seconds for connect_pipe() before retrying to connect
CONNECT_PIPE_INIT_DELAY = 0.001

# Maximum delay in seconds for connect_pipe() before retrying to connect
CONNECT_PIPE_MAX_DELAY = 0.100

# Maximum number of AFD polls in flight on one AFD handle.  With N polls on a
# handle, cancelling any one of them takes about O(N**2) time in the kernel,
# so cancelling them all takes about O(N**3); polls are spread over a pool
# of handles instead.  The approach and the limit come from Trio:
# https://github.com/python-trio/trio/blob/057924cee1e93bab18d2a1fb0ccb635d77611633/src/trio/_core/_io_windows.py#L274-L282
_AFD_GROUP_SIZE = 500

# AFD poll events which make a socket "readable" or "writable" for
# add_reader() and add_writer().  As with select(), errors and hangups wake
# up both, so that the callback observes them from its next recv()/send().
# These are the same sets as Trio's READABLE_FLAGS and WRITABLE_FLAGS.
_AFD_POLL_READABLE = (_overlapped.AFD_POLL_RECEIVE |
                      _overlapped.AFD_POLL_ACCEPT |
                      _overlapped.AFD_POLL_DISCONNECT |
                      _overlapped.AFD_POLL_ABORT |
                      _overlapped.AFD_POLL_LOCAL_CLOSE)
_AFD_POLL_WRITABLE = (_overlapped.AFD_POLL_SEND |
                      _overlapped.AFD_POLL_CONNECT_FAIL |
                      _overlapped.AFD_POLL_ABORT |
                      _overlapped.AFD_POLL_LOCAL_CLOSE)


class _OverlappedFuture(futures.Future):
    """Subclass of Future which represents an overlapped operation.

    Cancelling it will immediately cancel the overlapped operation.
    """

    def __init__(self, ov, *, loop=None):
        super().__init__(loop=loop)
        if self._source_traceback:
            del self._source_traceback[-1]
        self._ov = ov

    def _cancel_overlapped(self):
        if self._ov is None:
            return
        try:
            self._ov.cancel()
        except OSError as exc:
            context = {
                'message': 'Cancelling an overlapped future failed',
                'exception': exc,
                'future': self,
            }
            if self._source_traceback:
                context['source_traceback'] = self._source_traceback
            self._loop.call_exception_handler(context)
        self._ov = None

    def cancel(self, msg=None):
        self._cancel_overlapped()
        return super().cancel(msg=msg)

    def set_exception(self, exception):
        super().set_exception(exception)
        self._cancel_overlapped()

    def set_result(self, result):
        super().set_result(result)
        self._ov = None


class _BaseWaitHandleFuture(futures.Future):
    """Subclass of Future which represents a wait handle."""

    def __init__(self, ov, handle, wait_handle, *, loop=None):
        super().__init__(loop=loop)
        if self._source_traceback:
            del self._source_traceback[-1]
        # Keep a reference to the Overlapped object to keep it alive until the
        # wait is unregistered
        self._ov = ov
        self._handle = handle
        self._wait_handle = wait_handle

        # Should we call UnregisterWaitEx() if the wait completes
        # or is cancelled?
        self._registered = True

    def _poll(self):
        # non-blocking wait: use a timeout of 0 millisecond
        return (_winapi.WaitForSingleObject(self._handle, 0) ==
                _winapi.WAIT_OBJECT_0)

    def _unregister_wait_cb(self, fut):
        # The wait was unregistered: it's not safe to destroy the Overlapped
        # object
        self._ov = None

    def _unregister_wait(self):
        if not self._registered:
            return
        self._registered = False

        wait_handle = self._wait_handle
        self._wait_handle = None
        try:
            _overlapped.UnregisterWait(wait_handle)
        except OSError as exc:
            if exc.winerror != _overlapped.ERROR_IO_PENDING:
                context = {
                    'message': 'Failed to unregister the wait handle',
                    'exception': exc,
                    'future': self,
                }
                if self._source_traceback:
                    context['source_traceback'] = self._source_traceback
                self._loop.call_exception_handler(context)
                return
            # ERROR_IO_PENDING means that the unregister is pending

        self._unregister_wait_cb(None)

    def cancel(self, msg=None):
        self._unregister_wait()
        return super().cancel(msg=msg)

    def set_exception(self, exception):
        self._unregister_wait()
        super().set_exception(exception)

    def set_result(self, result):
        self._unregister_wait()
        super().set_result(result)


class _WaitCancelFuture(_BaseWaitHandleFuture):
    """Subclass of Future which represents a wait for the cancellation of a
    _WaitHandleFuture using an event.
    """

    def __init__(self, ov, event, wait_handle, *, loop=None):
        super().__init__(ov, event, wait_handle, loop=loop)

        self._done_callback = None

    def cancel(self):
        raise RuntimeError("_WaitCancelFuture must not be cancelled")

    def set_result(self, result):
        super().set_result(result)
        if self._done_callback is not None:
            self._done_callback(self)

    def set_exception(self, exception):
        super().set_exception(exception)
        if self._done_callback is not None:
            self._done_callback(self)


class _WaitHandleFuture(_BaseWaitHandleFuture):
    def __init__(self, ov, handle, wait_handle, proactor, *, loop=None):
        super().__init__(ov, handle, wait_handle, loop=loop)
        self._proactor = proactor
        self._unregister_proactor = True
        self._event = _overlapped.CreateEvent(None, True, False, None)
        self._event_fut = None

    def _unregister_wait_cb(self, fut):
        if self._event is not None:
            _winapi.CloseHandle(self._event)
            self._event = None
            self._event_fut = None

        # If the wait was cancelled, the wait may never be signalled, so
        # it's required to unregister it. Otherwise, IocpProactor.close() will
        # wait forever for an event which will never come.
        #
        # If the IocpProactor already received the event, it's safe to call
        # _unregister() because we kept a reference to the Overlapped object
        # which is used as a unique key.
        self._proactor._unregister(self._ov)
        self._proactor = None

        super()._unregister_wait_cb(fut)

    def _unregister_wait(self):
        if not self._registered:
            return
        self._registered = False

        wait_handle = self._wait_handle
        self._wait_handle = None
        try:
            _overlapped.UnregisterWaitEx(wait_handle, self._event)
        except OSError as exc:
            if exc.winerror != _overlapped.ERROR_IO_PENDING:
                context = {
                    'message': 'Failed to unregister the wait handle',
                    'exception': exc,
                    'future': self,
                }
                if self._source_traceback:
                    context['source_traceback'] = self._source_traceback
                self._loop.call_exception_handler(context)
                return
            # ERROR_IO_PENDING is not an error, the wait was unregistered

        self._event_fut = self._proactor._wait_cancel(self._event,
                                                      self._unregister_wait_cb)


class PipeServer(object):
    """Class representing a pipe server.

    This is much like a bound, listening socket.
    """
    def __init__(self, address):
        self._address = address
        self._free_instances = weakref.WeakSet()
        # initialize the pipe attribute before calling _server_pipe_handle()
        # because this function can raise an exception and the destructor calls
        # the close() method
        self._pipe = None
        self._accept_pipe_future = None
        self._pipe = self._server_pipe_handle(True)

    def _get_unconnected_pipe(self):
        # Create new instance and return previous one.  This ensures
        # that (until the server is closed) there is always at least
        # one pipe handle for address.  Therefore if a client attempt
        # to connect it will not fail with FileNotFoundError.
        tmp, self._pipe = self._pipe, self._server_pipe_handle(False)
        return tmp

    def _server_pipe_handle(self, first):
        # Return a wrapper for a new pipe handle.
        if self.closed():
            return None
        flags = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
        if first:
            flags |= _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE
        h = _winapi.CreateNamedPipe(
            self._address, flags,
            _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE |
            _winapi.PIPE_WAIT,
            _winapi.PIPE_UNLIMITED_INSTANCES,
            windows_utils.BUFSIZE, windows_utils.BUFSIZE,
            _winapi.NMPWAIT_WAIT_FOREVER, _winapi.NULL)
        pipe = windows_utils.PipeHandle(h)
        self._free_instances.add(pipe)
        return pipe

    def closed(self):
        return (self._address is None)

    def close(self):
        if self._accept_pipe_future is not None:
            self._accept_pipe_future.cancel()
            self._accept_pipe_future = None
        # Close all instances which have not been connected to by a client.
        if self._address is not None:
            for pipe in self._free_instances:
                pipe.close()
            self._pipe = None
            self._address = None
            self._free_instances.clear()

    __del__ = close


class _WindowsSelectorEventLoop(selector_events.BaseSelectorEventLoop):
    """Windows version of selector event loop."""

    def run_forever(self):
        self._check_closed()
        if threading.current_thread() is not threading.main_thread():
            # The wakeup fd can only be installed from the main thread.
            return super().run_forever()
        # select() is not interrupted by signals on Windows: use the
        # self-pipe as the wakeup fd, so that a signal (ex: CTRL+C)
        # wakes up the event loop. The previous wakeup fd is restored
        # when the loop stops as it can belong to another event loop.
        old_fd = signal.set_wakeup_fd(self._csock.fileno())
        try:
            super().run_forever()
        finally:
            signal.set_wakeup_fd(old_fd)


class _AFDGroup:
    """An AFD handle and the number of polls in flight on it."""

    __slots__ = ('handle', 'size')

    def __init__(self, handle):
        self.handle = handle
        self.size = 0


class _FdPoll:
    """Reader and writer callbacks registered for one socket."""

    __slots__ = ('fileobj', 'base_socket', 'reader', 'writer',
                 'future', 'poll_mask', 'rearming', 'closed')

    def __init__(self, fileobj, base_socket):
        self.fileobj = fileobj
        self.base_socket = base_socket
        self.reader = None
        self.writer = None
        # The AFD poll in flight, and the AFD_POLL_* mask it waits for
        self.future = None
        self.poll_mask = 0
        # True between a poll completing and the callbacks it triggered
        # having run; the next poll is only submitted after that.
        self.rearming = False
        # True once the socket was closed while registered, or could not be
        # polled any more: its handle may even be reused by another socket.
        self.closed = False


class ProactorEventLoop(proactor_events.BaseProactorEventLoop):
    """Windows version of proactor event loop using IOCP."""

    def __init__(self, proactor=None):
        if proactor is None:
            proactor = IocpProactor()
        super().__init__(proactor)
        self._fd_polls = {}  # socket handle => _FdPoll
        self._fd_poll_futures = {}  # AFD poll in flight => (handle, _FdPoll)

    def close(self):
        if not self.is_running() and not self.is_closed():
            # Must happen before the proactor is closed, which waits for
            # the cancelled polls to complete.
            for fd, state in list(self._fd_polls.items()):
                self._drop_fd_poll(fd, state)
            self._fd_poll_futures.clear()
        super().close()

    def _process_events(self, event_list):
        # Like the selector event loop, handle the polls that completed
        # before this iteration's ready callbacks run, so that the reader and
        # writer callbacks they wake run in this iteration too.
        for fut in event_list:
            self._fd_poll_completed(fut)

    def add_reader(self, fd, callback, *args):
        """Add a reader callback."""
        self._ensure_fd_no_transport(fd)
        self._add_reader(fd, callback, *args)

    def remove_reader(self, fd):
        """Remove a reader callback."""
        self._ensure_fd_no_transport(fd)
        return self._remove_reader(fd)

    def add_writer(self, fd, callback, *args):
        """Add a writer callback."""
        self._ensure_fd_no_transport(fd)
        self._add_writer(fd, callback, *args)

    def remove_writer(self, fd):
        """Remove a writer callback."""
        self._ensure_fd_no_transport(fd)
        return self._remove_writer(fd)

    # Like the selector event loop's, the private methods skip the transport
    # check, and _add_reader() and _add_writer() return the new handle.

    def _add_reader(self, fd, callback, *args, context=None):
        return self._add_fd_callback(fd, True, callback, args, context)

    def _remove_reader(self, fd):
        return self._remove_fd_callback(fd, True)

    def _add_writer(self, fd, callback, *args, context=None):
        return self._add_fd_callback(fd, False, callback, args, context)

    def _remove_writer(self, fd):
        return self._remove_fd_callback(fd, False)

    # Readiness callbacks are implemented with IOCTL_AFD_POLL requests, which
    # complete on the proactor's completion port like any other overlapped
    # operation.  At most one poll is in flight per socket, covering the
    # union of the reader and writer interest.  Adding a callback always
    # cancels it and submits a new one, since the handle may now belong to
    # another socket; removing one keeps it, if it still covers the
    # interest.  Polls are level triggered, so readiness reported by a
    # cancelled poll is picked up again by its replacement.
    # This follows the design of Trio's Windows backend (_refresh_afd() in
    # trio/_core/_io_windows.py), which in turn learned from wepoll and
    # libuv.
    #
    # To match the selector event loop, a poll is only re-armed after the
    # callbacks it triggered have run: a callback which consumes all the
    # pending data is not called again spuriously.

    def _drop_fd_callbacks(self, fd):
        # Like the selector event loop, where the transport's or server's
        # own reader replaces the one registered before.
        state = self._fd_polls.get(fd)
        if state is not None:
            self._drop_fd_poll(fd, state)

    def _fd_poll_key(self, fileobj):
        try:
            return selectors._fileobj_to_fd(fileobj)
        except ValueError:
            # Like selectors, look for a closed file object by identity
            for fd, state in self._fd_polls.items():
                if state.fileobj is fileobj:
                    return fd
            raise

    def _add_fd_callback(self, fileobj, is_reader, callback, args, context):
        self._check_closed()
        fd = selectors._fileobj_to_fd(fileobj)
        handle = events.Handle(callback, args, self, context=context)
        state = self._fd_polls.get(fd)
        if state is not None and state.closed:
            # The registered socket was closed, so its callbacks are dead
            # and the handle number now belongs to another socket, if any.
            # Drop them even if the new registration below fails.
            self._drop_fd_poll(fd, state)
            state = None
        new = state is None
        if new:
            state = _FdPoll(fileobj, _overlapped.GetBaseSocket(fd))
            self._fd_polls[fd] = state

        if is_reader:
            old, state.reader = state.reader, handle
        else:
            old, state.writer = state.writer, handle

        try:
            if not new:
                # If the registered socket was closed without removing its
                # callbacks, and AFD_POLL_LOCAL_CLOSE was not processed yet,
                # its handle may now belong to fileobj: refresh the socket
                # and always submit a new poll for it.
                state.base_socket = _overlapped.GetBaseSocket(fd)
                state.fileobj = fileobj
            self._update_fd_poll(fd, state, resubmit=True)
        except BaseException as exc:
            if is_reader:
                state.reader = old
            else:
                state.writer = old
            if (isinstance(exc, OSError)
                    and exc.winerror in (ERROR_INVALID_HANDLE, WSAENOTSOCK)
                    and (state.reader is not None
                         or state.writer is not None)):
                # The socket was closed while its other callbacks were
                # registered.  Handle them as when re-arming the poll
                # finds this out, then report the error to the caller.
                self._close_fd_poll(state)
                raise
            try:
                self._update_fd_poll(fd, state)
            except OSError:
                self._drop_fd_poll(fd, state)
            raise

        if old is not None:
            old.cancel()
        return handle

    def _remove_fd_callback(self, fileobj, is_reader):
        if self.is_closed():
            return False
        fd = self._fd_poll_key(fileobj)
        state = self._fd_polls.get(fd)
        if state is None:
            return False

        if is_reader:
            handle, state.reader = state.reader, None
        else:
            handle, state.writer = state.writer, None
        if handle is None:
            return False

        handle.cancel()
        self._update_fd_poll_or_drop(fd, state)
        return True

    def _update_fd_poll(self, fd, state, resubmit=False):
        mask = 0
        if state.reader is not None:
            mask |= _AFD_POLL_READABLE
        if state.writer is not None:
            mask |= _AFD_POLL_WRITABLE

        if state.future is not None:
            if not resubmit and mask and not mask & ~state.poll_mask:
                # The interest narrowed, and the poll in flight still covers
                # it.  Like wepoll and mio, keep it rather than cancelling
                # it: if it completes with an event nobody wants any more,
                # it is just re-armed with the narrower mask.
                return
            fut, state.future = state.future, None
            fut.cancel()

        if not mask:
            if self._fd_polls.get(fd) is state:
                del self._fd_polls[fd]
            return

        if state.rearming:
            return  # _rearm_fd_poll() will submit the poll
        if state.closed:
            return  # nothing left to poll

        # The proactor hashes the object it is given (to check it against
        # the sockets it stopped serving), so only pass a socket object.
        obj = state.fileobj
        if not isinstance(obj, socket.socket):
            obj = fd
        fut = self._proactor._afd_poll(obj, state.base_socket, mask,
                                        self._fd_poll_completed)
        state.future = fut
        state.poll_mask = mask
        self._fd_poll_futures[fut] = (fd, state)
        if fut.done():
            # It completed as it was submitted, so the proactor will not
            # report it either.
            self._fd_poll_completed(fut)

    def _fd_poll_completed(self, fut):
        entry = self._fd_poll_futures.pop(fut, None)
        if entry is not None:
            self._fd_poll_done(*entry, fut)

    def _fd_poll_done(self, fd, state, fut):
        if state.future is not fut or self._fd_polls.get(fd) is not state:
            return  # superseded or dropped
        state.future = None
        if fut.cancelled():
            # The proactor cancelled the poll because the loop stopped
            # serving the socket, which it is about to close.  Drop the
            # callbacks without notice, as closing the socket would.
            # (loop.close() drops all registrations before this point.)
            self._drop_fd_poll(fd, state)
            return

        exc = fut.exception()
        if exc is not None:
            if (isinstance(exc, OSError)
                    and exc.winerror in (ERROR_INVALID_HANDLE, WSAENOTSOCK)):
                # The socket was closed: treat it like AFD_POLL_LOCAL_CLOSE.
                ready = _overlapped.AFD_POLL_LOCAL_CLOSE
            else:
                # Let the callbacks find out from their next I/O call, and
                # re-arm the poll.  If the socket was closed in the
                # meantime, re-arming finds out.
                ready = ((_AFD_POLL_READABLE | _AFD_POLL_WRITABLE)
                         & ~_overlapped.AFD_POLL_LOCAL_CLOSE)
        else:
            # A poll can complete without any event, for example when
            # another poll with Exclusive set (as libuv uses) is issued for
            # the same socket.  Like wepoll, mio and libuv, just re-arm it.
            ready = fut.result()

        if ready & _overlapped.AFD_POLL_LOCAL_CLOSE:
            self._close_fd_poll(state)
            return
        # The events may be stale by the time the callbacks run (another
        # callback may have drained the socket), as with selectors; the
        # documentation tells callbacks to expect BlockingIOError.
        # Like the selector event loop, a callback whose handle was cancelled
        # directly is removed rather than run, so that its poll is not
        # re-armed for nothing (and completed straight away, in a busy loop).
        if state.reader is not None and ready & _AFD_POLL_READABLE:
            if state.reader._cancelled:
                state.reader = None
            else:
                self._add_callback(state.reader)
        if state.writer is not None and ready & _AFD_POLL_WRITABLE:
            if state.writer._cancelled:
                state.writer = None
            else:
                self._add_callback(state.writer)
        state.rearming = True
        self._add_callback(events.Handle(self._rearm_fd_poll, (fd, state),
                                          self, None))

    def _rearm_fd_poll(self, fd, state):
        state.rearming = False
        if self._fd_polls.get(fd) is state:
            self._update_fd_poll_or_drop(fd, state)

    def _close_fd_poll(self, state):
        # The socket was closed without removing its callbacks.  Wake them
        # once, so that they find out from their next I/O call, and stop
        # polling its handle, but keep them registered until they are
        # removed, like the selector event loop does.
        if state.closed:
            return
        state.closed = True
        if state.future is not None:
            # A poll may still be in flight if the closed socket was noticed
            # some other way; its completion must not wake them again.
            fut, state.future = state.future, None
            fut.cancel()
        for handle in (state.reader, state.writer):
            if handle is not None:
                self._add_callback(handle)

    def _update_fd_poll_or_drop(self, fd, state):
        try:
            self._update_fd_poll(fd, state)
        except OSError as exc:
            if exc.winerror == ERROR_INVALID_HANDLE:
                # The socket was closed since the last poll, without
                # AFD_POLL_LOCAL_CLOSE being reported (as wepoll and mio
                # also expect).
                self._close_fd_poll(state)
                return
            self._drop_fd_poll(fd, state)
            self.call_exception_handler({
                'message': f'Cannot poll file descriptor {state.fileobj!r}; '
                           f'its reader and writer callbacks were removed',
                'exception': exc,
            })

    def _drop_fd_poll(self, fd, state):
        for handle in (state.reader, state.writer):
            if handle is not None:
                handle.cancel()
        state.reader = state.writer = None
        if state.future is not None:
            fut, state.future = state.future, None
            fut.cancel()
        if self._fd_polls.get(fd) is state:
            del self._fd_polls[fd]

    def _run_forever_setup(self):
        assert self._self_reading_future is None
        self.call_soon(self._loop_self_reading)
        super()._run_forever_setup()

    def _run_forever_cleanup(self):
        super()._run_forever_cleanup()
        if self._self_reading_future is not None:
            ov = self._self_reading_future._ov
            self._self_reading_future.cancel()
            # self_reading_future always uses IOCP, so even though it's
            # been cancelled, we need to make sure that the IOCP message
            # is received so that the kernel is not holding on to the
            # memory, possibly causing memory corruption later. Only
            # unregister it if IO is complete in all respects. Otherwise
            # we need another _poll() later to complete the IO.
            if ov is not None and not ov.pending:
                self._proactor._unregister(ov)
            self._self_reading_future = None

    def _poll_events(self, timeout):
        # Only waits, so it may run on another thread (as in guest mode):
        # processing a completion runs its callback and completes its
        # future, which _process_polled_events() does, on the loop's thread.
        # _run_once() uses the proactor's select(), which does both.
        return self._proactor._wait_for_completion_statuses(timeout)

    def _process_polled_events(self, event_list):
        self._process_events(
            self._proactor._process_completion_statuses(event_list))

    async def create_pipe_connection(self, protocol_factory, address):
        f = self._proactor.connect_pipe(address)
        pipe = await f
        protocol = protocol_factory()
        trans = self._make_duplex_pipe_transport(pipe, protocol,
                                                 extra={'addr': address})
        return trans, protocol

    async def start_serving_pipe(self, protocol_factory, address):
        server = PipeServer(address)

        def loop_accept_pipe(f=None):
            pipe = None
            try:
                if f:
                    pipe = f.result()
                    server._free_instances.discard(pipe)

                    if server.closed():
                        # A client connected before the server was closed:
                        # drop the client (close the pipe) and exit
                        pipe.close()
                        return

                    protocol = protocol_factory()
                    self._make_duplex_pipe_transport(
                        pipe, protocol, extra={'addr': address})

                pipe = server._get_unconnected_pipe()
                if pipe is None:
                    return

                f = self._proactor.accept_pipe(pipe)
            except BrokenPipeError:
                if pipe and pipe.fileno() != -1:
                    pipe.close()
                self.call_soon(loop_accept_pipe)
            except OSError as exc:
                if pipe and pipe.fileno() != -1:
                    self.call_exception_handler({
                        'message': 'Pipe accept failed',
                        'exception': exc,
                        'pipe': pipe,
                    })
                    pipe.close()
                elif self._debug:
                    logger.warning("Accept pipe failed on pipe %r",
                                   pipe, exc_info=True)
                self.call_soon(loop_accept_pipe)
            except exceptions.CancelledError:
                if pipe:
                    pipe.close()
            else:
                server._accept_pipe_future = f
                f.add_done_callback(loop_accept_pipe)

        self.call_soon(loop_accept_pipe)
        return [server]

    async def _make_subprocess_transport(self, protocol, args, shell,
                                         stdin, stdout, stderr, bufsize,
                                         extra=None, **kwargs):
        waiter = self.create_future()
        transp = _WindowsSubprocessTransport(self, protocol, args, shell,
                                             stdin, stdout, stderr, bufsize,
                                             waiter=waiter, extra=extra,
                                             **kwargs)
        try:
            await waiter
        except (SystemExit, KeyboardInterrupt):
            raise
        except BaseException:
            transp.close()
            await tasks.shield(transp._wait())
            raise
        finally:
            # Needed to break cycles when an exception occurs.
            waiter = None

        return transp


def _timeout_to_ms(timeout):
    if timeout is None:
        return INFINITE
    elif timeout < 0:
        raise ValueError("negative timeout")
    # GetQueuedCompletionStatus() has a resolution of 1 millisecond,
    # round away from zero to wait *at least* timeout seconds.
    ms = math.ceil(timeout * 1e3)
    if ms >= INFINITE:
        raise ValueError("timeout too big")
    return ms


def _finish_afd_poll(trans, key, ov):
    return ov.getresult()


class IocpProactor:
    """Proactor implementation using IOCP."""

    def __init__(self, concurrency=INFINITE):
        self._loop = None
        self._results = []
        self._iocp = _overlapped.CreateIoCompletionPort(
            _overlapped.INVALID_HANDLE_VALUE, NULL, 0, concurrency)
        self._cache = {}
        self._registered = weakref.WeakSet()
        self._unregistered = []
        self._stopped_serving = weakref.WeakSet()
        # Pool of AFD handles for _afd_poll(), and those with room left
        self._afd_groups = []
        self._vacant_afd_groups = set()
        self._afd_group_size = _AFD_GROUP_SIZE

    def _check_closed(self):
        if self._iocp is None:
            raise RuntimeError('IocpProactor is closed')

    def __repr__(self):
        info = ['overlapped#=%s' % len(self._cache),
                'result#=%s' % len(self._results)]
        if self._iocp is None:
            info.append('closed')
        return '<%s %s>' % (self.__class__.__name__, " ".join(info))

    def set_loop(self, loop):
        self._loop = loop

    def select(self, timeout=None):
        if not self._results:
            self._poll(timeout)
        return self._take_results()

    def _take_results(self):
        tmp = self._results
        self._results = []
        try:
            return tmp
        finally:
            # Needed to break cycles when an exception occurs.
            tmp = None

    def _result(self, value):
        fut = self._loop.create_future()
        fut.set_result(value)
        return fut

    @staticmethod
    def finish_socket_func(trans, key, ov):
        try:
            return ov.getresult()
        except OSError as exc:
            # ERROR_PORT_UNREACHABLE is reported by WSARecvFrom when the
            # same socket was previously used to send to an address that
            # isn't listening (gh-91227). Surface it as a
            # ConnectionResetError, like the other recoverable codes here,
            # so it propagates to the caller the same way a plain
            # socket.recvfrom() already does on SelectorEventLoop, instead
            # of being silently swallowed.
            if exc.winerror in (_overlapped.ERROR_NETNAME_DELETED,
                                _overlapped.ERROR_OPERATION_ABORTED,
                                _overlapped.ERROR_PORT_UNREACHABLE):
                raise ConnectionResetError(*exc.args)
            else:
                raise

    def recv(self, conn, nbytes, flags=0):
        self._register_with_iocp(conn)
        ov = _overlapped.Overlapped(NULL)
        try:
            if isinstance(conn, socket.socket):
                ov.WSARecv(conn.fileno(), nbytes, flags)
            else:
                ov.ReadFile(conn.fileno(), nbytes)
        except BrokenPipeError:
            return self._result(b'')

        return self._register(ov, conn, self.finish_socket_func)

    def recv_into(self, conn, buf, flags=0):
        self._register_with_iocp(conn)
        ov = _overlapped.Overlapped(NULL)
        try:
            if isinstance(conn, socket.socket):
                ov.WSARecvInto(conn.fileno(), buf, flags)
            else:
                ov.ReadFileInto(conn.fileno(), buf)
        except BrokenPipeError:
            return self._result(0)

        return self._register(ov, conn, self.finish_socket_func)

    def recvfrom(self, conn, nbytes, flags=0):
        self._register_with_iocp(conn)
        ov = _overlapped.Overlapped(NULL)
        try:
            ov.WSARecvFrom(conn.fileno(), nbytes, flags)
        except BrokenPipeError:
            return self._result((b'', None))

        return self._register(ov, conn, self.finish_socket_func)

    def recvfrom_into(self, conn, buf, nbytes=0):
        self._register_with_iocp(conn)
        ov = _overlapped.Overlapped(NULL)
        try:
            ov.WSARecvFromInto(conn.fileno(), buf, nbytes)
        except BrokenPipeError:
            return self._result((0, None))

        return self._register(ov, conn, self.finish_socket_func)

    def sendto(self, conn, buf, flags=0, addr=None):
        self._register_with_iocp(conn)
        ov = _overlapped.Overlapped(NULL)

        ov.WSASendTo(conn.fileno(), buf, flags, addr)

        return self._register(ov, conn, self.finish_socket_func)

    def send(self, conn, buf, flags=0):
        self._register_with_iocp(conn)
        ov = _overlapped.Overlapped(NULL)
        if isinstance(conn, socket.socket):
            ov.WSASend(conn.fileno(), buf, flags)
        else:
            ov.WriteFile(conn.fileno(), buf)

        return self._register(ov, conn, self.finish_socket_func)

    def accept(self, listener):
        self._register_with_iocp(listener)
        conn = self._get_accept_socket(listener.family)
        ov = _overlapped.Overlapped(NULL)
        ov.AcceptEx(listener.fileno(), conn.fileno())

        def finish_accept(trans, key, ov):
            try:
                ov.getresult()
            except OSError as exc:
                conn.close()
                # The peer reset the connection before it was accepted.
                if exc.winerror == _overlapped.ERROR_NETNAME_DELETED:
                    raise ConnectionResetError(*exc.args)
                raise
            # Use SO_UPDATE_ACCEPT_CONTEXT so getsockname() etc work.
            buf = struct.pack('@P', listener.fileno())
            conn.setsockopt(socket.SOL_SOCKET,
                            _overlapped.SO_UPDATE_ACCEPT_CONTEXT, buf)
            conn.settimeout(listener.gettimeout())
            return conn, conn.getpeername()

        async def accept_coro(future, conn):
            # Coroutine closing the accept socket if the future is cancelled
            try:
                await future
            except exceptions.CancelledError:
                conn.close()
                raise
            except ConnectionResetError:
                # Reported to the caller through the future.
                pass

        future = self._register(ov, listener, finish_accept)
        coro = accept_coro(future, conn)
        tasks.ensure_future(coro, loop=self._loop)
        return future

    def connect(self, conn, address):
        if conn.type == socket.SOCK_DGRAM:
            # WSAConnect will complete immediately for UDP sockets so we don't
            # need to register any IOCP operation
            _overlapped.WSAConnect(conn.fileno(), address)
            fut = self._loop.create_future()
            fut.set_result(None)
            return fut

        self._register_with_iocp(conn)
        # The socket needs to be locally bound before we call ConnectEx().
        try:
            _overlapped.BindLocal(conn.fileno(), conn.family)
        except OSError as e:
            if e.winerror != errno.WSAEINVAL:
                raise
            # Probably already locally bound; check using getsockname().
            if conn.getsockname()[1] == 0:
                raise
        ov = _overlapped.Overlapped(NULL)
        ov.ConnectEx(conn.fileno(), address)

        def finish_connect(trans, key, ov):
            ov.getresult()
            # Use SO_UPDATE_CONNECT_CONTEXT so getsockname() etc work.
            conn.setsockopt(socket.SOL_SOCKET,
                            _overlapped.SO_UPDATE_CONNECT_CONTEXT, 0)
            return conn

        return self._register(ov, conn, finish_connect)

    def sendfile(self, sock, file, offset, count):
        self._register_with_iocp(sock)
        ov = _overlapped.Overlapped(NULL)
        offset_low = offset & 0xffff_ffff
        offset_high = (offset >> 32) & 0xffff_ffff
        # TransmitFile ignores OVERLAPPED.Offset for handles not opened with
        # FILE_FLAG_OVERLAPPED, so seek the CRT file pointer to match.
        file.seek(offset)
        ov.TransmitFile(sock.fileno(),
                        msvcrt.get_osfhandle(file.fileno()),
                        offset_low, offset_high,
                        count, 0, 0)

        return self._register(ov, sock, self.finish_socket_func)

    def accept_pipe(self, pipe):
        self._register_with_iocp(pipe)
        ov = _overlapped.Overlapped(NULL)
        connected = ov.ConnectNamedPipe(pipe.fileno())

        if connected:
            # ConnectNamePipe() failed with ERROR_PIPE_CONNECTED which means
            # that the pipe is connected. There is no need to wait for the
            # completion of the connection.
            return self._result(pipe)

        def finish_accept_pipe(trans, key, ov):
            ov.getresult()
            return pipe

        return self._register(ov, pipe, finish_accept_pipe)

    async def connect_pipe(self, address):
        delay = CONNECT_PIPE_INIT_DELAY
        while True:
            # Unfortunately there is no way to do an overlapped connect to
            # a pipe.  Call CreateFile() in a loop until it doesn't fail with
            # ERROR_PIPE_BUSY.
            try:
                handle = _overlapped.ConnectPipe(address)
                break
            except OSError as exc:
                if exc.winerror != _overlapped.ERROR_PIPE_BUSY:
                    raise

            # ConnectPipe() failed with ERROR_PIPE_BUSY: retry later
            delay = min(delay * 2, CONNECT_PIPE_MAX_DELAY)
            await tasks.sleep(delay)

        return windows_utils.PipeHandle(handle)

    def _afd_poll(self, obj, base_socket, mask, on_done):
        """Wait until any of the AFD_POLL_* events in mask is pending.

        base_socket is the handle returned by _overlapped.GetBaseSocket().
        on_done(fut) is called, after the group's poll count is updated,
        once the returned future is done (completed, failed or cancelled).
        The result of the future is the set of pending events.
        """
        self._check_closed()
        group = self._get_afd_group()
        ov = _overlapped.Overlapped(NULL)
        ov.AFDPoll(group.handle, base_socket, mask)

        # Count a poll until it finishes in any way: completed, failed or
        # cancelled.  (A cancelled poll stops being counted when its future
        # is cancelled, slightly before the kernel completes it.)
        group.size += 1
        if group.size >= self._afd_group_size:
            self._vacant_afd_groups.discard(group)

        def afd_poll_done(fut):
            self._afd_poll_done(group, fut)
            on_done(fut)

        fut = self._register(ov, obj, _finish_afd_poll)
        fut.add_done_callback(afd_poll_done)
        return fut

    def _afd_poll_done(self, group, fut):
        # AFD handles are only closed with the proactor, even if a group
        # becomes empty, like Trio and wepoll do.
        group.size -= 1
        if group.handle is not None:
            self._vacant_afd_groups.add(group)

    def _get_afd_group(self):
        for group in self._vacant_afd_groups:
            return group

        # Trio also sets FILE_SKIP_SET_EVENT_ON_HANDLE on its AFD handles.
        # That is not done here: GetOverlappedResult() waits on the file
        # handle for an Overlapped without an event, and would then hang.
        handle = _overlapped.CreateAFDHandle()
        try:
            _overlapped.CreateIoCompletionPort(handle, self._iocp, 0, 0)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise
        group = _AFDGroup(handle)
        self._afd_groups.append(group)
        self._vacant_afd_groups.add(group)
        return group

    def wait_for_handle(self, handle, timeout=None):
        """Wait for a handle.

        Return a Future object. The result of the future is True if the wait
        completed, or False if the wait did not complete (on timeout).
        """
        return self._wait_for_handle(handle, timeout, False)

    def _wait_cancel(self, event, done_callback):
        fut = self._wait_for_handle(event, None, True)
        # add_done_callback() cannot be used because the wait may only complete
        # in IocpProactor.close(), while the event loop is not running.
        fut._done_callback = done_callback
        return fut

    def _wait_for_handle(self, handle, timeout, _is_cancel):
        self._check_closed()

        if timeout is None:
            ms = _winapi.INFINITE
        else:
            # RegisterWaitForSingleObject() has a resolution of 1 millisecond,
            # round away from zero to wait *at least* timeout seconds.
            ms = math.ceil(timeout * 1e3)

        # We only create ov so we can use ov.address as a key for the cache.
        ov = _overlapped.Overlapped(NULL)
        wait_handle = _overlapped.RegisterWaitWithQueue(
            handle, self._iocp, ov.address, ms)
        if _is_cancel:
            f = _WaitCancelFuture(ov, handle, wait_handle, loop=self._loop)
        else:
            f = _WaitHandleFuture(ov, handle, wait_handle, self,
                                  loop=self._loop)
        if f._source_traceback:
            del f._source_traceback[-1]

        def finish_wait_for_handle(trans, key, ov):
            # Note that this second wait means that we should only use
            # this with handles types where a successful wait has no
            # effect.  So events or processes are all right, but locks
            # or semaphores are not.  Also note if the handle is
            # signalled and then quickly reset, then we may return
            # False even though we have not timed out.
            return f._poll()

        self._cache[ov.address] = (f, ov, 0, finish_wait_for_handle)
        return f

    def _register_with_iocp(self, obj):
        # To get notifications of finished ops on this objects sent to the
        # completion port, were must register the handle.
        if obj not in self._registered:
            self._registered.add(obj)
            _overlapped.CreateIoCompletionPort(obj.fileno(), self._iocp, 0, 0)
            # XXX We could also use SetFileCompletionNotificationModes()
            # to avoid sending notifications to completion port of ops
            # that succeed immediately.

    def _register(self, ov, obj, callback):
        self._check_closed()

        # Return a future which will be set with the result of the
        # operation when it completes.  The future's value is actually
        # the value returned by callback().
        f = _OverlappedFuture(ov, loop=self._loop)
        if f._source_traceback:
            del f._source_traceback[-1]
        if not ov.pending:
            # The operation has completed, so no need to postpone the
            # work.  We cannot take this short cut if we need the
            # NumberOfBytes, CompletionKey values returned by
            # PostQueuedCompletionStatus().
            try:
                value = callback(None, None, ov)
            except OSError as e:
                f.set_exception(e)
            else:
                f.set_result(value)
            # Even if GetOverlappedResult() was called, we have to wait for the
            # notification of the completion in GetQueuedCompletionStatus().
            # Register the overlapped operation to keep a reference to the
            # OVERLAPPED object, otherwise the memory is freed and Windows may
            # read uninitialized memory.

        # Register the overlapped operation for later.  Note that
        # we only store obj to prevent it from being garbage
        # collected too early.
        self._cache[ov.address] = (f, ov, obj, callback)
        return f

    def _unregister(self, ov):
        """Unregister an overlapped object.

        Call this method when its future has been cancelled. The event can
        already be signalled (pending in the proactor event queue). It is also
        safe if the event is never signalled (because it was cancelled).
        """
        self._check_closed()
        self._unregistered.append(ov)

    def _get_accept_socket(self, family):
        s = socket.socket(family)
        s.settimeout(0)
        return s

    def _process_completion_status(self, status):
        """Process a single status from the completion port.

        A caller that waits on the completion port itself can pass each
        status it receives here.
        """
        err, transferred, key, address = status
        try:
            f, ov, obj, callback = self._cache.pop(address)
        except KeyError:
            if self._loop.get_debug():
                self._loop.call_exception_handler({
                    'message': ('GetQueuedCompletionStatus() returned an '
                                'unexpected event'),
                    'status': ('err=%s transferred=%s key=%#x address=%#x'
                               % (err, transferred, key, address)),
                })

            # key is either zero, or it is used to return a pipe
            # handle which should be closed to avoid a leak.
            if key not in (0, _overlapped.INVALID_HANDLE_VALUE):
                _winapi.CloseHandle(key)
            return

        if obj in self._stopped_serving:
            f.cancel()
        # Don't call the callback if _register() already read the result or
        # if the overlapped has been cancelled
        elif not f.done():
            try:
                value = callback(transferred, key, ov)
            except OSError as e:
                f.set_exception(e)
                self._results.append(f)
            else:
                f.set_result(value)
                self._results.append(f)
            finally:
                f = None

    def _remove_unregistered(self):
        for ov in self._unregistered:
            self._cache.pop(ov.address, None)
        self._unregistered.clear()

    def _poll(self, timeout=None):
        try:
            statuses = self._wait_for_completion_statuses(timeout)
        except OSError as e:
            # Process what was taken off the port before the error.
            self._process_statuses(base_events._events_from(e))
            raise
        self._process_statuses(statuses)

    def _process_statuses(self, statuses):
        for status in statuses:
            # gh-154971: split out so custom event loops can call it directly
            self._process_completion_status(status)
        self._remove_unregistered()

    def _wait_for_completion_statuses(self, timeout=None):
        """Wait for statuses from the completion port, and return them.

        Unlike _poll(), this doesn't process them, so it may run on a
        thread other than the event loop's, as in asyncio guest mode.
        Pass what it returns to _process_completion_statuses(), on the
        event loop's thread.
        """
        ms = _timeout_to_ms(timeout)
        statuses = []
        while True:
            try:
                status = _overlapped.GetQueuedCompletionStatus(self._iocp, ms)
            except OSError as e:
                if statuses:
                    # The statuses already taken off the port go with the
                    # error, for the caller to process: else they're lost.
                    base_events._attach_events(e, statuses)
                raise
            if status is None:
                return statuses
            ms = 0
            statuses.append(status)

    def _process_completion_statuses(self, statuses):
        """Process statuses from _wait_for_completion_statuses().

        Return the futures they completed, as select() does.
        """
        self._process_statuses(statuses)
        return self._take_results()

    def _stop_serving(self, obj):
        # obj is a socket or pipe handle.  It will be closed in
        # BaseProactorEventLoop._stop_serving() which will make any
        # pending operations fail quickly.
        self._stopped_serving.add(obj)

    def close(self):
        if self._iocp is None:
            # already closed
            return

        # Cancel remaining registered operations.
        for fut, ov, obj, callback in list(self._cache.values()):
            if fut.cancelled():
                # Nothing to do with cancelled futures
                pass
            elif isinstance(fut, _WaitCancelFuture):
                # _WaitCancelFuture must not be cancelled
                pass
            else:
                try:
                    fut.cancel()
                except OSError as exc:
                    if self._loop is not None:
                        context = {
                            'message': 'Cancelling a future failed',
                            'exception': exc,
                            'future': fut,
                        }
                        if fut._source_traceback:
                            context['source_traceback'] = fut._source_traceback
                        self._loop.call_exception_handler(context)

        # Wait until all cancelled overlapped complete: don't exit with running
        # overlapped to prevent a crash. Display progress every second if the
        # loop is still running.
        msg_update = 1.0
        start_time = time.monotonic()
        next_msg = start_time + msg_update
        while self._cache:
            if next_msg <= time.monotonic():
                logger.debug('%r is running after closing for %.1f seconds',
                             self, time.monotonic() - start_time)
                next_msg = time.monotonic() + msg_update

            # handle a few events, or timeout
            self._poll(msg_update)

        self._results = []

        for group in self._afd_groups:
            # Forget the handle before closing it, so that it is never
            # closed twice, even if CloseHandle() fails.
            handle, group.handle = group.handle, None
            _winapi.CloseHandle(handle)
        self._afd_groups.clear()
        self._vacant_afd_groups.clear()

        _winapi.CloseHandle(self._iocp)
        self._iocp = None

    def __del__(self):
        self.close()


class _WindowsSubprocessTransport(base_subprocess.BaseSubprocessTransport):

    def _start(self, args, shell, stdin, stdout, stderr, bufsize, **kwargs):
        self._proc = windows_utils.Popen(
            args, shell=shell, stdin=stdin, stdout=stdout, stderr=stderr,
            bufsize=bufsize, **kwargs)

        def callback(f):
            returncode = self._proc.poll()
            self._process_exited(returncode)

        f = self._loop._proactor.wait_for_handle(int(self._proc._handle))
        f.add_done_callback(callback)


SelectorEventLoop = _WindowsSelectorEventLoop

EventLoop = ProactorEventLoop
