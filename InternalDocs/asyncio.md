asyncio
=======


This document describes the working and implementation details of the
[`asyncio`](https://docs.python.org/3/library/asyncio.html) module.

**The following section describes the implementation details of the C implementation**.

# Task management

## Pre-Python 3.14 implementation

Before Python 3.14, the C implementation of `asyncio` used a
[`WeakSet`](https://docs.python.org/3/library/weakref.html#weakref.WeakSet)
to store all the tasks created by the event loop. `WeakSet` was used
so that the event loop doesn't hold strong references to the tasks,
allowing them to be garbage collected when they are no longer needed.
The current task of the event loop was stored in a dict mapping the
event loop to the current task.

```c
    /* Dictionary containing tasks that are currently active in
       all running event loops.  {EventLoop: Task} */
    PyObject *current_tasks;

    /* WeakSet containing all tasks scheduled to run on event loops. */
    PyObject *scheduled_tasks;
```

This implementation had a few drawbacks:

1. **Performance**: Using a `WeakSet` for storing tasks is
inefficient, as it requires maintaining a full set of weak references
to tasks along with corresponding weakref callback to cleanup the
tasks when they are garbage collected.  This increases the work done
by the garbage collector, and in applications with a large number of
tasks, this becomes a bottleneck, with increased memory usage and
lower performance. Looking up the current task was slow as it required
a dictionary lookup on the `current_tasks` dict.

2. **Thread safety**: Before Python 3.14, concurrent iterations over
`WeakSet` was not thread safe[^1]. This meant calling APIs like
`asyncio.all_tasks()` could lead to inconsistent results or even
`RuntimeError` if used in multiple threads[^2].

3. **Poor scaling in free-threading**: Using global `WeakSet` for
storing all tasks across all threads lead to contention when adding
and removing tasks from the set which is a frequent operation. As such
it performed poorly in free-threading and did not scale well with the
number of threads. Similarly, accessing the current task in multiple
threads did not scale due to contention on the global `current_tasks`
dictionary.

## Python 3.14 implementation

To address these issues, Python 3.14 implements several changes to
improve the performance and thread safety of tasks management.

- **Task storage**: Python 3.14 stored tasks in a per-thread circular
  double linked list, so each thread maintained its own list and
  addition and removal were lock free. Python 3.16 replaced that with a
  registry owned by the event loop; see "Per-loop task registry" below.
  The per-thread list was introduced in [Audit asyncio thread
  safety](https://github.com/python/cpython/issues/128002) and removed
  in :gh:`91887`.

- **Per-thread current task**: Python 3.14 stores the current task on
  the current thread state instead of a global dictionary. This
  allows for faster access to the current task without the need for
  a dictionary lookup. Each thread maintains its own current task,
  which is stored in the `PyThreadState` structure. This was
  implemented in https://github.com/python/cpython/issues/129898.

The current task is still stored per thread, which keeps the fast path
free of a loop attribute lookup. The task list moved back to the loop in
Python 3.16: the loop owns a strong reference to every task it has not
finished, and external introspection does not need to look up arbitrary
attributes on the loop, because the interpreter chains the loops' task
registries together and publishes their offsets in the ``AsyncioDebug``
debug section. Third party event loop implementations are supported by the
same mechanism: a loop that cannot hold the registry attribute falls back to
the module's weak set. `uvloop`'s `Loop` is a Cython `cdef class` with no
Python base class and no instance dictionary, so it gets no registry: its
tasks stay in the module's weak set and its behaviour is unchanged, with no
strong retention, no close-time report and no profiler visibility.

## Per-loop task registry

Each event loop owns a registry of the tasks it has not finished yet, and the
registry lives on the loop: it is published in the loop's instance dictionary
under the private name `_asyncio_tasks`. `asyncio.all_tasks(loop)` is a
per-loop lookup instead of a scan of every thread.

Publication is a get-or-create inside one hold of the interpreter's
`asyncio_registries_lock`. The dictionary is written directly, so a loop's own
`__setattr__` is never run for this key, and a thread that loses the race drops
its own registry before linking it anywhere. A loop that cannot hold an
instance attribute, or that already stores something else under that name, is
treated as untrackable rather than being overwritten: its tasks go to the
module's `non_asyncio_tasks` `WeakSet`, which is the behaviour such a loop had
before this registry existed.

```c
typedef struct {
    PyObject_HEAD
    struct llist_node node;        /* interpreter's index of registries */
    PyObject **tasks;              /* owned: one strong reference per task */
    Py_ssize_t ntasks;
    Py_ssize_t tasks_cap;
    PyObject *py_tasks;            /* list: tasks registered by the Python path */
    PyMutex lock;                  /* guards node, tasks and py_tasks */
    uint64_t owner_tid;            /* thread that last registered a task here */
    int released;                  /* set by release_registry() */
    PyInterpreterState *interp;    /* the interpreter this registry is linked in */
} LoopTaskSetObject;
```

There is no set and no linked list of tasks. Membership is the `tasks` array
plus the task's own `task_registered` flag, so registering a task never hashes
it and a `Task` subclass that defines `__eq__` without `__hash__` still
registers. While a task is registered it caches the registry in its
`task_registry` field, and that cached pointer is a reference: the registry
cannot be freed while a task still points at it.

`node` chains every registry of an interpreter onto
`PyInterpreterState.asyncio_registries_head`. The chain is an index, not an
ownership edge: it holds no reference, it exists so the async-aware sampling
profiler can find the loops and so interpreter teardown can find every
registry, and a registry is unlinked before it dies, by `release_registry()`,
by the collector's `tp_clear` and by its own dealloc.

Two locks are involved and they are never held at the same time. The
interpreter's `asyncio_registries_lock` covers publication and the index; each
registry's `lock` covers its two containers. Neither is held across anything
that can run Python: no hashing, no task methods, no attribute access, and no
allocation either, because the array is grown outside the lock and published
inside it, which also means a `tp_traverse` walking the array never waits
behind a `malloc`. The Python path's list is touched under a critical section
on the list object itself, since that is the object being mutated.

`register_task()` adds the task to the array and takes the registry's
reference; `unregister_task()` removes it and drops that reference. The
removal clears the task's cached pointer first and moves that reference into a
local, then takes the lock and swap-removes the entry, so a populated array
always implies at least that many references to the registry, held either by an
entry's task or by the thread removing it.

The ownership edge is strong in both directions: a task holds its loop through
its future's `_loop`, and the loop holds every task it has not finished. A loop
with pending tasks is therefore a reference cycle and is collected as one, so a
loop that is never closed keeps its tasks, and those tasks keep their frames,
until the loop itself is collected. The registry is GC-tracked with a real
`tp_traverse` and `tp_clear` for exactly that reason.

`close()` is the release point for a `BaseEventLoop`. It releases first,
through `asyncio.tasks._release_loop_tasks(loop)`, and reports afterwards, so
nothing in the report can stop the release: a task subclass whose `done()`
raises cannot leave the loop holding its tasks, and the executor shutdown runs
either way. The report names each task the loop still owns, honours
`_log_destroy_pending` as an opt-out by truth test, and claims the report
through a per-task flag so deallocation does not repeat the message.
An ordinary exception raised by a user's exception handler is contained by
`call_exception_handler` and does not stop the remaining reports;
`SystemExit` and `KeyboardInterrupt` propagate out of `close()`. A loop
implementation that replaces `close()` must call the hook itself; a loop that
does not keeps its tasks until they are otherwise released, and the message is
reported when each task is deallocated.

`release_registry()` marks the registry released and detaches both containers
under its lock, then builds the list of tasks it took. A task that registers
against a released registry, which can only happen if the loop is closed
between the lookup and the lock, falls back to the module's `non_asyncio_tasks`
`WeakSet` instead of being dropped, and a released task loses its cached
pointer so that a later `unregister_task()` needs no lock on that registry at
all.

`owner_tid` is the native id of the thread that most recently registered a task
on that loop, which is the thread running the loop in the usual case. A loop
moved between threads while it holds only tasks that are already registered
keeps reporting the previous thread until something registers on it.

After a `fork()`, the child has only the forking thread, so
`_asyncio._reinit_locks_after_fork()` resets the interpreter's
`asyncio_registries_lock` and the lock of every registry still in the index.
Registries of other interpreters are not reset; a non-isolated interpreter that
allows fork and runs asyncio can therefore inherit a locked registry from a
thread that no longer exists.

### Async-aware sampling

The async-aware sampling profiler in `_remote_debugging`
(`get_all_awaited_by()`) walks `PyInterpreterState.asyncio_registries_head`,
then each registry's `tasks` array and `ntasks`, and reports one entry per
loop. The `thread_id` of that entry is the native id of the thread that most
recently registered a task on that loop, which is the thread running it in the
usual case and follows the loop when it is moved between threads. The `node`,
`tasks`, `ntasks` and `owner_tid` offsets are published in the `AsyncioDebug`
debug section next to the `TaskObj` offsets, so the profiler needs no
per-thread task list.

A loop that cannot hold the registry attribute is invisible to the profiler,
where the per-thread walk used to see it: there is no registry to find, and its
tasks are in the module's weak set instead.

## Per-thread current task

This implementation stores the current task in the `PyThreadState`
structure, which allows for faster access to the current task without
the need for a dictionary lookup.

```c
typedef struct PyThreadState {
    ...
    PyObject *asyncio_current_loop;
    PyObject *asyncio_current_task;
} PyThreadState;
```

When a task is entered or left, the current task is updated in the
thread state using `enter_task` and `leave_task` functions. When
`current_task(loop)` is called where `loop` is the current running
event loop of the current thread, no locking is required as the
current task is stored in the thread state and is returned directly
(general case). Otherwise, if the `loop` is not current running event
loop, the `stop-the-world` pause is used to pause all threads in
free-threading and then by iterating over all the thread states and
checking if the `loop` matches with `tstate->asyncio_current_loop`,
the current task is found and returned. If no matching thread state is
found, `None` is returned.

In free-threading, it avoids contention on a global dictionary as
threads can access the current task of their running loop without any
locking.

---

**The following section describes the implementation details of the Python implementation**.

# async generators

This section describes the implementation details of async generators in `asyncio`.

Since async generators are meant to be used from coroutines,
their finalization (execution of finally blocks) needs
to be done while the loop is running.
Most async generators are closed automatically
when they are fully iterated over and exhausted; however,
if the async generator is not fully iterated over,
it may not be closed properly, leading to the `finally` blocks not being executed.

Consider the following code:
```py
import asyncio

async def agen():
    try:
        yield 1
    finally:
        await asyncio.sleep(1)
        print("finally executed")


async def main():
    async for i in agen():
        break

loop = asyncio.EventLoop()
loop.run_until_complete(main())
```

The above code will not print "finally executed", because the
async generator `agen` is not fully iterated over
and it is not closed manually by awaiting `agen.aclose()`.

To solve this, `asyncio` uses the `sys.set_asyncgen_hooks` function to
set hooks for finalizing async generators as described in
[PEP 525](https://peps.python.org/pep-0525/).

- **firstiter hook**: When the async generator is iterated over for the first time,
the *firstiter hook* is called. The async generator is added to `loop._asyncgens` WeakSet
and the event loop tracks all active async generators.

- **finalizer hook**: When the async generator is about to be finalized,
the *finalizer hook* is called. The event loop removes the async generator
from `loop._asyncgens` WeakSet, and schedules the finalization of the async
generator by creating a task calling `agen.aclose()`. This ensures that the
finally block is executed while the event loop is running. When the loop is
shutting down, the loop checks if there are active async generators and if so,
it similarly schedules the finalization of all active async generators by calling
`agen.aclose()` on each of them and waits for them to complete before shutting
down the loop.

This ensures that the async generator's `finally` blocks are executed even
if the generator is not explicitly closed.

Consider the following example:

```python
import asyncio

async def agen():
    try:
        yield 1
        yield 2
    finally:
        print("executing finally block")

async def main():
    async for item in agen():
        print(item)
        break  # not fully iterated

asyncio.run(main())
```

```mermaid
flowchart TD
    subgraph one["Loop running"]
        A["asyncio.run(main())"] --> B
        B["set async generator hooks <br> sys.set_asyncgen_hooks()"] --> C
        C["async for item in agen"] --> F
        F{"first iteration?"} --> |true|D
        F{"first iteration?"} --> |false|H
        D["calls firstiter hook<br>loop._asyncgen_firstiter_hook(agen)"] --> E
        E["add agen to WeakSet<br> loop._asyncgens.add(agen)"] --> H
        H["item = await agen.\_\_anext\_\_()"] --> J
        J{"StopAsyncIteration?"} --> |true|M
        J{"StopAsyncIteration?"} --> |false|I
        I["print(item)"] --> S
        S{"continue iterating?"} --> |true|C
        S{"continue iterating?"} --> |false|M
        M{"agen is no longer referenced?"} --> |true|N
        M{"agen is no longer referenced?"} --> |false|two
        N["finalize agen<br>_PyGen_Finalize(agen)"] --> O
        O["calls finalizer hook<br>loop._asyncgen_finalizer_hook(agen)"] --> P
        P["remove agen from WeakSet<br>loop._asyncgens.discard(agen)"] --> Q
        Q["schedule task to close it<br>self.create_task(agen.aclose())"] --> R
        R["print('executing finally block')"] --> E1

    end

    subgraph two["Loop shutting down"]
        A1{"check for alive async generators?"} --> |true|B1
        B1["close all async generators <br> await asyncio.gather\(*\[ag.aclose\(\) for ag in loop._asyncgens\]"] --> R
        A1{"check for alive async generators?"} --> |false|E1
        E1["loop.close()"]
    end

```

[^1]: https://github.com/python/cpython/issues/123089
[^2]: https://github.com/python/cpython/issues/80788
