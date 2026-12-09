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
CPython, :term:`parallelism` between threads is only possible while an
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

.. TODO: link glossary entries on first use. Beyond the ones linked above,
   the glossary has: atomic operation, concurrent modification, data race,
   deadlock, global interpreter lock, global state, immutable, lock-free,
   mutable, per-object lock, reentrant, synchronization primitive.

The advice applies both to the default build of CPython and to the
:term:`free-threaded build`. Places where the two builds
behave differently are marked with a box titled "Free-threaded build".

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
   every time and describe both builds inside the box when the difference
   is about the default build:

      .. admonition:: Free-threaded build

         Concurrent calls to ``next()`` on one iterator can skip or
         duplicate items.


Running threads
===============

The standard library has several interfaces for running a code in another
thread. The table below states, for each of a set of common tasks, the best
tool to use for that task.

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
   * - Run a function in a thread with low-level control over the thread
     - :class:`threading.Thread`
   * - Call a blocking function from :mod:`asyncio` code
     - :func:`asyncio.to_thread`
   * - Wait for threads to finish
     - A :keyword:`with` block around a
       :class:`~concurrent.futures.ThreadPoolExecutor`, or
       :meth:`Thread.join() <threading.Thread.join>`
   * - Handle an exception raised in another thread
     - Call :meth:`~concurrent.futures.Future.result` on the
       :class:`~concurrent.futures.Future` that
       :meth:`ThreadPoolExecutor.submit()
       <concurrent.futures.Executor.submit>` returned.

Stopping a long-running thread is tricky. Python has no way to stop a thread
from outside, and a thread stopped at an arbitrary point could leave a lock
held or shared data half updated. Cancelling a thread therefore requires
coordination, for example by having the thread periodically check a
:class:`threading.Event` and return when the event is set.


.. _multi-threading-counter-example:

Understanding race conditions
=============================

.. TODO:
   - Motivating example: a counter. Show the serial version giving a
     consistent result, then an unsynchronized threaded version giving
     results that vary from run to run.
   - The example has to fail on both builds. A bare ``counter += 1`` loop
     almost never loses updates under the GIL since 3.10, because thread
     switches only happen at backward jumps and calls. Use a check-then-act
     with a call in the middle, or use the difference to show that the GIL
     hides races without removing them.
   - Define "data race" and "race condition" and keep them distinct.
     Link the glossary entries for both, and for "atomic operation".
   - Compound operations: check-then-act and read-modify-write.
   - What built-in types guarantee: single operations are safe, sequences of
     them are not. Link to the thread safety reference.
   - Wording: reserve "guarantee" for documented behaviour on both builds.
     Anything else that happens to hold under the GIL is not to be relied on.


Should I use threads at all?
============================

.. TODO: keep this to a few paragraphs, with links rather than detail.
   The :ref:`example of two threads updating a shared counter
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
   an expensive function, called from several threads.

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
     - Deadlock risk; hard to verify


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
