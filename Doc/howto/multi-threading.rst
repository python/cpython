.. _multi-threading-howto:

**************************
Multi-threaded programming
**************************

A :term:`thread` is an independent flow of execution inside a program. Every
Python program has at least one thread, the *main thread*, and a program
that never starts another is *single-threaded*. A *multi-threaded* program
starts more threads, either directly with the :mod:`threading` module or
indirectly through functionality provided by a library, such as
:class:`concurrent.futures.ThreadPoolExecutor`. Each thread works
:term:`concurrently <concurrency>` with the others.

Using threads allows a program's execution to proceed when it is necessary to
do work that might take a long time to complete or might never complete. For
example, a GUI application must remain responsive to user input and must not
appear to freeze while it does other work. When a function makes its caller
wait for an arbitrarily long time, it is called a *blocking call*. Reading a
file and querying a database are examples of blocking calls. :mod:`asyncio`
does the same job for code written with ``async`` and ``await``; threads do it
for ordinary functions that may block.


Threads and parallelism
=======================

Threads can also divide work between CPU cores. In the default build of
:term:`CPython`, :term:`parallelism` between threads is only possible while an
operation releases the :term:`global interpreter lock` (GIL), as blocking I/O
and many functions implemented in :term:`native code` do. In the
:term:`free-threaded build`, there is no GIL and threads can run
Python code in parallel.


Sharing objects between threads
===============================

All the threads in a program share the same modules and globals. Objects can
also be shared between threads, allowing multiple threads to simultaneously
access the same data directly. Sharing objects can avoid the costs that
:mod:`multiprocessing` pays to start processes and to copy data between
processes.

Sharing objects between threads also introduces the possibility of bugs that
cannot occur in single-threaded programs. Tasks running on one asyncio event
loop only switch at an await, but a thread can be interrupted at any point so
that another can run, and two threads can even be using the same objects at the
same instant. Code that is correct in single-threaded use can therefore give
wrong answers in multi-threaded use, and it may only do so occasionally. Such a
bug is called a :term:`race condition`.


Thread safety
=============

APIs that behave correctly when several threads use functions, objects, and
types provided the API concurrently are called :term:`thread-safe`. The rest of
this guide explains how to recognize code that is not thread-safe and how to
fix it.


What this guide covers
======================

After reading this guide, you should be able to answer these questions:

- Should my program use threads or a different form of concurrency?
- Why does my threaded program give different results from run to run and how
  do I make my program deterministic?
- Which objects can my program safely share between threads?
- What are my options for protecting shared data, and what does each option
  cost?
- How do I coordinate work between the threads in my program?

This guide is for Python programmers who are new to writing multi-threaded
code. It assumes you know Python's built-in types and how to write functions and
classes, and it does not assume any experience with threads.

Below, we describe several strategies for making Python code
thread-safe. Working with threads requires a trade-off between safety,
performance and code simplicity. Each section describes the costs of a strategy
as well as its benefits, and the :ref:`table of trade-offs
<multi-threading-trade-offs>` compares the strategies on safety, performance
and code simplicity. Hopefully you can use the examples below to write and
update real-world Python code to use threads or fix issues seen when executing
in multiple threads.

.. TODO: link glossary entries on first use. Beyond the ones already linked,
   the glossary has: concurrent modification, global state, immutable,
   lock-free, mutable, per-object lock, reentrant, synchronization primitive.

The advice applies both to the default build of CPython and to the
:term:`free-threaded build`. Places where the two builds
behave differently are marked with a box titled "Build differences".

.. seealso::

   :ref:`freethreading-python-howto`
      Describes the free-threaded build itself.

   :ref:`threadsafety`
      The reference for which operations on built-in types are safe to use
      from several threads.

   :mod:`threading`, :mod:`queue` and :mod:`concurrent.futures`
      The reference documentation for the modules used in this guide.

.. TODO: every "Build difference" item in the notes below becomes a titled
   admonition, placed where the difference matters. Use the same title
   every time and name the build that each statement is about inside the
   box:

      .. admonition:: Build differences

         On the free-threaded build, concurrent calls to ``next()`` on one
         iterator can skip or duplicate items.


Running threads
===============

The :term:`standard library` has several interfaces for running a code in
another thread. The table below states, for each of a set of common tasks, the
best tool to use for that task.

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Task you want to perform
     - The best tool for the task
   * - Run a function in another thread and use its return value
     - :meth:`ThreadPoolExecutor.submit() <concurrent.futures.Executor.submit>`,
       which returns a :class:`~concurrent.futures.Future`
   * - Run a function once for each item in a collection
     - :meth:`ThreadPoolExecutor.map() <concurrent.futures.Executor.map>`
   * - Wait for threads to finish
     - A :keyword:`with` block around a
       :class:`~concurrent.futures.ThreadPoolExecutor`, or
       :meth:`Thread.join() <threading.Thread.join>`
   * - Handle an exception raised in another thread
     - Call :meth:`~concurrent.futures.Future.result` on the
       :class:`~concurrent.futures.Future` that
       :meth:`ThreadPoolExecutor.submit()
       <concurrent.futures.Executor.submit>` returned.
   * - Run tasks in the background as they arrive
     - A :class:`~concurrent.futures.ThreadPoolExecutor` that the program keeps
       while tasks can still arrive, with a call to
       :meth:`~concurrent.futures.Executor.shutdown` at the end
   * - Call a blocking function from :mod:`asyncio` code
     - :func:`asyncio.to_thread`
   * - Run a function in a thread with low-level control over the thread
     - :class:`threading.Thread`

It is simplest to structure a program so that it waits for all of the work
that it starts in other threads.
:meth:`Thread.join() <threading.Thread.join>` waits for a thread to finish.
:meth:`Future.result() <concurrent.futures.Future.result>` waits for a call
that was submitted to an executor, and then returns the value that the function
returned or raises the exception that it raised. An exception in a call whose
``result()`` is never called is discarded without any message, so it is
usually best to call ``result()`` even when the function returns nothing.

With a :class:`threading.Thread`, ``join()`` does not return the value that the
function returned, and if the function raises an exception, ``join()`` does
not raise it. :func:`threading.excepthook` prints a traceback and the rest of
the program continues to run. Because ``result()`` returns values and raises
exceptions and ``join()`` does neither, most examples in this guide use
:class:`~concurrent.futures.ThreadPoolExecutor`. The ``ThreadPoolExecutor``
documentation has more information, including :ref:`an example that fetches
several web pages <threadpoolexecutor-example>`.

Some examples use ``Thread`` directly, when they are about data that the
threads share and have no result to return.


Stopping threads
----------------

Python waits for every thread to finish before a program exits, so one thread
that never finishes prevents the whole program from exiting.

Stopping a long-running thread is tricky. Python has no way to stop a thread
from outside, and a thread stopped at an arbitrary point could leave a
:term:`lock` held or shared data half updated. Cancelling a thread therefore
requires coordination, for example by having the thread periodically check a
:class:`threading.Event` and return when the event is set.
:ref:`multi-threading-stopping-long-running` has an example.

Many programs never need to stop a thread, because every function that they
run in a thread does a limited amount of work and then returns. A problem
occurs when a failure causes a function to wait for a long time, for example
when a server stops responding to a network request. The simplest safeguard is
to pass a timeout to each call that can wait for a long time. A timeout passed
to :meth:`Future.result() <concurrent.futures.Future.result>` or
:meth:`Thread.join() <threading.Thread.join>` does not stop the function. The
timeout only limits how long the caller waits, and the thread continues to
run.

A thread that runs until it is told to stop is much harder to write correctly,
because the thread has to check for the request to stop at every point where
it waits. It is best to avoid long-running threads unless the program really
needs them.

A :attr:`daemon thread <threading.Thread.daemon>` does not prevent the program
from exiting, so daemon threads are a last resort for work that cannot be
stopped in any other way. Daemon threads are even harder to write correctly,
because a daemon thread is stopped at an arbitrary point when the program
exits and the thread's cleanup code does not run.
:ref:`multi-threading-stopping-long-running` also covers daemon threads.


.. _multi-threading-counter-example:

Understanding race conditions
=============================

A program with a :term:`race condition` can give different results from run to
run. Race conditions occur in real programs when threads update an object
that they share, for example in a web application server that tracks page
views.

A :class:`threading.Thread` discards the value that its function returns, so a
function that runs in a ``Thread`` has to store its result in an object that
the rest of the program can read. The function can store the result in a
dictionary under a key that no other thread uses, send the result through a
:class:`queue.Queue`, or update an object that every thread shares. The
program below updates a shared object, to illustrate what can go wrong when
several threads update the same object concurrently. The program starts four
threads, and each thread adds one to a single counter in a shared dictionary a
million times::

   import threading

   counters = {}

   def increment(key, times):
       for _ in range(times):
           counters[key] = counters.get(key, 0) + 1

   threads = [
       threading.Thread(target=increment, args=("a", 1_000_000))
       for _ in range(4)
   ]
   for thread in threads:
       thread.start()
   for thread in threads:
       thread.join()

   print(counters["a"])

Calling ``join()`` on each thread waits for the thread to finish, so the
program prints the counter after all the work is done.

A single-threaded program that calls ``increment()`` four times always prints
``4000000``. The multi-threaded program almost always prints a smaller number,
on both builds, and the number differs from run to run. At the time of
writing, on an Apple M1 CPU, three runs on each build printed the values in
the table below.

.. list-table::
   :header-rows: 1
   :widths: 50 50

   * - Default build
     - Free-threaded build
   * - 2532522
     - 1051118
   * - 2667292
     - 1062839
   * - 2357415
     - 1048036

The line that updates the counter performs three steps: read the current
value, add one to the value, and write the result back. When a second thread
writes a new value after the first thread's read and before the first thread's
write, the first thread replaces the new value with an out-of-date value, and
the increments that the second thread made are lost. How many increments are
lost depends on exactly when each thread runs. The interpreter and the
operating system decide when each thread runs, and the timing is different on
every run.

Using a :class:`~concurrent.futures.ThreadPoolExecutor` does not prevent race
conditions. A function submitted to an executor can update a shared object
just as ``increment()`` does. An executor only allows a function to return a
result without sharing anything.

How often a race condition gives a wrong answer depends on the build, the
hardware and what else the computer is doing. The same program can give a wrong
answer on nearly every run on one computer and only occasionally on another, so
a run, or even many runs in a row, that gives the right answer does not show
that the code is thread-safe.

.. admonition:: Build differences

   With the interpreter's default settings, race conditions cause wrong
   results much more often on the free-threaded build. On the default build
   only one thread runs Python code at a time, so another thread can only run
   between two operations when the interpreter switches threads. Switches are
   rare enough to hide many race conditions. On the free-threaded build
   threads run Python code in parallel, so their operations interleave all
   the time.

   Running a program on the free-threaded build is a good way to find race
   conditions that the default build hides. On the default build,
   :func:`sys.setswitchinterval` sets how often the interpreter switches
   threads. The interval is a number of seconds, and the default is 5
   milliseconds. Setting the interval to one microsecond while debugging
   makes many of the race conditions that the default build hides produce
   wrong results, although not all of them::

      import sys

      sys.setswitchinterval(1e-6)  # one microsecond

A sequence of steps that is only correct if no other thread changes the data
in between is called a *compound operation*. The update in ``increment()`` is
a compound operation. Most race conditions are caused by one of two kinds of
compound operation:

Read-modify-write
   The code reads a value, computes a new value from the old value, and writes
   the new value back, as ``increment()`` does. An augmented assignment such as
   ``total += 1`` is also a read-modify-write.

Check-then-act
   The code tests a condition and then acts on the outcome::

      if key not in cache:
          cache[key] = load(key)

   Another thread can add ``key`` after the test, so ``load()`` can run more
   than once for the same key.

On both builds, a single operation on a built-in type is safe when several
threads use the same object. For example, a call such as
``counters.get(key, 0)`` or an assignment such as ``counters[key] = n`` never
corrupts the dictionary. A sequence of safe operations is not itself safe,
because the interpreter cannot know that the read and the write in
``increment()`` belong together.

An operation that other threads cannot interrupt or observe half done is called
:term:`atomic <atomic operation>`. An operation is only guaranteed to be atomic
if the operation is documented as atomic: in :ref:`threadsafety` for built-in
types, and in the library's own documentation for types that a library
provides. In every other case another thread may run arbitrary code between any
two operations on shared data.

When threads access the same memory at the same time without synchronization,
and at least one of the threads writes to the memory, the access is called a
:term:`data race`. Data races only happen in :term:`native code`, for example
in an :term:`extension module` that is not thread-safe, and can corrupt memory
or crash the program. The program above has no data race, because the
dictionary synchronizes access to its own memory. The program has a race
condition, which is an error in the logic of the program.


Should I use threads at all?
============================

.. TODO: keep this to a few paragraphs, with links rather than detail.
   The :ref:`example of four threads updating a shared counter
   <multi-threading-counter-example>` is deliberately simple, but it
   illustrates a problem that comes up in many real programs. Even when each
   thread has a clear job to do, you still need to think about how the threads
   use the data they share. The table below shows how threads can help with a
   variety of common programming tasks.

..
   .. list-table::
      :header-rows: 1
      :widths: 40 60

      * - Programming task
        - How threads can help
      * - **Data processing**

          Calculate monthly sales totals from daily data files
        - Each worker reads a different day's CSV file and returns a subtotal.
          While one worker waits for data from disk, another can process rows
          from its own file. With the free-threaded build, workers can also
          compute their subtotals in parallel. The main thread adds the
          subtotals.
      * - **Web development**

          Display a package's expected delivery date on an order page
        - Suppose a shipping company provides a Python library for tracking
          packages. Its lookup function sends a tracking number and waits for
          a response. An :mod:`asyncio` web application can run that function
          in a worker thread with :func:`asyncio.to_thread` so the event loop
          can handle other requests while the worker waits.
      * - **Automation**

          Move a robot from plant to plant and photograph each one
        - The thread that controls the robot can put each photograph on a
          queue. A worker thread saves it to disk while the control thread
          moves the robot to the next plant.
      * - **Machine learning**

          Load batches of training data for a machine learning model
        - A worker thread can read the next batch from disk while the
          training loop processes the current batch. A bounded
          :class:`queue.Queue` limits how many batches wait in memory for
          the training loop.
      * - **Image processing**

          Apply a filter to a stack of images and store the results in an array
        - Each worker can filter a different image and write to a separate
          slice of the output array. The workers can process images in
          parallel on the free-threaded build, or on the default build if
          the filter releases the GIL.
      * - **Desktop applications**

          Open a large file in a graphical desktop application
        - A worker thread can read the file while the user interface thread
          continues to process keyboard and mouse input. With the
          free-threaded build, the worker can parse the file in Python on one
          core while a Python event handler responds to a keystroke on another.
      * - **Continuous integration testing**

          Identify broken external links before publishing a documentation site
        - Worker threads can check links from different pages concurrently.
          If a request fails, the worker sends the source page, URL, and
          error to the main thread through a queue. The main thread groups
          failures by source page. Passing these results directly avoids
          interprocess communication (IPC) and pickling.
      * - **Batch scoring**

          Grade thousands of multiple-choice examinations
        - Each worker reads the same answer key and grades a separate batch.
          With the free-threaded build, the workers can execute the Python
          grading code on separate CPU cores.

.. TODO: compare the shared counter with the link checker, where only the
   main thread updates the report.
   - Sharing implies synchronization, and synchronization has a cost even when
     the program takes no locks of its own. On the default build the GIL
     synchronizes: only one thread runs Python code at a time. On the
     free-threaded build the interpreter synchronizes per object (reference
     counts, per-object locks), so threads that use the same objects slow each
     other down. Measure and weigh the cost of synchronization against the cost
     of copying data between processes or interpreters.
   - Processes and interpreters can use a results queue too. Sending ordinary
     Python objects usually involves serialization and copying. If workers
     update their own copies of a dict, the program has to decide how to
     combine their changes.
   - Do not name QSBR or other interpreter internals here.
   - Use a separate process when you need isolation from crashes.
   - No concurrency: a single-threaded program that is fast enough is the
     easiest to get right. Measure before adding threads.
   - See the :ref:`table of concurrency options <concurrency-choosing>` for
     :term:`CPU-bound` and :term:`I/O-bound` work. Refer back to "Threads
     and parallelism" for why the build matters for CPU-bound Python code.
   - Link to "asyncio and free-threaded Python"
     (library/asyncio-threading.rst) for combining asyncio with threads.
     See also the interpreter pool example in loop.run_in_executor().


Strategies for sharing data
===========================

The strategies below are ordered from the one to reach for first to the one
to reach for last. Each fixes the same running example, a global dictionary
used as a cache, so that the costs can be compared.

.. TODO: introduce the running example: a module-level dict cache filled by
   an expensive function, called from several threads. The check-then-act
   snippet in "Understanding race conditions" already uses ``cache`` and
   ``load()``, so keep those names.

.. TODO: every rating in this table is a placeholder judgment and needs
   review.

.. _multi-threading-trade-offs:

.. list-table:: Trade-offs between the strategies
   :header-rows: 1
   :widths: 18 11 11 11 11 38

   * - Strategy
     - Hard to get wrong
     - Scales when reads dominate
     - Scales when writes dominate
     - Simple code
     - Main cost
   * - :ref:`Don't share <multi-threading-dont-share>`
     - High
     - High
     - High
     - Medium
     - The work has to partition cleanly
   * - :ref:`Share immutable objects <multi-threading-immutable>`
     - High
     - High
     - Low
     - Medium
     - Every update makes a copy
   * - :ref:`Hand off ownership <multi-threading-handoff>`
     - Medium
     - Medium
     - Medium
     - Medium
     - Queue overhead; the program becomes a pipeline
   * - :ref:`Rely on guarantees provided by built-ins
       <multi-threading-built-in-guarantees>`
     - Medium
     - High
     - Medium
     - High
     - Only single operations are safe; copy-on-write copies on every write
   * - :ref:`One coarse lock <multi-threading-coarse-lock>`
     - Medium
     - Low
     - Low
     - High
     - Threads take turns
   * - :ref:`Fine-grained locks <multi-threading-fine-grained-locks>`
     - Low
     - High
     - Medium
     - Low
     - :term:`Deadlock <deadlock>` risk; hard to verify


.. _multi-threading-dont-share:

Don't share
-----------

.. TODO:
   - What matters is shared mutation. Work that is partitioned so that no
     two threads touch the same data is safe by construction.
   - Example: filling an image where each thread fills a disjoint band.
     Standard library only (bytearray or list), using executor.map().
   - Per-thread results merged at the end. This also fixes the counter.
   - threading.local and contextvars for per-thread state; when to prefer
     which.
   - Cost: the work has to be restructured, and per-thread copies of a cache
     multiply memory use and repeat work.
   - Build difference: sys.flags.thread_inherit_context defaults differ, so
     whether a new thread sees the caller's context variables depends on the
     build.
   - Build difference: the partitioned example is safe on both builds.
     Under the GIL it is only faster if the work on each piece releases the
     GIL. On the free-threaded build, pure-Python work speeds up too.


.. _multi-threading-immutable:

Share immutable objects
-----------------------

.. TODO:
   - tuple, frozenset, frozendict, frozen dataclasses.
   - Immutability is shallow: a tuple of lists is still shared mutable state.
   - Cost: every update builds a new object.


.. _multi-threading-handoff:

Hand off ownership
------------------

.. TODO:
   - Only one thread owns an object at a time; queue.Queue transfers it.
   - Producer-consumer example, including Queue.shutdown().
   - Cost: queue overhead, and the program has to be shaped as a pipeline.


.. _multi-threading-built-in-guarantees:

Rely on guarantees provided by built-ins
----------------------------------------

.. TODO:
   - A single operation on a built-in type needs no lock if the thread
     safety reference (the "threadsafety" label) documents it as safe. Fix
     the running example's cache with one call to dict.setdefault().
   - Only behaviour documented for both builds counts as a guarantee. Link
     to the thread safety reference instead of listing operations here.
   - Build difference: the GIL can mask a race condition. ``total += 1`` on a
     shared variable is a read-modify-write, and the FAQ entry "What kinds of
     global value mutation are thread-safe?" lists ``i = i+1`` as not atomic.
     In current CPython ``total += 1`` does not lose updates on the default
     build. ``total += 1`` loses updates on the free-threaded build, and lost
     updates on the default build before 3.10. Present the default-build
     behaviour as masking and not as a guarantee.
   - A sequence of safe operations is not safe: refer back to compound
     operations in "Understanding race conditions".
   - Cost on the free-threaded build: the built-in types take per-object
     locks, so threads writing to one object take turns.
   - Copy-on-write relies on the guarantee for single operations, because
     reading a reference and rebinding a reference are each one operation.
   - Define copy-on-write on first use: never mutate the shared object; copy
     it, modify the copy, then rebind the shared reference. Distinguish from
     the lazy-copy
     optimization of the same name (fork, pandas).
   - Readers take one snapshot of the shared reference and use only that.
   - Without a writer lock, the last writer wins and concurrent updates are
     lost. That is fine for memoization and wrong for most other state.
     Adding a lock around writers fixes it and keeps readers lock-free.
   - Cost of copy-on-write: each write copies the whole structure.


.. _multi-threading-coarse-lock:

One coarse lock
---------------

.. TODO:
   - threading.Lock around every access, with the "with" statement.
   - A lock only protects data if every access takes it.
   - Checking again after acquiring the lock; one-time initialization.
   - threading.RLock: with one lock, a function that holds it and calls
     another function that takes it blocks forever. RLock lets the thread
     that holds the lock acquire it again. Leave what RLock hides to the
     "Locking hazards" section planned for a later PR.
   - Cost: threads take turns, so there is no parallel speedup inside the
     lock.


.. _multi-threading-fine-grained-locks:

Fine-grained locks
------------------

.. TODO:
   - One lock per object or per shard of the data.
   - Cost: more locks mean more ways to deadlock and code that is harder to
     verify.
   - Removing your own locks does not guarantee scaling, because the
     interpreter still synchronizes access to shared objects. Link to the
     synchronization cost bullet in "Should I use threads at all?".


Coordinating threads
====================

.. TODO: a table from the need to the primitive, with little or no prose:
   - wait until something has happened: threading.Event
   - wait until a condition on shared state holds: threading.Condition
   - limit how many threads do something at once: threading.Semaphore
   - start several threads at the same moment: threading.Barrier
   - pass work between threads: queue.Queue


.. _multi-threading-background-tasks:

Running tasks in the background
===============================

.. TODO:
   - Example: a long-lived ThreadPoolExecutor that runs background tasks as
     the tasks arrive. The executor is not created in a "with" block: the
     program keeps the executor and calls shutdown() at the end. Without
     shutdown() the program still waits for pending tasks at exit.
   - Nothing waits on result() for a background task, so a failure is silent.
     Attach a done callback that calls result().
   - The done callback runs in a worker thread, so whatever it touches is
     shared. An exception raised in a callback is logged and ignored.
   - shutdown(cancel_futures=True) drops tasks that have not started. Refer
     to "Stopping threads".
   - Example ideas: lines typed at a prompt, each submitted as it arrives;
     saving items in the background while a main loop produces them.
   - Link the "Run tasks in the background as they arrive" row of the table
     in "Running threads" to this section.


.. _multi-threading-stopping-long-running:

Stopping a long-running thread
------------------------------

.. TODO:
   - Example: a thread that runs until it is told to stop. Its loop does one
     piece of work and then waits with Event.wait(timeout) in place of
     time.sleep(), so the wait ends as soon as the event is set. The main
     thread sets the event and calls join(). Measured: join() returned at
     once and the thread's "finally" clause ran.
   - Every wait in the thread has to notice the request to stop. Setting the
     event does not stop a thread that is blocked in a call that does not
     look at the event (a network read, Queue.get(), a lock). Give blocking
     calls a timeout, or use Queue.shutdown() for a thread that waits on a
     queue. Refer to the producer-consumer example in "Hand off ownership".
   - Advice: a worker function should also support a timeout of its own, so
     that the thread cannot run forever when nothing asks the thread to stop.
     The function takes a timeout argument, computes a deadline with
     time.monotonic(), checks the deadline in its loop, passes the remaining
     time to each blocking call, and raises TimeoutError when the deadline
     passes. Measured: a worker with a 0.5 s timeout raised TimeoutError
     through result() after 0.5 s without the event being set, and the "with"
     block did not wait any longer.
   - A timeout on result() or join() only stops the waiting. Measured with a
     2-second task: result(timeout=0.1) raised TimeoutError after 0.1 s,
     Future.cancel() returned False because the call was already running,
     and the "with" block still waited the full 2 s. After join(timeout=0.1)
     the thread was still alive, and the program waited for the thread at
     exit.
   - Daemon threads: the program exits without waiting for them, and they
     are stopped at an arbitrary point. Measured: a "finally" clause in a
     daemon thread's function did not run at exit. Link to the note on
     daemon threads in the threading documentation.
   - An executor's worker threads are not daemon threads, so only a
     threading.Thread can be a daemon thread.
