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

Each event loop owns a registry of the tasks it has not finished yet, stored on
the loop object as `loop._asyncio_tasks`. The registry is a `set` subclass
(`_asyncio._LoopTaskSet`), so `asyncio.all_tasks(loop)` is a per-loop lookup
instead of a scan of every thread, and it carries two C-level links:

```c
typedef struct {
    PySetObject set;
    struct llist_node node;        // interpreter's list of registries
    struct llist_node tasks_head;  // this loop's tasks
    uint64_t owner_tid;            // native id of the thread that last
                                   // registered a task on this loop
} LoopTaskSetObject;
```

`node` chains every registry of an interpreter onto
`PyInterpreterState.asyncio_registries_head`, protected by
`asyncio_registries_lock`, because registries are created and destroyed from
any thread. `tasks_head` is the head of a circular doubly linked list of that
loop's tasks, using the embedded `llist_node` in each `TaskObj`:

```c
typedef struct TaskObj {
    ...
    struct llist_node task_node;
} TaskObj;
```

`register_task()` adds the task to the loop's set and links it into
`tasks_head` under the set's own critical section; `unregister_task()` removes
it from both under the same critical section. There is therefore no per-thread
task list, no transfer of lingering tasks when a thread state is deallocated,
and no thread id stored on the task: the loop owns the task, and
`loop.close()` is the single release point. A loop that cannot hold the
attribute at all (a mock, a `__slots__` duck type, a raising `__setattr__`),
or that holds something which is not a set, falls back to the module's
`non_asyncio_tasks` `WeakSet`.

The ownership edge is strong in both directions: a task holds its loop
through its future's `_loop`, and the loop holds every task it has not
finished. A loop with pending tasks is therefore a reference cycle, and it is
collected as one: `del loop` while a task is pending does not finalize the
loop, and `close()` is what releases the tasks. `close()` reports each task it
still owns to the loop's exception handler before releasing it, so the
"Task was destroyed but it is pending!" message no longer waits for a
collection or for the last outside reference to go away, and it sets
`_log_destroy_pending` on those tasks so deallocation does not repeat the
message. After `close()`, `asyncio.all_tasks(loop)` reports nothing: the loop
no longer owns any task.

Invariant: the C registration path maintains both the set and the
`tasks_head` list. The private Python path (`asyncio.tasks._py_register_task`)
adds to the set only, exactly as it did before this change, so a task
registered that way is visible to `all_tasks()` but not to the profiler's list
walk. Nothing may add a third structure to keep in sync; a design that makes
the list the single source of truth is a separate change.

The registry is created lazily by the first task registration on the loop and
unlinks itself from the interpreter's list when it is deallocated.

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
