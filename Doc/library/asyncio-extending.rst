.. currentmodule:: asyncio


=========
Extending
=========

asyncio can be extended by writing custom event loops, and by writing
custom future and task implementations which work with the event loops
of asyncio. This page describes the helpers which asyncio provides for
these purposes.

.. important::

   It is important to understand that the APIs described on this page
   are *internal* APIs of asyncio. They are documented only for the
   authors of third-party event loops and task implementations, and they
   should not be used by application code.

   Since these APIs are internal, they are not covered by the backwards
   compatibility policy (:pep:`387`) and can change or be removed in a
   new Python version without a deprecation period. Third-party code
   which relies on them should be tested against every new Python
   version.


.. _writing_custom_event_loop:

Writing a custom event loop
===========================

:class:`asyncio.AbstractEventLoop` declares a large number of methods,
see :ref:`asyncio-event-loop-methods` for the full list, and
implementing all of them from scratch is a lot of work. An event loop
can get the implementation of many of them by inheriting from
:class:`asyncio.BaseEventLoop`. In turn, the subclass has to implement a
number of *private* methods which are declared but not implemented in
:class:`asyncio.BaseEventLoop`.

For example, :meth:`loop.create_connection` checks its arguments,
resolves the address and then calls ``_make_socket_transport()``, which
the subclass has to implement.

Since these methods are private, their names, signatures and the way
they are called by :class:`asyncio.BaseEventLoop` are implementation
details of asyncio, which can change in a new Python version.

A subclass of :class:`asyncio.BaseEventLoop` should implement the
following private methods:

.. method:: BaseEventLoop._make_socket_transport(sock, protocol, waiter=None, *, \
                                                 extra=None, server=None, context=None)

   Create and return a transport for the connected socket *sock* which
   uses *protocol*. It is called by methods such as
   :meth:`loop.create_connection`.

   If *waiter* is not ``None``, it is a future whose result should be set
   to ``None`` once the transport is ready, that is after
   :meth:`protocol.connection_made() <BaseProtocol.connection_made>` has
   been called. *extra* is a dictionary of the information returned by
   :meth:`BaseTransport.get_extra_info`, *server* is the
   :class:`Server` the connection belongs to, and *context* is the
   :class:`contextvars.Context` in which the protocol callbacks should
   be called.

.. method:: BaseEventLoop._make_ssl_transport(rawsock, protocol, sslcontext, waiter=None, \
                *, server_side=False, server_hostname=None, \
                extra=None, server=None, \
                ssl_handshake_timeout=None, ssl_shutdown_timeout=None, \
                call_connection_made=True, context=None)

   Create and return a TLS transport on top of the connected socket
   *rawsock*. It is called instead of :meth:`_make_socket_transport` when
   the connection uses TLS. The other arguments have the same meaning as
   in :meth:`_make_socket_transport` and :meth:`loop.create_connection`.

.. method:: BaseEventLoop._make_datagram_transport(sock, protocol, address=None, \
                                                   waiter=None, extra=None)

   Create and return a datagram transport for the socket *sock*, where
   *address* is the remote address if there is one. It is called by
   :meth:`loop.create_datagram_endpoint`.

.. method:: BaseEventLoop._make_read_pipe_transport(pipe, protocol, waiter=None, extra=None)
            BaseEventLoop._make_write_pipe_transport(pipe, protocol, waiter=None, extra=None)

   Create and return a transport for the read or write end of a pipe.
   They are called by :meth:`loop.connect_read_pipe` and
   :meth:`loop.connect_write_pipe`.

.. method:: BaseEventLoop._make_subprocess_transport(protocol, args, shell, \
                stdin, stdout, stderr, bufsize, extra=None, **kwargs)
   :async:

   Start a subprocess and return a transport for it. It is called by
   :meth:`loop.subprocess_exec` and :meth:`loop.subprocess_shell`.

.. method:: BaseEventLoop._write_to_self()

   Wake up the event loop if it is blocked waiting for events. It is
   called by :meth:`loop.call_soon_threadsafe`, so it can be called from
   another thread or from a signal handler.

.. method:: BaseEventLoop._process_events(event_list)

   Process the events which are ready. In each iteration,
   :class:`asyncio.BaseEventLoop` calls ``self._selector.select(timeout)``
   and passes the returned value to this method. Hence a subclass should
   also set the ``_selector`` attribute to an object with a
   ``select(timeout)`` method, which waits for events for at most
   *timeout* seconds, or without a time limit if *timeout* is ``None``.

The following private methods are optional. By default they raise
:exc:`SendfileNotAvailableError`, in which case
:meth:`loop.sock_sendfile` and :meth:`loop.sendfile` fall back to reading
and sending the file in chunks, unless their *fallback* argument is false:

.. method:: BaseEventLoop._sock_sendfile_native(sock, file, offset, count)
            BaseEventLoop._sendfile_native(transp, file, offset, count)
   :async:

   Send *file* over the socket *sock* or the transport *transp* using a
   platform-specific system call, and return the number of bytes sent.

Since :func:`asyncio.get_running_loop` relies on the running event loop
being set for the current thread, an event loop which does not inherit
from :class:`asyncio.BaseEventLoop` should call the following function
when it starts and stops running. :class:`asyncio.BaseEventLoop` does
this in :meth:`loop.run_forever`.

.. function:: _set_running_loop(loop)

   Set *loop* as the running event loop of the current thread, or reset
   it if *loop* is ``None``. This is what makes
   :func:`asyncio.get_running_loop` return the event loop.

.. function:: _get_running_loop()

   Return the running event loop of the current thread, or ``None`` if
   there is none. Unlike :func:`asyncio.get_running_loop`, it does not
   raise an exception.



Future-compatible objects
=========================

A third-party future implementation which does not inherit from
:class:`asyncio.Future` should define the following private attribute, so
that it is accepted by :func:`asyncio.isfuture` and can be awaited on by tasks:

.. attribute:: Future._asyncio_future_blocking

   The presence of this attribute, with a value other than ``None``, marks
   a class as compatible with :class:`asyncio.Future`.

   The ``__await__()`` method of the future should set it to ``True`` before
   yielding the future, and the task which receives the future resets it to
   ``False``. This allows the task to tell a correct ``await future`` apart
   from an incorrect ``yield future``.


Future and Task private constructors
====================================

A :class:`asyncio.Future` or :class:`asyncio.Task` should never be
created directly, and :meth:`loop.create_future`,
:meth:`loop.create_task` or :func:`asyncio.create_task` should be used
instead.

However, a third-party event loop can reuse the built-in future and task
implementations, which are complex and highly optimized. For this
purpose the following *private* constructors are documented. They are
internal APIs and their signatures can change in a new Python version:

.. method:: Future.__init__(*, loop=None)

   Create a built-in future instance.

   *loop* is an optional event loop instance.

.. method:: Task.__init__(coro, *, loop=None, name=None, context=None, eager_start=False)

   Create a built-in task instance.

   *loop* is an optional event loop instance. The rest of arguments are described in
   :meth:`loop.create_task` description.

   .. versionchanged:: 3.11

      *context* argument is added.

   .. versionchanged:: 3.12

      *eager_start* argument is added.



Task lifetime support
=====================

A third-party task implementation should call the following functions
to keep its tasks visible to :func:`asyncio.all_tasks` and
:func:`asyncio.current_task`. These functions are internal APIs, as
indicated by the leading underscore in their names, and they are only
meant to be called by task implementations:

.. note::

   These functions are not thread-safe. They should only be called from
   the thread which runs the event loop of the task, and they should not
   be called for the same task from multiple threads.

.. function:: _register_task(task)

   Register *task* as a task managed by asyncio.

   It should be called from the constructor of the task.

.. function:: _unregister_task(task)

   Unregister *task* from the internal structures of asyncio.

   It should be called when the task is about to finish.

.. function:: _enter_task(loop, task)

   Set *task* as the current task of *loop*.

   It should be called just before running a step of the coroutine using
   :meth:`coroutine.send` or :meth:`coroutine.throw`.

.. function:: _leave_task(loop, task)

   Reset the current task of *loop* from *task* back to ``None``.

   Call the function just after :meth:`coroutine.send` or :meth:`coroutine.throw`
   execution.

To be visible in the :ref:`async call graph <asyncio-graph>`, a third party
task implementation should also call :func:`future_add_to_awaited_by` and
:func:`future_discard_from_awaited_by` when it starts and stops waiting on
a future.
