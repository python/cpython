.. currentmodule:: asyncio


=========
Extending
=========

The main direction for :mod:`asyncio` extending is writing custom *event loop*
classes. Asyncio has helpers that could be used to simplify this task.

.. note::

   Third-parties should reuse existing asyncio code with caution,
   a new Python version is free to break backward compatibility
   in the *internal* part of the API.


.. _writing_custom_event_loop:

Writing a custom event loop
===========================

:class:`asyncio.AbstractEventLoop` declares very many methods.
See :ref:`asyncio-event-loop-methods` for the full list.
Implementing them all from scratch is a tedious job.

A loop can get many common methods implementation for free by inheriting from
:class:`asyncio.BaseEventLoop`.

In turn, the successor should implement a bunch of *private* methods declared but not
implemented in :class:`asyncio.BaseEventLoop`.

For example, ``loop.create_connection()`` checks arguments, resolves DNS addresses, and
calls ``loop._make_socket_transport()`` that should be implemented by inherited class.
The ``_make_socket_transport()`` method is not documented and is considered as an
*internal* API.



Future and Task private constructors
====================================

:class:`asyncio.Future` and :class:`asyncio.Task` should be never created directly,
please use corresponding :meth:`loop.create_future` and :meth:`loop.create_task`,
or :func:`asyncio.create_task` factories instead.

However, third-party *event loops* may *reuse* built-in future and task implementations
for the sake of getting a complex and highly optimized code for free.

For this purpose the following, *private* constructors are listed:

.. method:: Future.__init__(*, loop=None)

   Create a built-in future instance.

   *loop* is an optional event loop instance.

.. method:: Task.__init__(coro, *, loop=None, name=None, context=None)

   Create a built-in task instance.

   *loop* is an optional event loop instance. The rest of arguments are described in
   :meth:`loop.create_task` description.

   .. versionchanged:: 3.11

      *context* argument is added.



Task lifetime support
=====================

A third party task implementation should call the following functions to keep a task
visible by :func:`asyncio.all_tasks` and :func:`asyncio.current_task`:

.. function:: _register_task(task)

   Register a new *task* as managed by *asyncio*.

   Call the function from a task constructor.

   Registration gives the task's loop a strong reference to the task, which
   it releases when the task finishes or when the loop is closed. The registry
   is created on the loop's first registration and stored in the loop's
   instance dictionary under the private name ``_asyncio_tasks``, so a loop
   that accepts attributes needs no code change, and a loop whose
   ``__setattr__`` raises :exc:`AttributeError` is supported too, because the
   dictionary is written directly. A loop whose instances have no instance
   dictionary at all (a loop with ``__slots__``, or a C loop) keeps working
   through a module-level weak set: its tasks are neither kept alive by the
   loop nor visible to the profiler, and the "Task was destroyed but it is
   pending!" message for them is reported when a task is collected rather than
   when the loop is closed.

.. function:: _release_loop_tasks(loop)

   Release the tasks the *loop* still owns and return them as a list.

   :class:`asyncio.BaseEventLoop` calls this from its ``close()`` before
   reporting the pending tasks. An event loop implementation that replaces
   ``close()`` must call it too, from its own ``close()``, or its tasks stay
   strongly held by the loop after it is closed and the "Task was destroyed
   but it is pending!" message is reported when each task is deallocated
   instead of when the loop is closed.

.. function:: _unregister_task(task)

   Unregister a *task* from *asyncio* internal structures.

   The function should be called when a task is about to finish.

.. function:: _enter_task(loop, task)

   Switch the current task to the *task* argument.

   Call the function just before executing a portion of embedded *coroutine*
   (:meth:`coroutine.send` or :meth:`coroutine.throw`).

.. function:: _leave_task(loop, task)

   Switch the current task back from *task* to ``None``.

   Call the function just after :meth:`coroutine.send` or :meth:`coroutine.throw`
   execution.
