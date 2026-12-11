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
debug section. Third party event loop implementations such as `uvloop`
are supported by the same mechanism: a loop that cannot hold the
registry attribute falls back to the module's weak set.

## Per-loop task registry

Each event loop owns a registry of the tasks it has not finished yet. The
registry is not stored on the loop: it lives in a per-interpreter map keyed by
a weak reference to the loop, so a loop type that cannot hold an attribute is
tracked like any other, and a dropped loop does not keep its registry alive.
`asyncio.all_tasks(loop)` is a per-loop lookup instead of a scan of every
thread.

```c
typedef struct {
    PyObject_HEAD
    struct llist_node node;        // interpreter's list of registries
    struct llist_node tasks_head;  // tasks registered by the C path
    PyObject *py_tasks;            // list: tasks registered by the Python path
    PyObject *loop_ref;            // weak reference to the loop
    PyInterpreterState *interp;
    uint64_t owner_tid;            // native id of the thread that last
                                   // registered a task on this loop
    int released;
} LoopTaskSetObject;
```

There is no set. Membership is the intrusive list plus the task's
`task_registered` flag, so registering a task never hashes it and a `Task`
subclass that defines `__eq__` without `__hash__` still registers.

```c
typedef struct TaskObj {
    ...
    struct llist_node task_node;
} TaskObj;
```

`node` chains every registry of an interpreter onto
`PyInterpreterState.asyncio_registries_head`, so the async-aware sampling
profiler can find the loops. `tasks_head` is the head of a circular doubly
linked list of that loop's tasks. The registry owns one reference per linked
task, because the list links a task but does not own it.

All mutation happens under `PyInterpreterState.asyncio_registries_lock`, one
lock for the whole registry: there is no per-registry mutex, no lock order to
get wrong, and nothing to reset in a forked child beyond that one lock. No
Python code runs under it: no hashing, no task methods, no attribute access.
Snapshots are collected into an array sized outside the lock, and the Python
path's list is only touched with its own per-object lock, because allocating
under the registry lock could run a collection and a finalizer that
unregisters a task.

`register_task()` links the task and takes the registry's reference;
`unregister_task()` unlinks it and drops that reference. There is no
per-thread task list, no transfer of lingering tasks when a thread state is
deallocated, and no thread id stored on the task: the loop owns the task.

The ownership edge is strong in both directions: a task holds its loop through
its future's `_loop`, and the loop holds every task it has not finished. A loop
with pending tasks is therefore a reference cycle and is collected as one, so a
loop that is never closed keeps its tasks, and those tasks keep their frames,
until the loop itself is collected.

`close()` is the release point. It releases first, through
`asyncio.tasks._release_loop_tasks(loop)`, and reports afterwards, so nothing
in the report can stop the release: a task subclass whose `done()` raises, or a
`SystemExit` from a handler, cannot leave the loop holding its tasks. The
report names each task the loop still owns, honours `_log_destroy_pending` as
an opt-out, and clears the flag so deallocation does not repeat the message.
A loop implementation that replaces `close()` must call the hook itself; a loop
that does not keeps its tasks until they are otherwise released, and the
message is reported when the task is deallocated.

`owner_tid` is the native id of the thread that most recently registered a task
on that loop, which is the thread running the loop in the usual case. A loop
moved between threads while it holds only tasks that are already registered
keeps reporting the previous thread until something registers on it.

The registry is created by the first registration or query for a loop and is
unlinked from the interpreter's list and the map by `close()`, and by
`module_clear()` at interpreter teardown. A loop that cannot be
weak-referenced cannot be keyed safely, because a strong key would keep it and
its registry alive forever; such a loop's tasks go to the module's
`non_asyncio_tasks` `WeakSet` and are not visible to the profiler.

### Async-aware sampling

The async-aware sampling profiler in `_remote_debugging`
(`get_all_awaited_by()`) walks `PyInterpreterState.asyncio_registries_head`,
then each registry's `tasks_head`, and reports one entry per loop. The
`thread_id` of that entry is the native id of the thread that most recently
registered a task on that loop, which is the thread running it in the usual
case and follows the loop when it is moved between threads. The `node`, `tasks_head` and
`owner_tid` offsets are published in the `AsyncioDebug` debug section next to
the `TaskObj` offsets, so the profiler needs no per-thread task list.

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
