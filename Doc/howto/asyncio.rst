.. currentmodule:: asyncio

.. _asyncio-howto:

*************************
How :mod:`!asyncio` works
*************************

The :mod:`asyncio` module facilitates writing high-performance concurrent
code. By leveraging the :keyword:`async`/:keyword:`await` syntax, it
provides a high-level API for creating and managing event loops,
coroutines and tasks, and for performing asynchronous I/O operations. It
is used as a foundation for Python asynchronous frameworks that provide
high-performance network and web servers, database connection libraries,
distributed task queues, etc.

In this guide, we will explore how asyncio works internally: how the
event loop schedules tasks, how coroutines, futures and tasks relate to
each other, and what happens when a coroutine awaits on something. It is
not an introduction to writing asyncio programs, for that see
:ref:`coroutine` and the rest of the :mod:`asyncio` documentation.

.. seealso::

   `Scaling asyncio on Free-Threaded Python
   <https://labs.quansight.org/blog/scaling-asyncio-on-free-threaded-python>`__,
   a blog post by Kumar Aditya which explains the state asyncio keeps
   for each thread running an event loop and the changes that allow
   asyncio to scale across multiple threads.

   `500 Lines or Less: A Web Crawler With asyncio Coroutines
   <https://aosabook.org/en/500L/a-web-crawler-with-asyncio-coroutines.html>`__
   by A. Jesse Jiryu Davis and Guido van Rossum, which builds an event
   loop and coroutines from scratch.


The event loop
==============

asyncio uses an event loop as a scheduler to enable highly efficient
I/O-bound concurrency by switching between tasks during non-blocking I/O
operations. All the tasks of an event loop run in a single thread. When
the running task has to wait for something, such as a response from the
network, the event loop switches to another task which is ready to run.

The following program simulates downloading three pages. Each download
spends most of its time waiting, which is simulated here using
:func:`asyncio.sleep`::

   import asyncio
   import time

   async def fetch(name, delay):
       """Simulate downloading a page which takes *delay* seconds."""
       print(f"{name}: request sent")
       await asyncio.sleep(delay)  # Stand-in for waiting on the network.
       print(f"{name}: response received")
       return f"<page {name}>"

   async def main():
       start = time.perf_counter()
       pages = await asyncio.gather(
           fetch("a", 2),
           fetch("b", 1),
           fetch("c", 3),
       )
       print(pages)
       print(f"took {time.perf_counter() - start:.1f} seconds")

   asyncio.run(main())

.. code-block:: none

   a: request sent
   b: request sent
   c: request sent
   b: response received
   a: response received
   c: response received
   ['<page a>', '<page b>', '<page c>']
   took 3.0 seconds

The three downloads took 3 seconds in total, which is the time taken by
the slowest one, instead of the 6 seconds it would take to run them one
after another. When ``fetch("a", 2)`` reached its ``await``, the event
loop switched to ``fetch("b", 1)``, and when that reached its ``await``,
to ``fetch("c", 3)``. At this point all three requests were sent and all
three downloads were waiting at the same time. ``fetch("b", 1)`` has the
shortest delay so it received its response first, after 1 second,
followed by ``fetch("a", 2)`` after 2 seconds and ``fetch("c", 3)``
after 3 seconds. Once all three were done, :func:`asyncio.gather`
returned their results as a list, in the order in which they were passed
and not the order in which they finished.

It is important to understand that the event loop is a *cooperative*
scheduler. The operating system can interrupt a thread at any point to
run another one, however the event loop never interrupts a running task.
A task runs until it suspends by awaiting on something, and only then
the event loop gets to run the next task.

For scheduling, the event loop primarily stores three pieces of state:

1. **Ready queue**: The callbacks which are ready to be executed.

2. **Timers**: The callbacks which are scheduled to be executed at a
   later time, ordered by the time at which they are due.

3. **I/O**: The file descriptors, mostly sockets, which the event loop
   is monitoring, along with the callbacks to be executed when they
   become readable or writable.

When the event loop is running, it repeats the following steps:

1. Compute the timeout for waiting on I/O. If there are callbacks in the
   ready queue then the timeout is zero. Otherwise, the timeout is the
   time remaining until the earliest timer is due.

2. Wait for the monitored sockets to become ready, for at most the
   computed timeout. The event loop leverages platform-specific support
   for asynchronous I/O, such as ``epoll`` on Linux, ``kqueue`` on macOS,
   and ``IOCP`` on Windows, to perform this efficiently. This is the only
   place where the event loop blocks, so when there is nothing to do the
   thread sleeps here without using any CPU time.

3. Add the callbacks of the sockets which are ready and of the timers
   which are due to the ready queue.

4. Execute the callbacks in the ready queue one by one. Callbacks which
   get scheduled while this step is running are executed in the next
   iteration.

Callbacks can be scheduled directly using :meth:`loop.call_soon` and
:meth:`loop.call_later`::

   import asyncio

   loop = asyncio.new_event_loop()
   loop.call_later(0.2, print, "third (timer)")
   loop.call_soon(print, "first")
   loop.call_soon(print, "second")
   loop.call_later(0.3, loop.stop)
   loop.run_forever()
   loop.close()

.. code-block:: none

   first
   second
   third (timer)

Note that the event loop only executes callbacks, which are regular
functions, and it has no knowledge of coroutines.

In practice, the event loop is rarely created manually as in the
example above. Usually :func:`asyncio.run` is used, which creates a new
event loop, runs the given coroutine until it completes and then closes
the event loop.


Coroutines
==========

Calling a function defined using :keyword:`async def` does not execute
its body. It returns a :term:`coroutine` object which holds the state of
the function, and the body is not executed until the coroutine is
started.

Coroutines are usually run by asyncio, but they can also be run manually
without an event loop. The :meth:`~coroutine.send` method of a coroutine
runs it until it suspends::

   class Suspend:
       def __await__(self):
           reply = yield "paused"
           return reply

   async def inner():
       print("inner: suspending")
       reply = await Suspend()
       print(f"inner: resumed with {reply}")
       return reply * 2

   async def outer():
       value = await inner()
       return value + 1

.. code-block:: pycon

   >>> coro = outer()
   >>> coro
   <coroutine object outer at 0x1032e1310>
   >>> coro.send(None)
   inner: suspending
   'paused'
   >>> coro.send(20)
   inner: resumed with 20
   Traceback (most recent call last):
     ...
   StopIteration: 41

``await`` can be used with any object which has an
:meth:`~object.__await__` method returning an iterator. In this example,
``Suspend.__await__`` is a generator and its ``yield`` is what suspends
the coroutine. A coroutine cannot use ``yield`` directly to suspend
itself as that would make it an :term:`asynchronous generator`, hence
awaiting on such an object is the only way for a coroutine to suspend.

When the ``yield`` in ``Suspend.__await__`` is executed, both ``inner()``
and ``outer()`` are suspended and the yielded value ``"paused"`` is
returned by ``coro.send(None)``. When the coroutine is resumed by calling
``coro.send(20)``, the value is passed back to the ``yield`` and both
coroutines continue from where they were suspended. Once the coroutine
completes, :exc:`StopIteration` is raised with the return value of the
coroutine.

Note that ``await inner()`` did not suspend ``outer()`` by itself.
Awaiting on a coroutine runs it immediately as part of the caller,
similar to a regular function call. The coroutines are suspended only
when the innermost awaited object yields.

In asyncio, coroutines are run by *tasks* and the values they yield are
*futures*.


Futures
=======

A :class:`Future` represents a result which will be available later. A
future starts in the *pending* state and maintains a list of callbacks.
When :meth:`~Future.set_result` or :meth:`~Future.set_exception` is
called, the future becomes *done* and its callbacks are scheduled on the
event loop.

::

   import asyncio

   async def main():
       loop = asyncio.get_running_loop()
       future = loop.create_future()
       future.add_done_callback(lambda f: print(f"callback: {f.result()}"))
       loop.call_later(1, future.set_result, "done!")

       print("waiting for the future")
       result = await future
       print(f"main: {result}")

   asyncio.run(main())

.. code-block:: none

   waiting for the future
   callback: done!
   main: done!

A future does not perform any work itself, it only stores the result of
work which is done somewhere else. In this example the result is set by
a timer. A callback can set the result of a future and a coroutine can
await on the future to get that result.

When a pending future is awaited, its ``__await__`` method yields the
future itself, in the same way as ``Suspend`` yielded ``"paused"`` in the
previous section. When the coroutine is resumed, it returns the result of
the future or raises its exception. Whatever is running the coroutine
gets the future and knows that the coroutine cannot continue until that
future is done.


Tasks
=====

A :class:`Task` wraps a coroutine and runs it on the event loop. The
coroutine is run one step at a time, where a step runs the coroutine
until it suspends.

The following class is a minimal implementation of a task. It is only
meant to explain how tasks work and it does not support exceptions,
cancellation, context variables and many other things which
:class:`asyncio.Task` does.

::

   import asyncio

   class MiniTask:
       def __init__(self, coro, loop):
           self.coro = coro
           self.loop = loop
           self.finished = loop.create_future()
           loop.call_soon(self.step)

       def step(self, _=None):
           try:
               # Run the coroutine until it suspends.
               blocker = self.coro.send(None)
           except StopIteration as exc:
               # The coroutine has completed.
               self.finished.set_result(exc.value)
           else:
               if blocker is None:
                   # A bare yield, run the next step in the next iteration.
                   self.loop.call_soon(self.step)
               else:
                   # Waiting on a future, run the next step when it is done.
                   blocker.add_done_callback(self.step)

   async def countdown(name, n):
       for i in range(n, 0, -1):
           print(f"{name}: {i}")
           await asyncio.sleep(0.5)
       return f"{name} finished"

   loop = asyncio.new_event_loop()
   x = MiniTask(countdown("x", 2), loop)
   y = MiniTask(countdown("y", 3), loop)
   print(loop.run_until_complete(y.finished))
   print(x.finished.result())
   loop.close()

.. code-block:: none

   x: 2
   y: 3
   x: 1
   y: 2
   y: 1
   y finished
   x finished

Here is how ``countdown("x", 2)`` gets executed:

1. When the ``MiniTask`` is created, it schedules its ``step`` method on
   the event loop using :meth:`loop.call_soon`.

2. The event loop calls ``step``, which calls ``send(None)`` on the
   coroutine. The coroutine prints ``x: 2`` and reaches
   ``await asyncio.sleep(0.5)``. Internally, :func:`asyncio.sleep`
   creates a future, schedules a timer to set its result and awaits on
   it. The future is yielded and is returned by ``send``.

3. ``step`` adds itself as a callback to the future and returns to the
   event loop. The coroutine is now suspended. The task is not in the
   ready queue, so it is not executed again until the future is done.

4. The event loop executes the other callbacks, which in this case is a
   step of ``y``, and then waits for the timer. When the timer is due it
   sets the result of the future, which schedules ``step`` again.

5. The event loop calls ``step`` and the coroutine continues after the
   ``await``.

Switching between tasks is therefore just the ``step`` of one task
returning to the event loop and the event loop calling the next callback
in the ready queue. A task which is waiting does not use any CPU time, as
it is only a suspended coroutine and a callback registered on a future.

:class:`asyncio.Task` works the same way. It is also a subclass of
:class:`Future` which becomes done when its coroutine completes. This
allows a task to await on another task, and it is how
:func:`asyncio.gather` and :class:`asyncio.TaskGroup` wait for their
tasks. Tasks are created using :func:`asyncio.create_task` or
:meth:`TaskGroup.create_task`.

.. note::

   The event loop only keeps weak references to tasks, so a reference
   must be kept to every created task, or :class:`asyncio.TaskGroup`
   should be used which does that automatically. See
   :func:`asyncio.create_task` for details.


Awaiting on coroutines and tasks
================================

Awaiting on a coroutine and awaiting on a task behave differently, as the
following example shows::

   import asyncio

   async def child(name):
       print(f"{name}: running")

   async def main():
       task = asyncio.create_task(child("task"))
       print("main: created the task")
       await child("coroutine")
       print("main: awaited the coroutine")
       await task
       print("main: awaited the task")

   asyncio.run(main())

.. code-block:: none

   main: created the task
   coroutine: running
   main: awaited the coroutine
   task: running
   main: awaited the task

The task is created first but it runs after the coroutine.
:func:`asyncio.create_task` only schedules the task, and it cannot start
executing until ``main()`` suspends. ``await child("coroutine")`` runs
the coroutine immediately as part of the current task. Since nothing in
it suspends, the event loop does not get to run and the scheduled task
keeps waiting. ``await task`` awaits on a future which is not done yet,
so ``main()`` is suspended and the event loop executes the task. When
the task completes, ``main()`` is scheduled to be resumed.

This means that a task is not necessarily suspended at every ``await``.
Awaiting on a coroutine which does not suspend, or on a future which is
already done, continues without returning to the event loop, and the
other tasks do not get to run in the meantime. If a long-running loop
needs to let other tasks run, it can use ``await asyncio.sleep(0)``,
which suspends the current task and resumes it in the next iteration of
the event loop.


Cancellation
============

A suspended task is not running, so it cannot be interrupted directly.
When :meth:`Task.cancel` is called, the task is scheduled to run one
more step, and in that step :exc:`asyncio.CancelledError` is raised
inside the coroutine at the ``await`` where it was suspended. This is
done using :meth:`~coroutine.throw` instead of :meth:`~coroutine.send`.

::

   import asyncio

   async def worker():
       try:
           print("worker: waiting")
           await asyncio.sleep(3600)
       except asyncio.CancelledError:
           print("worker: cancelled, cleaning up")
           raise

   async def main():
       task = asyncio.create_task(worker())
       await asyncio.sleep(1)
       task.cancel()
       try:
           await task
       except asyncio.CancelledError:
           print("main: worker was cancelled")

   asyncio.run(main())

.. code-block:: none

   worker: waiting
   worker: cancelled, cleaning up
   main: worker was cancelled

The exception propagates through the awaiting coroutines like any other
exception, so :keyword:`try` ... :keyword:`finally` blocks and context
managers are able to clean up.

Since the exception is raised at an ``await``, a task can only be
cancelled where it is suspended, and the code between two suspensions is
never interrupted by cancellation. After cleaning up, a coroutine should
re-raise :exc:`asyncio.CancelledError` instead of suppressing it.
High-level APIs such as :func:`asyncio.timeout` and
:class:`asyncio.TaskGroup` rely on it for proper cancellation of tasks.
See :ref:`asyncio-cancellation` for how to handle cancellation in
applications.


Implementing ``asyncio.sleep``
==============================

All the operations which wait in asyncio work in the same way: create a
future, arrange for its result to be set later and await on it. For
sleeping, the result is set by a timer::

   import asyncio
   import time

   async def sleep(delay):
       loop = asyncio.get_running_loop()
       future = loop.create_future()
       handle = loop.call_later(delay, future.set_result, None)
       try:
           await future
       finally:
           handle.cancel()

   async def ticker():
       while True:
           print("tick")
           await sleep(1)

   async def main():
       task = asyncio.create_task(ticker())
       start = time.perf_counter()
       await sleep(3.5)
       print(f"slept for {time.perf_counter() - start:.1f} seconds")
       task.cancel()

   asyncio.run(main())

.. code-block:: none

   tick
   tick
   tick
   tick
   slept for 3.5 seconds

The ticker task keeps running while ``main()`` is sleeping, as ``sleep``
only suspends the task which awaits on it. Between the ticks the program
does not use any CPU time, because the event loop itself is blocked
waiting for the next timer. The ``finally`` block cancels the timer if
the sleeping task is cancelled, which is what happens to the ticker task
at the end. :func:`asyncio.sleep` is implemented in the same way.

Sleeping should not be implemented as a loop which checks the current
time and yields to the event loop until the delay has elapsed. Such a
loop is a busy wait. The task is ready to run in every iteration, so the
event loop never blocks and one CPU core is used at 100% for the whole
duration of the sleep.

Note that the timer is not guaranteed to fire exactly after the delay.
The callback is executed in the first iteration of the event loop after
the timer is due, so if another task is blocking the event loop at that
time, the sleep takes longer.


Waiting for I/O
===============

Waiting for I/O works in the same way, except that the result of the
future is set when a socket becomes ready. :meth:`loop.add_reader`
registers a callback which the event loop calls when the socket has data
available for reading::

   import asyncio
   import socket

   async def recv(sock, nbytes):
       loop = asyncio.get_running_loop()
       future = loop.create_future()
       loop.add_reader(sock, future.set_result, None)
       try:
           await future
       finally:
           loop.remove_reader(sock)
       return sock.recv(nbytes)

   async def main():
       loop = asyncio.get_running_loop()
       left, right = socket.socketpair()
       left.setblocking(False)
       right.setblocking(False)
       with left, right:
           loop.call_later(1, left.send, b"ping")
           print("waiting for data...")
           print(await recv(right, 100))

   asyncio.run(main())

.. code-block:: none

   waiting for data...
   b'ping'

The socket is non-blocking and ``sock.recv`` is called only after the
operating system has reported that data is available, so the thread is
never blocked on the socket.

On Windows, :meth:`loop.add_reader` only supports sockets, and the default
event loop has only supported it since Python 3.16. Applications should use
:meth:`loop.sock_recv` or the higher-level :ref:`streams
<asyncio-streams>` instead, which work on all platforms and are
implemented along the same lines.


Blocking the event loop
=======================

Since the event loop is a cooperative scheduler, a task which does not
suspend blocks the event loop. While it is running, no other tasks are
executed, no timers are fired and no I/O is processed.

In the following program a heartbeat should be printed every second, but
it is delayed by a blocking call to :func:`time.sleep`::

   import asyncio
   import time

   async def heartbeat():
       while True:
           print(f"{time.strftime('%X')} heartbeat")
           await asyncio.sleep(1)

   async def main():
       task = asyncio.create_task(heartbeat())
       await asyncio.sleep(2.5)
       print("starting slow work")
       time.sleep(3)  # Blocks the thread and hence the event loop.
       print("finished slow work")
       await asyncio.sleep(2)
       task.cancel()

   asyncio.run(main())

.. code-block:: none

   19:17:47 heartbeat
   19:17:48 heartbeat
   19:17:49 heartbeat
   starting slow work
   finished slow work
   19:17:52 heartbeat
   19:17:53 heartbeat

No heartbeat was printed for three seconds. The same happens with any
call which takes long to return, such as blocking network or file I/O, a
blocking database driver or a CPU-bound computation.

If an asynchronous version of the operation is available, it should be
used instead. Otherwise the blocking call can be offloaded to a separate
thread using :func:`asyncio.to_thread`, which returns an awaitable so
the calling task is suspended while the call is running. Replacing the
``time.sleep(3)`` line with

::

   await asyncio.to_thread(time.sleep, 3)

keeps the heartbeat running:

.. code-block:: none

   19:17:54 heartbeat
   19:17:55 heartbeat
   19:17:56 heartbeat
   starting slow work
   19:17:57 heartbeat
   19:17:58 heartbeat
   19:17:59 heartbeat
   finished slow work
   19:18:00 heartbeat
   19:18:01 heartbeat

The :ref:`debug mode <asyncio-debug-mode>` of asyncio can be used to
find such blocking calls. When it is enabled, for example using
``asyncio.run(main(), debug=True)``, callbacks and task steps which take
longer than 100 milliseconds are logged.


Event loops and threads
=======================

Since each thread can only run one event loop at a time, asyncio
internally does book-keeping for each thread running an event loop and
primarily stores three key pieces of state:

1. **Current loop**: When a thread starts running an event loop, it sets
   its current loop to the instance of the running event loop. Once the
   event loop is stopped, the current loop is reset. The current loop is
   used to associate futures, tasks and callbacks with the running event
   loop. The current loop can be accessed using
   :func:`asyncio.get_running_loop`.

2. **Tasks**: When a task is created, it is added to the set of tasks of
   the current event loop, and once the task is completed, it is removed
   from the set. This allows each loop to manage its own tasks
   independently. The set of tasks can be accessed using
   :func:`asyncio.all_tasks`.

3. **Current task**: When a task starts executing, it is set as the
   current task for the event loop, and once the task completes or
   suspends by awaiting on something, the current task is reset.
   High-level APIs such as :func:`asyncio.timeout` and
   :class:`asyncio.TaskGroup` rely on the current task for proper
   cancellation of tasks. The current task can be accessed using
   :func:`asyncio.current_task`.

Multiple threads can each run their own event loop, and each thread only
sees its own state::

   import asyncio
   import threading

   async def main():
       name = threading.current_thread().name
       tasks = asyncio.all_tasks()
       await asyncio.sleep(1)
       print(f"{name}: {len(tasks)} task in this event loop")

   threads = [
       threading.Thread(target=asyncio.run, args=(main(),))
       for _ in range(3)
   ]
   for thread in threads:
       thread.start()
   for thread in threads:
       thread.join()

.. code-block:: none

   Thread-1 (run): 1 task in this event loop
   Thread-3 (run): 1 task in this event loop
   Thread-2 (run): 1 task in this event loop

An event loop and its futures and tasks are not thread-safe and should
only be used from the thread running the event loop. To schedule
a callback or a coroutine on an event loop running in a different thread,
:meth:`loop.call_soon_threadsafe` and
:func:`asyncio.run_coroutine_threadsafe` should be used, which also wake
up the event loop if it is blocked waiting for I/O.

Since all the tasks of an event loop run in a single thread, CPU-bound
tasks, which would otherwise block the event loop, are typically
offloaded to separate threads. However, the :term:`global interpreter
lock` limits true parallel execution of Python code across threads.
Hence, even when tasks are offloaded, they still compete for the GIL for
execution. The GIL also prevents execution of multiple event loops in
parallel running in different threads.

The :term:`free-threaded build` of CPython removes the GIL, allowing
multiple threads to execute in parallel. This means that the offloaded
tasks run in parallel with the event loop, and multiple event loops can
run in parallel in different threads, which enables asyncio applications
to scale across multiple CPU cores. See :ref:`asyncio-threading` for
more details.


Summary
=======

In this document, we explored how asyncio works internally. The event
loop is a scheduler which executes the callbacks in its ready queue, and
waits for timers and I/O when there is nothing to run. A task runs its
coroutine until the coroutine awaits on a pending future, and the task is
scheduled again once that future is done. Timers, socket I/O,
cancellation and awaiting on other tasks are all implemented using this
mechanism.

Since the scheduling is cooperative, blocking calls and CPU-bound work
should be offloaded to separate threads so that the event loop can keep
running other tasks. Each thread can run its own event loop, and on the
free-threaded build multiple event loops can run in parallel, which
allows asyncio applications to take advantage of multiple CPU cores.
