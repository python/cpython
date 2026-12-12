#ifndef Py_BUILD_CORE_BUILTIN
#  define Py_BUILD_CORE_MODULE 1
#endif

#include "Python.h"
#include "pycore_freelist.h"      // _Py_FREELIST_POP()
#include "pycore_genobject.h"
#include "pycore_llist.h"         // struct llist_node
#include "pycore_list.h"          // _PyList_AppendTakeRef()
#include "pycore_lock.h"          // _PyMutex_at_fork_reinit()
#include "pycore_modsupport.h"    // _PyArg_CheckPositional()
#include "pycore_moduleobject.h"  // _PyModule_GetState()
#include "pycore_object.h"        // _PyObject_SetMaybeWeakref
#include "pycore_pylifecycle.h"   // _Py_IsInterpreterFinalizing()
#include "pycore_pystate.h"       // _PyThreadState_GET()
#include "pycore_runtime_init.h"  // _Py_ID()
#include "pycore_tuple.h"         // _PyTuple_FromPair

#include <stddef.h>               // offsetof()


/*[clinic input]
module _asyncio
[clinic start generated code]*/
/*[clinic end generated code: output=da39a3ee5e6b4b0d input=8fd17862aa989c69]*/

typedef enum {
    STATE_PENDING,
    STATE_CANCELLED,
    STATE_FINISHED
} fut_state;

#define FutureObj_HEAD(prefix)                                              \
    PyObject_HEAD                                                           \
    PyObject *prefix##_loop;                                                \
    PyObject *prefix##_callback0;                                           \
    PyObject *prefix##_context0;                                            \
    PyObject *prefix##_callbacks;                                           \
    PyObject *prefix##_exception;                                           \
    PyObject *prefix##_exception_tb;                                        \
    PyObject *prefix##_result;                                              \
    PyObject *prefix##_source_tb;                                           \
    PyObject *prefix##_cancel_msg;                                          \
    PyObject *prefix##_cancelled_exc;                                       \
    PyObject *prefix##_awaited_by;                                          \
    fut_state prefix##_state;                                               \
    /* Used by profilers to make traversing the stack from an external      \
       process faster. */                                                   \
    char prefix##_is_task;                                                  \
    char prefix##_awaited_by_is_set;                                        \
    /* These bitfields need to be at the end of the struct                  \
       so that these and bitfields from TaskObj are contiguous.             \
    */                                                                      \
    unsigned prefix##_log_tb: 1;                                            \
    unsigned prefix##_blocking: 1;                                          \

typedef struct {
    FutureObj_HEAD(fut)
} FutureObj;

typedef struct TaskObj {
    FutureObj_HEAD(task)
    unsigned task_must_cancel: 1;
    unsigned task_log_destroy_pending: 1;
    int task_num_cancels_requested;
    PyObject *task_fut_waiter;
    PyObject *task_coro;
    PyObject *task_name;
    PyObject *task_context;
    /* gh-91887: the loop owns a strong reference to every registered task, in
       an array on the loop's registry. There is no per-thread list any more. */
    /* gh-91887: separate storage, not three bitfields in one word. A bitfield
       write is a read-modify-write of the whole unit, so a thread setting
       task_reported while another clears task_registered could lose one of the
       two updates. These flags are written from the step, from a finalizer and
       from close(), which can be different threads. */
    unsigned char task_registered;
    unsigned char task_foreign;
    /* gh-91887: set by whichever path reports this task as destroyed while
       pending, so close() and the finalizer cannot both report it. */
    unsigned char task_reported;
    /* gh-91887: the registry this task is in, cached at registration so that
       unregister does no attribute lookup and no module-state lookup. */
    PyObject *task_registry;
} TaskObj;

/* gh-91887: one registry per event loop, stored on the loop as the attribute
 * `loop._asyncio_tasks`, and owning a strong reference to every task the loop
 * has not finished.
 *
 *   - `tasks` is an owned array of strong references to the tasks this loop
 *     has not finished. An array rather than intrusive nodes in the tasks
 *     themselves, so no two types' tp_clear functions ever hold pointers into
 *     each other's memory, and the async-aware sampling profiler walks loops
 *     and then each loop's array;
 *   - `node` chains every registry of the interpreter together. That chain is
 *     a non-owning index: it holds no reference, it exists so the profiler can
 *     find the loops, and a registry is unlinked from it before it dies.
 *
 * The registry is GC-tracked (Py_TPFLAGS_HAVE_GC with a real tp_traverse and
 * tp_clear), so loop -> registry -> task -> loop is a cycle the collector can
 * see and break. That is what makes a dropped loop collectable, and it is why
 * a loop that is never closed still reports its pending tasks and still closes
 * their coroutines: the collector finalises them.
 *
 * `lock` guards the two containers and is only ever held for pointer surgery:
 * no allocation, no Python, no task methods.
 *
 * The registry is deliberately not weak-referenceable. It has no Python-visible
 * identity: the only handle is the loop's own instance attribute, which owns
 * it, and nothing in the design needs to observe it separately. A weakref would
 * add a slot to every registry to support a lifetime question nothing asks.
 */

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
    uint64_t version;              /* bumped under lock on every change */
} LoopTaskSetObject;

typedef struct {
    PyObject_HEAD
    TaskObj *sw_task;
    PyObject *sw_arg;
} TaskStepMethWrapper;

#define Future_CheckExact(state, obj) Py_IS_TYPE(obj, state->FutureType)
#define Task_CheckExact(state, obj) Py_IS_TYPE(obj, state->TaskType)

#define Future_Check(state, obj)                        \
    (Future_CheckExact(state, obj)                      \
     || PyObject_TypeCheck(obj, state->FutureType))

#define Task_Check(state, obj)                          \
    (Task_CheckExact(state, obj)                        \
     || PyObject_TypeCheck(obj, state->TaskType))

// This macro is optimized to quickly return for native Future *or* Task
// objects by inlining fast "exact" checks to be called first.
#define TaskOrFuture_Check(state, obj)                  \
    (Task_CheckExact(state, obj)                        \
     || Future_CheckExact(state, obj)                   \
     || PyObject_TypeCheck(obj, state->FutureType)      \
     || PyObject_TypeCheck(obj, state->TaskType))

typedef struct _Py_AsyncioModuleDebugOffsets {
    struct _asyncio_task_object {
        uint64_t size;
        uint64_t task_name;
        uint64_t task_awaited_by;
        uint64_t task_is_task;
        uint64_t task_awaited_by_is_set;
        uint64_t task_coro;
    } asyncio_task_object;
    struct _asyncio_interpreter_state {
        uint64_t size;
        uint64_t asyncio_registries_head;
    } asyncio_interpreter_state;
    struct _asyncio_registry {
        uint64_t size;
        uint64_t node;
        uint64_t tasks;
        uint64_t ntasks;
        uint64_t owner_tid;
    } asyncio_registry;
    struct _asyncio_thread_state {
        uint64_t size;
        uint64_t asyncio_running_loop;
        uint64_t asyncio_running_task;
    } asyncio_thread_state;
} Py_AsyncioModuleDebugOffsets;

GENERATE_DEBUG_SECTION(AsyncioDebug, Py_AsyncioModuleDebugOffsets _Py_AsyncioDebug)
    = {.asyncio_task_object = {
           .size = sizeof(TaskObj),
           .task_name = offsetof(TaskObj, task_name),
           .task_awaited_by = offsetof(TaskObj, task_awaited_by),
           .task_is_task = offsetof(TaskObj, task_is_task),
           .task_awaited_by_is_set = offsetof(TaskObj, task_awaited_by_is_set),
           .task_coro = offsetof(TaskObj, task_coro),

       },
       .asyncio_interpreter_state = {
           .size = sizeof(PyInterpreterState),
           .asyncio_registries_head = offsetof(PyInterpreterState, asyncio_registries_head),
       },
       .asyncio_registry = {
           .size = sizeof(LoopTaskSetObject),
           .node = offsetof(LoopTaskSetObject, node),
           .tasks = offsetof(LoopTaskSetObject, tasks),
           .ntasks = offsetof(LoopTaskSetObject, ntasks),
           .owner_tid = offsetof(LoopTaskSetObject, owner_tid),
       },
       .asyncio_thread_state = {
           .size = sizeof(_PyThreadStateImpl),
           .asyncio_running_loop = offsetof(_PyThreadStateImpl, asyncio_running_loop),
           .asyncio_running_task = offsetof(_PyThreadStateImpl, asyncio_running_task),
       }};

/* State of the _asyncio module */
typedef struct {
    PyTypeObject *FutureIterType;
    PyTypeObject *TaskStepMethWrapper_Type;
    PyTypeObject *FutureType;
    PyTypeObject *TaskType;

    /* gh-91887: type of the per-loop task registry. */
    PyTypeObject *LoopTaskSetType;

    PyObject *asyncio_mod;
    PyObject *context_kwname;


    /* WeakSet containing scheduled 3rd party tasks which don't
       inherit from native asyncio.Task */
    PyObject *non_asyncio_tasks;

    /* Set containing all 3rd party eagerly executing tasks which don't
       inherit from native asyncio.Task */
    PyObject *non_asyncio_eager_tasks;

    /* An isinstance type cache for the 'is_coroutine()' function. */
    PyObject *iscoroutine_typecache;

    /* Imports from asyncio.events. */
    PyObject *asyncio_get_event_loop;

    /* Imports from asyncio.base_futures. */
    PyObject *asyncio_future_repr_func;

    /* Imports from asyncio.exceptions. */
    PyObject *asyncio_CancelledError;
    PyObject *asyncio_InvalidStateError;

    /* Imports from asyncio.base_tasks. */
    PyObject *asyncio_task_get_stack_func;
    PyObject *asyncio_task_print_stack_func;
    PyObject *asyncio_task_repr_func;

    /* Imports from asyncio.coroutines. */
    PyObject *asyncio_iscoroutine_func;

    /* Imports from traceback. */
    PyObject *traceback_extract_stack;

    /* Counter for autogenerated Task names */
    uint64_t task_name_counter;

    /* Pointer to the asyncio debug offset to avoid it to be optimized away
       by the compiler */
    void *debug_offsets;

} asyncio_state;

static inline asyncio_state *
get_asyncio_state(PyObject *mod)
{
    asyncio_state *state = _PyModule_GetState(mod);
    assert(state != NULL);
    return state;
}

static inline asyncio_state *
get_asyncio_state_by_cls(PyTypeObject *cls)
{
    asyncio_state *state = (asyncio_state *)_PyType_GetModuleState(cls);
    assert(state != NULL);
    return state;
}

static struct PyModuleDef _asynciomodule;

static inline asyncio_state *
get_asyncio_state_by_def(PyObject *self)
{
    PyTypeObject *tp = Py_TYPE(self);
    PyObject *mod = PyType_GetModuleByDef(tp, &_asynciomodule);
    assert(mod != NULL);
    return get_asyncio_state(mod);
}

#include "clinic/_asynciomodule.c.h"


/*[clinic input]
class _asyncio.Future "FutureObj *" "&Future_Type"
[clinic start generated code]*/
/*[clinic end generated code: output=da39a3ee5e6b4b0d input=00d3e4abca711e0f]*/


/* Get FutureIter from Future */
static PyObject * future_new_iter(PyObject *);

static PyObject *
task_step_handle_result_impl(asyncio_state *state, TaskObj *task, PyObject *result);
static void unregister_task(TaskObj *task, int from_dealloc);

static void
clear_task_coro(TaskObj *task)
{
    Py_CLEAR(task->task_coro);
}


static void
set_task_coro(TaskObj *task, PyObject *coro)
{
    assert(coro != NULL);
    Py_INCREF(coro);
    Py_XSETREF(task->task_coro, coro);
}


static int
_is_coroutine(asyncio_state *state, PyObject *coro)
{
    /* 'coro' is not a native coroutine, call asyncio.iscoroutine()
       to check if it's another coroutine flavour.

       Do this check after 'future_init()'; in case we need to raise
       an error, __del__ needs a properly initialized object.
    */
    PyObject *res = PyObject_CallOneArg(state->asyncio_iscoroutine_func, coro);
    if (res == NULL) {
        return -1;
    }

    int is_res_true = PyObject_IsTrue(res);
    Py_DECREF(res);
    if (is_res_true <= 0) {
        return is_res_true;
    }

    if (PySet_GET_SIZE(state->iscoroutine_typecache) < 100) {
        /* Just in case we don't want to cache more than 100
           positive types.  That shouldn't ever happen, unless
           someone stressing the system on purpose.
        */
        if (PySet_Add(state->iscoroutine_typecache, (PyObject*) Py_TYPE(coro))) {
            return -1;
        }
    }

    return 1;
}


static inline int
is_coroutine(asyncio_state *state, PyObject *coro)
{
    if (PyCoro_CheckExact(coro)) {
        return 1;
    }

    /* Check if `type(coro)` is in the cache.
       Caching makes is_coroutine() function almost as fast as
       PyCoro_CheckExact() for non-native coroutine-like objects
       (like coroutines compiled with Cython).

       asyncio.iscoroutine() has its own type caching mechanism.
       This cache allows us to avoid the cost of even calling
       a pure-Python function in 99.9% cases.
    */
    int has_it = PySet_Contains(
        state->iscoroutine_typecache, (PyObject*) Py_TYPE(coro));
    if (has_it == 0) {
        /* type(coro) is not in iscoroutine_typecache */
        return _is_coroutine(state, coro);
    }

    /* either an error has occurred or
       type(coro) is in iscoroutine_typecache
    */
    return has_it;
}


static PyObject *
get_future_loop(asyncio_state *state, PyObject *fut)
{
    /* Implementation of `asyncio.futures._get_loop` */

    PyObject *getloop;

    if (Future_CheckExact(state, fut) || Task_CheckExact(state, fut)) {
        PyObject *loop = ((FutureObj *)fut)->fut_loop;
        return Py_NewRef(loop);
    }

    if (PyObject_GetOptionalAttr(fut, &_Py_ID(get_loop), &getloop) < 0) {
        return NULL;
    }
    if (getloop != NULL) {
        PyObject *res = PyObject_CallNoArgs(getloop);
        Py_DECREF(getloop);
        return res;
    }

    return PyObject_GetAttr(fut, &_Py_ID(_loop));
}

static PyObject *
get_event_loop(asyncio_state *state)
{
    PyObject *loop;

    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    loop = Py_XNewRef(ts->asyncio_running_loop);

    if (loop != NULL) {
        return loop;
    }

    return PyObject_CallNoArgs(state->asyncio_get_event_loop);
}


static int
call_soon(asyncio_state *state, PyObject *loop, PyObject *func, PyObject *arg,
          PyObject *ctx)
{
    PyObject *handle;

    if (ctx == NULL) {
        PyObject *stack[] = {loop, func, arg};
        size_t nargsf = 3 | PY_VECTORCALL_ARGUMENTS_OFFSET;
        handle = PyObject_VectorcallMethod(&_Py_ID(call_soon), stack, nargsf, NULL);
    }
    else {
        /* All refs in 'stack' are borrowed. */
        PyObject *stack[4];
        size_t nargs = 2;
        stack[0] = loop;
        stack[1] = func;
        if (arg != NULL) {
            stack[2] = arg;
            nargs++;
        }
        stack[nargs] = (PyObject *)ctx;
        size_t nargsf = nargs | PY_VECTORCALL_ARGUMENTS_OFFSET;
        handle = PyObject_VectorcallMethod(&_Py_ID(call_soon), stack, nargsf,
                                           state->context_kwname);
    }

    if (handle == NULL) {
        return -1;
    }
    Py_DECREF(handle);
    return 0;
}


static inline int
future_is_alive(FutureObj *fut)
{
    return fut->fut_loop != NULL;
}


static inline int
future_ensure_alive(FutureObj *fut)
{
    if (!future_is_alive(fut)) {
        PyErr_SetString(PyExc_RuntimeError,
                        "Future object is not initialized.");
        return -1;
    }
    return 0;
}


#define ENSURE_FUTURE_ALIVE(state, fut)                             \
    do {                                                            \
        assert(Future_Check(state, fut) || Task_Check(state, fut)); \
        (void)state;                                                \
        if (future_ensure_alive((FutureObj*)fut)) {                 \
            return NULL;                                            \
        }                                                           \
    } while(0);


static int
future_schedule_callbacks(asyncio_state *state, FutureObj *fut)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    assert(fut->fut_state != STATE_PENDING);

    if (Task_Check(state, fut)) {
        // remove task from linked-list of tasks
        // as it is finished now
        TaskObj *task = (TaskObj *)fut;
        unregister_task(task, 0);
    }

    if (fut->fut_callback0 != NULL) {
        /* There's a 1st callback */

        // Beware: An evil call_soon could alter fut_callback0 or fut_context0.
        // Since we are anyway clearing them after the call, whether call_soon
        // succeeds or not, the idea is to transfer ownership so that external
        // code is not able to alter them during the call.
        PyObject *fut_callback0 = fut->fut_callback0;
        fut->fut_callback0 = NULL;
        PyObject *fut_context0 = fut->fut_context0;
        fut->fut_context0 = NULL;

        int ret = call_soon(state, fut->fut_loop, fut_callback0,
                            (PyObject *)fut, fut_context0);
        Py_CLEAR(fut_callback0);
        Py_CLEAR(fut_context0);
        if (ret) {
            /* If an error occurs in pure-Python implementation,
               all callbacks are cleared. */
            Py_CLEAR(fut->fut_callbacks);
            return ret;
        }

        /* we called the first callback, now try calling
           callbacks from the 'fut_callbacks' list. */
    }

    if (fut->fut_callbacks == NULL) {
        /* No more callbacks, return. */
        return 0;
    }

    // Beware: An evil call_soon could change fut->fut_callbacks.
    // The idea is to transfer the ownership of the callbacks list
    // so that external code is not able to mutate the list during
    // the iteration.
    PyObject *callbacks = fut->fut_callbacks;
    fut->fut_callbacks = NULL;
    Py_ssize_t n = PyList_GET_SIZE(callbacks);
    for (Py_ssize_t i = 0; i < n; i++) {
        assert(PyList_GET_SIZE(callbacks) == n);
        PyObject *cb_tup = PyList_GET_ITEM(callbacks, i);
        PyObject *cb = PyTuple_GET_ITEM(cb_tup, 0);
        PyObject *ctx = PyTuple_GET_ITEM(cb_tup, 1);

        if (call_soon(state, fut->fut_loop, cb, (PyObject *)fut, ctx)) {
            Py_DECREF(callbacks);
            return -1;
        }
    }
    Py_DECREF(callbacks);
    return 0;
}


static int
future_init(FutureObj *fut, PyObject *loop)
{
    if (fut->fut_loop != NULL) {
        PyErr_Format(PyExc_RuntimeError, "%T object is already initialized", fut);
        return -1;
    }

    PyObject *res;
    int is_true;
    fut->fut_state = STATE_PENDING;
    fut->fut_log_tb = 0;
    fut->fut_blocking = 0;
    fut->fut_awaited_by_is_set = 0;
    fut->fut_is_task = 0;

    if (loop == Py_None) {
        asyncio_state *state = get_asyncio_state_by_def((PyObject *)fut);
        loop = get_event_loop(state);
        if (loop == NULL) {
            return -1;
        }
    }
    else {
        Py_INCREF(loop);
    }
    fut->fut_loop = loop;

    res = PyObject_CallMethodNoArgs(fut->fut_loop, &_Py_ID(get_debug));
    if (res == NULL) {
        return -1;
    }
    is_true = PyObject_IsTrue(res);
    Py_DECREF(res);
    if (is_true < 0) {
        return -1;
    }
    if (is_true && !_Py_IsInterpreterFinalizing(_PyInterpreterState_GET())) {
        /* Only try to capture the traceback if the interpreter is not being
           finalized.  The original motivation to add a `Py_IsFinalizing()`
           call was to prevent SIGSEGV when a Future is created in a __del__
           method, which is called during the interpreter shutdown and the
           traceback module is already unloaded.
        */
        asyncio_state *state = get_asyncio_state_by_def((PyObject *)fut);
        fut->fut_source_tb = PyObject_CallNoArgs(state->traceback_extract_stack);
        if (fut->fut_source_tb == NULL) {
            return -1;
        }
    }

    return 0;
}

static int
future_awaited_by_add(asyncio_state *state, FutureObj *fut, PyObject *thing)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);
    // We only want to support native asyncio Futures.
    // For further insight see the comment in the Python
    // implementation of "future_add_to_awaited_by()".
    assert(TaskOrFuture_Check(state, fut));
    assert(TaskOrFuture_Check(state, thing));

    /* Most futures/task are only awaited by one entity, so we want
       to avoid always creating a set for `fut_awaited_by`.
    */
    if (fut->fut_awaited_by == NULL) {
        assert(!fut->fut_awaited_by_is_set);
        Py_INCREF(thing);
        fut->fut_awaited_by = thing;
        return 0;
    }

    if (fut->fut_awaited_by_is_set) {
        assert(PySet_CheckExact(fut->fut_awaited_by));
        return PySet_Add(fut->fut_awaited_by, thing);
    }

    PyObject *set = PySet_New(NULL);
    if (set == NULL) {
        return -1;
    }
    if (PySet_Add(set, thing)) {
        Py_DECREF(set);
        return -1;
    }
    if (PySet_Add(set, fut->fut_awaited_by)) {
        Py_DECREF(set);
        return -1;
    }
    Py_SETREF(fut->fut_awaited_by, set);
    fut->fut_awaited_by_is_set = 1;
    return 0;
}

static int
future_awaited_by_discard(asyncio_state *state, FutureObj *fut, PyObject *thing)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);
    // We only want to support native asyncio Futures.
    // For further insight see the comment in the Python
    // implementation of "future_add_to_awaited_by()".
    assert(TaskOrFuture_Check(state, fut));
    assert(TaskOrFuture_Check(state, thing));

    /* Following the semantics of 'set.discard()' here in not
       raising an error if `thing` isn't in the `awaited_by` "set".
    */
    if (fut->fut_awaited_by == NULL) {
        return 0;
    }
    if (fut->fut_awaited_by == thing) {
        Py_CLEAR(fut->fut_awaited_by);
        return 0;
    }
    if (fut->fut_awaited_by_is_set) {
        assert(PySet_CheckExact(fut->fut_awaited_by));
        int err = PySet_Discard(fut->fut_awaited_by, thing);
        if (err < 0) {
            return -1;
        } else {
            return 0;
        }
    }
    return 0;
}


static PyObject *
future_set_result(asyncio_state *state, FutureObj *fut, PyObject *res)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    if (future_ensure_alive(fut)) {
        return NULL;
    }

    if (fut->fut_state != STATE_PENDING) {
        PyErr_SetString(state->asyncio_InvalidStateError, "invalid state");
        return NULL;
    }

    assert(!fut->fut_result);
    fut->fut_result = Py_NewRef(res);
    fut->fut_state = STATE_FINISHED;

    if (future_schedule_callbacks(state, fut) == -1) {
        return NULL;
    }
    Py_RETURN_NONE;
}

static PyObject *
future_set_exception(asyncio_state *state, FutureObj *fut, PyObject *exc)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    PyObject *exc_val = NULL;

    if (fut->fut_state != STATE_PENDING) {
        PyErr_SetString(state->asyncio_InvalidStateError, "invalid state");
        return NULL;
    }

    if (PyExceptionClass_Check(exc)) {
        exc_val = PyObject_CallNoArgs(exc);
        if (exc_val == NULL) {
            return NULL;
        }
        if (fut->fut_state != STATE_PENDING) {
            Py_DECREF(exc_val);
            PyErr_SetString(state->asyncio_InvalidStateError, "invalid state");
            return NULL;
        }
    }
    else {
        exc_val = Py_NewRef(exc);
    }
    if (!PyExceptionInstance_Check(exc_val)) {
        Py_DECREF(exc_val);
        PyErr_SetString(PyExc_TypeError, "invalid exception object");
        return NULL;
    }
    if (PyErr_GivenExceptionMatches(exc_val, PyExc_StopIteration)) {
        const char *msg = "StopIteration interacts badly with "
                          "generators and cannot be raised into a "
                          "Future";
        PyObject *message = PyUnicode_FromString(msg);
        if (message == NULL) {
            Py_DECREF(exc_val);
            return NULL;
        }
        PyObject *err = PyObject_CallOneArg(PyExc_RuntimeError, message);
        Py_DECREF(message);
        if (err == NULL) {
            Py_DECREF(exc_val);
            return NULL;
        }
        assert(PyExceptionInstance_Check(err));

        PyException_SetCause(err, Py_NewRef(exc_val));
        PyException_SetContext(err, Py_NewRef(exc_val));
        Py_DECREF(exc_val);
        exc_val = err;
    }

    assert(!fut->fut_exception);
    assert(!fut->fut_exception_tb);
    fut->fut_exception = exc_val;
    fut->fut_exception_tb = PyException_GetTraceback(exc_val);
    fut->fut_state = STATE_FINISHED;

    if (future_schedule_callbacks(state, fut) == -1) {
        return NULL;
    }

    fut->fut_log_tb = 1;
    Py_RETURN_NONE;
}

static PyObject *
create_cancelled_error(asyncio_state *state, FutureObj *fut)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    PyObject *exc;
    if (fut->fut_cancelled_exc != NULL) {
        /* transfer ownership */
        exc = fut->fut_cancelled_exc;
        fut->fut_cancelled_exc = NULL;
        return exc;
    }
    PyObject *msg = fut->fut_cancel_msg;
    if (msg == NULL || msg == Py_None) {
        exc = PyObject_CallNoArgs(state->asyncio_CancelledError);
    } else {
        exc = PyObject_CallOneArg(state->asyncio_CancelledError, msg);
    }
    return exc;
}

static void
future_set_cancelled_error(asyncio_state *state, FutureObj *fut)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    PyObject *exc = create_cancelled_error(state, fut);
    if (exc == NULL) {
        return;
    }
    PyErr_SetObject(state->asyncio_CancelledError, exc);
    Py_DECREF(exc);
}

static int
future_get_result(asyncio_state *state, FutureObj *fut, PyObject **result)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    if (fut->fut_state == STATE_CANCELLED) {
        future_set_cancelled_error(state, fut);
        return -1;
    }

    if (fut->fut_state != STATE_FINISHED) {
        PyErr_SetString(state->asyncio_InvalidStateError,
                        "Result is not set.");
        return -1;
    }

    fut->fut_log_tb = 0;
    if (fut->fut_exception != NULL) {
        PyObject *tb = fut->fut_exception_tb;
        if (tb == NULL) {
            tb = Py_None;
        }
        if (PyException_SetTraceback(fut->fut_exception, tb) < 0) {
            return -1;
        }
        *result = Py_NewRef(fut->fut_exception);
        return 1;
    }

    *result = Py_NewRef(fut->fut_result);
    return 0;
}

static PyObject *
future_add_done_callback(asyncio_state *state, FutureObj *fut, PyObject *arg,
                         PyObject *ctx)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    if (!future_is_alive(fut)) {
        PyErr_SetString(PyExc_RuntimeError, "uninitialized Future object");
        return NULL;
    }

    if (fut->fut_state != STATE_PENDING) {
        /* The future is done/cancelled, so schedule the callback
           right away. */
        if (call_soon(state, fut->fut_loop, arg, (PyObject*) fut, ctx)) {
            return NULL;
        }
    }
    else {
        /* The future is pending, add a callback.

           Callbacks in the future object are stored as follows:

              callback0 -- a pointer to the first callback
              callbacks -- a list of 2nd, 3rd, ... callbacks

           Invariants:

            * callbacks != NULL:
                There are some callbacks in the list.  Just
                add the new callback to it.

            * callbacks == NULL and callback0 == NULL:
                This is the first callback.  Set it to callback0.

            * callbacks == NULL and callback0 != NULL:
                This is a second callback.  Initialize callbacks
                with a new list and add the new callback to it.
        */

        if (fut->fut_callbacks == NULL && fut->fut_callback0 == NULL) {
            fut->fut_callback0 = Py_NewRef(arg);
            fut->fut_context0 = Py_NewRef(ctx);
        }
        else {
            PyObject *tup = _PyTuple_FromPair(arg, (PyObject *)ctx);
            if (tup == NULL) {
                return NULL;
            }

            if (fut->fut_callbacks != NULL) {
                int err = PyList_Append(fut->fut_callbacks, tup);
                if (err) {
                    Py_DECREF(tup);
                    return NULL;
                }
                Py_DECREF(tup);
            }
            else {
                fut->fut_callbacks = PyList_New(1);
                if (fut->fut_callbacks == NULL) {
                    Py_DECREF(tup);
                    return NULL;
                }

                PyList_SET_ITEM(fut->fut_callbacks, 0, tup);  /* borrow */
            }
        }
    }

    Py_RETURN_NONE;
}

static PyObject *
future_cancel(asyncio_state *state, FutureObj *fut, PyObject *msg)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    fut->fut_log_tb = 0;

    if (fut->fut_state != STATE_PENDING) {
        Py_RETURN_FALSE;
    }
    fut->fut_state = STATE_CANCELLED;

    Py_XINCREF(msg);
    Py_XSETREF(fut->fut_cancel_msg, msg);

    if (future_schedule_callbacks(state, fut) == -1) {
        return NULL;
    }

    Py_RETURN_TRUE;
}

/*[clinic input]
@vectorcall
_asyncio.Future.__init__

    *
    loop: object = None

This class is *almost* compatible with concurrent.futures.Future.

    Differences:

    - result() and exception() do not take a timeout argument and
      raise an exception when the future isn't done yet.

    - Callbacks registered with add_done_callback() are always called
      via the event loop's call_soon_threadsafe().

    - This class is not compatible with the wait() and as_completed()
      methods in the concurrent.futures package.
[clinic start generated code]*/

static int
_asyncio_Future___init___impl(FutureObj *self, PyObject *loop)
/*[clinic end generated code: output=9ed75799eaccb5d6 input=28ff6d3b6c3aa828]*/

{
    return future_init(self, loop);
}

static int
FutureObj_clear(PyObject *op)
{
    FutureObj *fut = (FutureObj*)op;
    Py_CLEAR(fut->fut_loop);
    Py_CLEAR(fut->fut_callback0);
    Py_CLEAR(fut->fut_context0);
    Py_CLEAR(fut->fut_callbacks);
    Py_CLEAR(fut->fut_result);
    Py_CLEAR(fut->fut_exception);
    Py_CLEAR(fut->fut_exception_tb);
    Py_CLEAR(fut->fut_source_tb);
    Py_CLEAR(fut->fut_cancel_msg);
    Py_CLEAR(fut->fut_cancelled_exc);
    Py_CLEAR(fut->fut_awaited_by);
    fut->fut_awaited_by_is_set = 0;
    PyObject_ClearManagedDict((PyObject *)fut);
    return 0;
}

static int
FutureObj_traverse(PyObject *op, visitproc visit, void *arg)
{
    FutureObj *fut = (FutureObj*)op;
    Py_VISIT(Py_TYPE(fut));
    Py_VISIT(fut->fut_loop);
    Py_VISIT(fut->fut_callback0);
    Py_VISIT(fut->fut_context0);
    Py_VISIT(fut->fut_callbacks);
    Py_VISIT(fut->fut_result);
    Py_VISIT(fut->fut_exception);
    Py_VISIT(fut->fut_exception_tb);
    Py_VISIT(fut->fut_source_tb);
    Py_VISIT(fut->fut_cancel_msg);
    Py_VISIT(fut->fut_cancelled_exc);
    Py_VISIT(fut->fut_awaited_by);
    return PyObject_VisitManagedDict((PyObject *)fut, visit, arg);
}

/*[clinic input]
@critical_section
_asyncio.Future.result

Return the result this future represents.

If the future has been cancelled, raises CancelledError.  If the
future's result isn't yet available, raises InvalidStateError.  If
the future is done and has an exception set, this exception is
raised.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_result_impl(FutureObj *self)
/*[clinic end generated code: output=f35f940936a4b1e5 input=ee20e126776cbb04]*/
{
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)self);
    PyObject *result;

    if (!future_is_alive(self)) {
        PyErr_SetString(state->asyncio_InvalidStateError,
                        "Future object is not initialized.");
        return NULL;
    }

    int res = future_get_result(state, self, &result);

    if (res == -1) {
        return NULL;
    }

    if (res == 0) {
        return result;
    }

    assert(res == 1);

    PyErr_SetObject(PyExceptionInstance_Class(result), result);
    Py_DECREF(result);
    return NULL;
}

/*[clinic input]
@critical_section
_asyncio.Future.exception

    cls: defining_class
    /

Return the exception that was set on this future.

The exception (or None if no exception was set) is returned only if
the future is done.  If the future has been cancelled, raises
CancelledError.  If the future isn't done yet, raises
InvalidStateError.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_exception_impl(FutureObj *self, PyTypeObject *cls)
/*[clinic end generated code: output=ce75576b187c905b input=647d1fd1fc403301]*/
{
    if (!future_is_alive(self)) {
        asyncio_state *state = get_asyncio_state_by_cls(cls);
        PyErr_SetString(state->asyncio_InvalidStateError,
                        "Future object is not initialized.");
        return NULL;
    }

    if (self->fut_state == STATE_CANCELLED) {
        asyncio_state *state = get_asyncio_state_by_cls(cls);
        future_set_cancelled_error(state, self);
        return NULL;
    }

    if (self->fut_state != STATE_FINISHED) {
        asyncio_state *state = get_asyncio_state_by_cls(cls);
        PyErr_SetString(state->asyncio_InvalidStateError,
                        "Exception is not set.");
        return NULL;
    }

    if (self->fut_exception != NULL) {
        self->fut_log_tb = 0;
        return Py_NewRef(self->fut_exception);
    }

    Py_RETURN_NONE;
}

/*[clinic input]
@critical_section
_asyncio.Future.set_result

    cls: defining_class
    result: object
    /

Mark the future done and set its result.

If the future is already done when this method is called, raises
InvalidStateError.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_set_result_impl(FutureObj *self, PyTypeObject *cls,
                                PyObject *result)
/*[clinic end generated code: output=99afbbe78f99c32d input=4069306f03a3b6ee]*/
{
    asyncio_state *state = get_asyncio_state_by_cls(cls);
    ENSURE_FUTURE_ALIVE(state, self)
    return future_set_result(state, self, result);
}

/*[clinic input]
@critical_section
_asyncio.Future.set_exception

    cls: defining_class
    exception: object
    /

Mark the future done and set an exception.

If the future is already done when this method is called, raises
InvalidStateError.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_set_exception_impl(FutureObj *self, PyTypeObject *cls,
                                   PyObject *exception)
/*[clinic end generated code: output=0a5e8b5a52f058d6 input=b6eab43a389bc966]*/
{
    asyncio_state *state = get_asyncio_state_by_cls(cls);
    ENSURE_FUTURE_ALIVE(state, self)
    return future_set_exception(state, self, exception);
}

/*[clinic input]
@critical_section
_asyncio.Future.add_done_callback

    cls: defining_class
    fn: object
    /
    *
    context: object = NULL

Add a callback to be run when the future becomes done.

The callback is called with a single argument - the future object.
If the future is already done when this is called, the callback is
scheduled with call_soon.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_add_done_callback_impl(FutureObj *self, PyTypeObject *cls,
                                       PyObject *fn, PyObject *context)
/*[clinic end generated code: output=922e9a4cbd601167 input=f4f6adb074cd3e0f]*/
{
    asyncio_state *state = get_asyncio_state_by_cls(cls);
    if (context == NULL) {
        context = PyContext_CopyCurrent();
        if (context == NULL) {
            return NULL;
        }
        PyObject *res = future_add_done_callback(state, self, fn, context);
        Py_DECREF(context);
        return res;
    }
    return future_add_done_callback(state, self, fn, context);
}

/*[clinic input]
@critical_section
_asyncio.Future.remove_done_callback

    cls: defining_class
    fn: object
    /

Remove all instances of a callback from the "call when done" list.

Returns the number of callbacks removed.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_remove_done_callback_impl(FutureObj *self, PyTypeObject *cls,
                                          PyObject *fn)
/*[clinic end generated code: output=2da35ccabfe41b98 input=3afbc9f6a673091b]*/
{
    PyObject *newlist;
    Py_ssize_t len, i, j=0;
    Py_ssize_t cleared_callback0 = 0;

    asyncio_state *state = get_asyncio_state_by_cls(cls);
    ENSURE_FUTURE_ALIVE(state, self)

    if (self->fut_callback0 != NULL) {
        // Beware: An evil PyObject_RichCompareBool could free fut_callback0
        // before a recursive call is made with that same arg. For details, see
        // https://github.com/python/cpython/pull/125967#discussion_r1816593340.
        PyObject *fut_callback0 = Py_NewRef(self->fut_callback0);
        int cmp = PyObject_RichCompareBool(fut_callback0, fn, Py_EQ);
        Py_DECREF(fut_callback0);
        if (cmp == -1) {
            return NULL;
        }
        if (cmp == 1) {
            /* callback0 == fn */
            Py_CLEAR(self->fut_callback0);
            Py_CLEAR(self->fut_context0);
            cleared_callback0 = 1;
        }
    }

    if (self->fut_callbacks == NULL) {
        return PyLong_FromSsize_t(cleared_callback0);
    }

    len = PyList_GET_SIZE(self->fut_callbacks);
    if (len == 0) {
        Py_CLEAR(self->fut_callbacks);
        return PyLong_FromSsize_t(cleared_callback0);
    }

    if (len == 1) {
        PyObject *cb_tup = PyList_GET_ITEM(self->fut_callbacks, 0);
        Py_INCREF(cb_tup);
        int cmp = PyObject_RichCompareBool(
            PyTuple_GET_ITEM(cb_tup, 0), fn, Py_EQ);
        Py_DECREF(cb_tup);
        if (cmp == -1) {
            return NULL;
        }
        if (cmp == 1) {
            /* callbacks[0] == fn */
            Py_CLEAR(self->fut_callbacks);
            return PyLong_FromSsize_t(1 + cleared_callback0);
        }
        /* callbacks[0] != fn and len(callbacks) == 1 */
        return PyLong_FromSsize_t(cleared_callback0);
    }

    newlist = PyList_New(len);
    if (newlist == NULL) {
        return NULL;
    }

    // Beware: PyObject_RichCompareBool below may change fut_callbacks.
    // See GH-97592.
    for (i = 0;
         self->fut_callbacks != NULL && i < PyList_GET_SIZE(self->fut_callbacks);
         i++) {
        int ret;
        PyObject *item = PyList_GET_ITEM(self->fut_callbacks, i);
        Py_INCREF(item);
        ret = PyObject_RichCompareBool(PyTuple_GET_ITEM(item, 0), fn, Py_EQ);
        if (ret == 0) {
            if (j < len) {
                PyList_SET_ITEM(newlist, j, item);
                j++;
                continue;
            }
            ret = PyList_Append(newlist, item);
        }
        Py_DECREF(item);
        if (ret < 0) {
            goto fail;
        }
    }

    // Note: fut_callbacks may have been cleared.
    if (j == 0 || self->fut_callbacks == NULL) {
        Py_CLEAR(self->fut_callbacks);
        Py_DECREF(newlist);
        return PyLong_FromSsize_t(len + cleared_callback0);
    }

    if (j < len) {
        Py_SET_SIZE(newlist, j);
    }
    j = PyList_GET_SIZE(newlist);
    len = PyList_GET_SIZE(self->fut_callbacks);
    if (j != len) {
        if (PyList_SetSlice(self->fut_callbacks, 0, len, newlist) < 0) {
            goto fail;
        }
    }
    Py_DECREF(newlist);
    return PyLong_FromSsize_t(len - j + cleared_callback0);

fail:
    Py_DECREF(newlist);
    return NULL;
}

/*[clinic input]
@critical_section
_asyncio.Future.cancel

    cls: defining_class
    /
    msg: object = None

Cancel the future and schedule callbacks.

If the future is already done or cancelled, return False.
Otherwise, change the future's state to cancelled, schedule the
callbacks and return True.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_cancel_impl(FutureObj *self, PyTypeObject *cls,
                            PyObject *msg)
/*[clinic end generated code: output=074956f35904b034 input=0c9157547a964c4c]*/
{
    asyncio_state *state = get_asyncio_state_by_cls(cls);
    ENSURE_FUTURE_ALIVE(state, self)
    return future_cancel(state, self, msg);
}

/*[clinic input]
@critical_section
_asyncio.Future.cancelled

Return True if the future was cancelled.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_cancelled_impl(FutureObj *self)
/*[clinic end generated code: output=145197ced586357d input=9b8644819a675416]*/
{
    if (future_is_alive(self) && self->fut_state == STATE_CANCELLED) {
        Py_RETURN_TRUE;
    }
    else {
        Py_RETURN_FALSE;
    }
}

/*[clinic input]
@critical_section
_asyncio.Future.done

Return True if the future is done.

Done means either that a result / exception are available, or that
the future was cancelled.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_done_impl(FutureObj *self)
/*[clinic end generated code: output=244c5ac351145096 input=acf2c2347f3c01d8]*/
{
    if (!future_is_alive(self) || self->fut_state == STATE_PENDING) {
        Py_RETURN_FALSE;
    }
    else {
        Py_RETURN_TRUE;
    }
}

/*[clinic input]
@critical_section
_asyncio.Future.get_loop

    cls: defining_class
    /

Return the event loop the Future is bound to.
[clinic start generated code]*/

static PyObject *
_asyncio_Future_get_loop_impl(FutureObj *self, PyTypeObject *cls)
/*[clinic end generated code: output=f50ea6c374d9ee97 input=f3ce629bfd9f45c1]*/
{
    asyncio_state *state = get_asyncio_state_by_cls(cls);
    ENSURE_FUTURE_ALIVE(state, self)
    return Py_NewRef(self->fut_loop);
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._asyncio_awaited_by
[clinic start generated code]*/

static PyObject *
_asyncio_Future__asyncio_awaited_by_get_impl(FutureObj *self)
/*[clinic end generated code: output=932af76d385d2e2a input=64c1783df2d44d2b]*/
{
    /* Implementation of a Python getter. */
    if (self->fut_awaited_by == NULL) {
        Py_RETURN_NONE;
    }
    if (self->fut_awaited_by_is_set) {
        /* Already a set, just wrap it into a frozen set and return. */
        assert(PySet_CheckExact(self->fut_awaited_by));
        return PyFrozenSet_New(self->fut_awaited_by);
    }

    PyObject *set = PyFrozenSet_New(NULL);
    if (set == NULL) {
        return NULL;
    }
    if (PySet_Add(set, self->fut_awaited_by)) {
        Py_DECREF(set);
        return NULL;
    }
    return set;
}


/*[clinic input]
@critical_section
@getter
_asyncio.Future._asyncio_future_blocking -> bool
[clinic start generated code]*/

static int
_asyncio_Future__asyncio_future_blocking_get_impl(FutureObj *self)
/*[clinic end generated code: output=32944de3df031979 input=2a51a0cf31a96826]*/
{
    return future_is_alive(self) && self->fut_blocking;
}

/*[clinic input]
@critical_section
@setter
_asyncio.Future._asyncio_future_blocking
    value: bool
[clinic start generated code]*/

static int
_asyncio_Future__asyncio_future_blocking_set_impl(FutureObj *self, int value)
/*[clinic end generated code: output=be2d5cb1cad6dd30 input=81780cb7b89f28e1]*/
{
    if (future_ensure_alive(self)) {
        return -1;
    }
    self->fut_blocking = value;
    return 0;
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._log_traceback -> bool
[clinic start generated code]*/

static int
_asyncio_Future__log_traceback_get_impl(FutureObj *self)
/*[clinic end generated code: output=ba1356634182ac25 input=50f4db8eca9d1fb4]*/
{
    if (future_ensure_alive(self)) {
        return -1;
    }
    return self->fut_log_tb;
}

/*[clinic input]
@critical_section
@setter
_asyncio.Future._log_traceback
    value: bool
[clinic start generated code]*/

static int
_asyncio_Future__log_traceback_set_impl(FutureObj *self, int value)
/*[clinic end generated code: output=ad84ae67ef80e3ad input=30c0f841c945c73f]*/
{
    if (value) {
        PyErr_SetString(PyExc_ValueError,
                        "_log_traceback can only be set to False");
        return -1;
    }
    self->fut_log_tb = value;
    return 0;
}
/*[clinic input]
@critical_section
@getter
_asyncio.Future._loop
[clinic start generated code]*/

static PyObject *
_asyncio_Future__loop_get_impl(FutureObj *self)
/*[clinic end generated code: output=5ba31563eecfeedf input=0337130bc5781670]*/
{
    if (!future_is_alive(self)) {
        Py_RETURN_NONE;
    }
    return Py_NewRef(self->fut_loop);
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._callbacks
[clinic start generated code]*/

static PyObject *
_asyncio_Future__callbacks_get_impl(FutureObj *self)
/*[clinic end generated code: output=b40d360505fcc583 input=7a466649530c01bb]*/
{
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)self);
    ENSURE_FUTURE_ALIVE(state, self)

    Py_ssize_t len = 0;
    if (self->fut_callback0 != NULL) {
        len++;
    }
    if (self->fut_callbacks != NULL) {
        len += PyList_GET_SIZE(self->fut_callbacks);
    }

    if (len == 0) {
        Py_RETURN_NONE;
    }

    PyObject *callbacks = PyList_New(len);
    if (callbacks == NULL) {
        return NULL;
    }

    Py_ssize_t i = 0;
    if (self->fut_callback0 != NULL) {
        assert(self->fut_context0 != NULL);
        PyObject *tup0 = _PyTuple_FromPair(self->fut_callback0, self->fut_context0);
        if (tup0 == NULL) {
            Py_DECREF(callbacks);
            return NULL;
        }
        PyList_SET_ITEM(callbacks, i, tup0);
        i++;
    }

    if (self->fut_callbacks != NULL) {
        for (Py_ssize_t j = 0; j < PyList_GET_SIZE(self->fut_callbacks); j++) {
            PyObject *cb = PyList_GET_ITEM(self->fut_callbacks, j);
            Py_INCREF(cb);
            PyList_SET_ITEM(callbacks, i, cb);
            i++;
        }
    }

    return callbacks;
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._result
[clinic start generated code]*/

static PyObject *
_asyncio_Future__result_get_impl(FutureObj *self)
/*[clinic end generated code: output=6877e8ce97333873 input=624f8e28e67f2636]*/

{
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)self);
    ENSURE_FUTURE_ALIVE(state, self)
    if (self->fut_result == NULL) {
        Py_RETURN_NONE;
    }
    return Py_NewRef(self->fut_result);
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._exception
[clinic start generated code]*/

static PyObject *
_asyncio_Future__exception_get_impl(FutureObj *self)
/*[clinic end generated code: output=32f2c93b9e021a9b input=1828a1fcac929710]*/
{
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)self);
    ENSURE_FUTURE_ALIVE(state, self)
    if (self->fut_exception == NULL) {
        Py_RETURN_NONE;
    }
    return Py_NewRef(self->fut_exception);
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._source_traceback
[clinic start generated code]*/

static PyObject *
_asyncio_Future__source_traceback_get_impl(FutureObj *self)
/*[clinic end generated code: output=d4f12b09af22f61b input=3c831fbde5da90d0]*/
{
    if (!future_is_alive(self) || self->fut_source_tb == NULL) {
        Py_RETURN_NONE;
    }
    return Py_NewRef(self->fut_source_tb);
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._cancel_message
[clinic start generated code]*/

static PyObject *
_asyncio_Future__cancel_message_get_impl(FutureObj *self)
/*[clinic end generated code: output=52ef6444f92cedac input=54c12c67082e4eea]*/
{
    if (self->fut_cancel_msg == NULL) {
        Py_RETURN_NONE;
    }
    return Py_NewRef(self->fut_cancel_msg);
}

/*[clinic input]
@critical_section
@setter
_asyncio.Future._cancel_message
[clinic start generated code]*/

static int
_asyncio_Future__cancel_message_set_impl(FutureObj *self, PyObject *value)
/*[clinic end generated code: output=0854b2f77bff2209 input=f461d17f2d891fad]*/
{
    Py_INCREF(value);
    Py_XSETREF(self->fut_cancel_msg, value);
    return 0;
}

/*[clinic input]
@critical_section
@getter
_asyncio.Future._state
[clinic start generated code]*/

static PyObject *
_asyncio_Future__state_get_impl(FutureObj *self)
/*[clinic end generated code: output=622f560a3fa69c63 input=7c5ad023a93423ff]*/
{
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)self);
    PyObject *ret = NULL;

    ENSURE_FUTURE_ALIVE(state, self)

    switch (self->fut_state) {
    case STATE_PENDING:
        ret = &_Py_ID(PENDING);
        break;
    case STATE_CANCELLED:
        ret = &_Py_ID(CANCELLED);
        break;
    case STATE_FINISHED:
        ret = &_Py_ID(FINISHED);
        break;
    default:
        assert (0);
    }
    assert(_Py_IsImmortal(ret));
    return ret;
}

static PyObject *
FutureObj_repr(PyObject *op)
{
    FutureObj *fut = (FutureObj*)op;
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)fut);
    ENSURE_FUTURE_ALIVE(state, fut)
    return PyObject_CallOneArg(state->asyncio_future_repr_func, (PyObject *)fut);
}

/*[clinic input]
@critical_section
_asyncio.Future._make_cancelled_error

Create the CancelledError to raise if the Future is cancelled.

This should only be called once when handling a cancellation since
it erases the context exception value.
[clinic start generated code]*/

static PyObject *
_asyncio_Future__make_cancelled_error_impl(FutureObj *self)
/*[clinic end generated code: output=a5df276f6c1213de input=ccb90df8c3c18bcd]*/
{
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)self);
    return create_cancelled_error(state, self);
}

static void
FutureObj_finalize(PyObject *op)
{
    FutureObj *fut = (FutureObj*)op;
    PyObject *context;
    PyObject *message = NULL;
    PyObject *func;

    if (!fut->fut_log_tb) {
        return;
    }
    assert(fut->fut_exception != NULL);
    fut->fut_log_tb = 0;

    /* Save the current exception, if any. */
    PyObject *exc = PyErr_GetRaisedException();

    context = PyDict_New();
    if (context == NULL) {
        goto finally;
    }

    message = PyUnicode_FromFormat(
        "%s exception was never retrieved", _PyType_Name(Py_TYPE(fut)));
    if (message == NULL) {
        goto finally;
    }

    if (PyDict_SetItem(context, &_Py_ID(message), message) < 0 ||
        PyDict_SetItem(context, &_Py_ID(exception), fut->fut_exception) < 0 ||
        PyDict_SetItem(context, &_Py_ID(future), (PyObject*)fut) < 0) {
        goto finally;
    }
    if (fut->fut_source_tb != NULL) {
        if (PyDict_SetItem(context, &_Py_ID(source_traceback),
                              fut->fut_source_tb) < 0) {
            goto finally;
        }
    }

    func = PyObject_GetAttr(fut->fut_loop, &_Py_ID(call_exception_handler));
    if (func != NULL) {
        PyObject *res = PyObject_CallOneArg(func, context);
        if (res == NULL) {
            PyErr_FormatUnraisable("Exception ignored while calling asyncio "
                                   "function %R", func);
        }
        else {
            Py_DECREF(res);
        }
        Py_DECREF(func);
    }

finally:
    Py_XDECREF(context);
    Py_XDECREF(message);

    /* Restore the saved exception. */
    PyErr_SetRaisedException(exc);
}

static PyMethodDef FutureType_methods[] = {
    _ASYNCIO_FUTURE_RESULT_METHODDEF
    _ASYNCIO_FUTURE_EXCEPTION_METHODDEF
    _ASYNCIO_FUTURE_SET_RESULT_METHODDEF
    _ASYNCIO_FUTURE_SET_EXCEPTION_METHODDEF
    _ASYNCIO_FUTURE_ADD_DONE_CALLBACK_METHODDEF
    _ASYNCIO_FUTURE_REMOVE_DONE_CALLBACK_METHODDEF
    _ASYNCIO_FUTURE_CANCEL_METHODDEF
    _ASYNCIO_FUTURE_CANCELLED_METHODDEF
    _ASYNCIO_FUTURE_DONE_METHODDEF
    _ASYNCIO_FUTURE_GET_LOOP_METHODDEF
    _ASYNCIO_FUTURE__MAKE_CANCELLED_ERROR_METHODDEF
    {"__class_getitem__", Py_GenericAlias, METH_O|METH_CLASS,
    PyDoc_STR("Futures are generic over the type of their results")},
    {NULL, NULL}        /* Sentinel */
};

static PyGetSetDef FutureType_getsetlist[] = {
    _ASYNCIO_FUTURE__STATE_GETSETDEF
    _ASYNCIO_FUTURE__ASYNCIO_FUTURE_BLOCKING_GETSETDEF
    _ASYNCIO_FUTURE__LOOP_GETSETDEF
    _ASYNCIO_FUTURE__CALLBACKS_GETSETDEF
    _ASYNCIO_FUTURE__RESULT_GETSETDEF
    _ASYNCIO_FUTURE__EXCEPTION_GETSETDEF
    _ASYNCIO_FUTURE__LOG_TRACEBACK_GETSETDEF
    _ASYNCIO_FUTURE__SOURCE_TRACEBACK_GETSETDEF
    _ASYNCIO_FUTURE__CANCEL_MESSAGE_GETSETDEF
    _ASYNCIO_FUTURE__ASYNCIO_AWAITED_BY_GETSETDEF
    {NULL} /* Sentinel */
};

static void FutureObj_dealloc(PyObject *self);

static PyType_Slot Future_slots[] = {
    {Py_tp_dealloc, FutureObj_dealloc},
    {Py_tp_repr, FutureObj_repr},
    {Py_tp_doc, (void *)_asyncio_Future___init____doc__},
    {Py_tp_traverse, FutureObj_traverse},
    {Py_tp_clear, FutureObj_clear},
    {Py_tp_iter, future_new_iter},
    {Py_tp_methods, FutureType_methods},
    {Py_tp_getset, FutureType_getsetlist},
    {Py_tp_init, _asyncio_Future___init__},
    {Py_tp_vectorcall, _asyncio_Future_vectorcall},
    {Py_tp_new, PyType_GenericNew},
    {Py_tp_finalize, FutureObj_finalize},

    // async slots
    {Py_am_await, future_new_iter},
    {0, NULL},
};

static PyType_Spec Future_spec = {
    .name = "_asyncio.Future",
    .basicsize = sizeof(FutureObj),
    .flags = (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_BASETYPE |
              Py_TPFLAGS_IMMUTABLETYPE | Py_TPFLAGS_MANAGED_DICT |
              Py_TPFLAGS_MANAGED_WEAKREF),
    .slots = Future_slots,
};

static void
FutureObj_dealloc(PyObject *self)
{
    if (PyObject_CallFinalizerFromDealloc(self) < 0) {
        // resurrected.
        return;
    }

    PyTypeObject *tp = Py_TYPE(self);
    PyObject_GC_UnTrack(self);

    PyObject_ClearWeakRefs(self);

    (void)FutureObj_clear(self);
    tp->tp_free(self);
    Py_DECREF(tp);
}


/*********************** Future Iterator **************************/

typedef struct futureiterobject {
    PyObject_HEAD
    FutureObj *future;
} futureiterobject;


static void
FutureIter_dealloc(PyObject *it)
{
    PyTypeObject *tp = Py_TYPE(it);

    assert(_PyType_HasFeature(tp, Py_TPFLAGS_HEAPTYPE));

    PyObject_GC_UnTrack(it);
    tp->tp_clear(it);

    if (!_Py_FREELIST_PUSH(futureiters, it, Py_futureiters_MAXFREELIST)) {
        PyObject_GC_Del(it);
        Py_DECREF(tp);
    }
}

static PySendResult
FutureIter_am_send_lock_held(FutureObj *fut, PyObject **result)
{
    PyObject *res;
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(fut);

    *result = NULL;

    if (fut->fut_state == STATE_PENDING) {
        if (!fut->fut_blocking) {
            fut->fut_blocking = 1;
            *result = Py_NewRef(fut);
            return PYGEN_NEXT;
        }
        PyErr_SetString(PyExc_RuntimeError,
                        "await wasn't used with future");
        return PYGEN_ERROR;
    }

    res = _asyncio_Future_result_impl(fut);
    if (res != NULL) {
        *result = res;
        return PYGEN_RETURN;
    }

    return PYGEN_ERROR;
}

static PySendResult
FutureIter_am_send(PyObject *op,
                   PyObject *Py_UNUSED(arg),
                   PyObject **result)
{
    futureiterobject *it = (futureiterobject*)op;

    FutureObj *fut;
    Py_BEGIN_CRITICAL_SECTION(op);
    fut = (FutureObj*)Py_XNewRef(it->future);
    Py_END_CRITICAL_SECTION();

    if (fut == NULL) {
        PyErr_SetNone(PyExc_StopIteration);
        *result = NULL;
        return PYGEN_ERROR;
    }

    /* arg is unused, see the comment on FutureIter_send for clarification */
    PySendResult res;
    Py_BEGIN_CRITICAL_SECTION(fut);
    res = FutureIter_am_send_lock_held(fut, result);
    Py_END_CRITICAL_SECTION();
    Py_DECREF(fut);
    return res;
}


static PyObject *
FutureIter_iternext(PyObject *it)
{
    PyObject *result;
    switch (FutureIter_am_send(it, Py_None, &result)) {
        case PYGEN_RETURN:
            (void)_PyGen_SetStopIterationValue(result);
            Py_DECREF(result);
            return NULL;
        case PYGEN_NEXT:
            return result;
        case PYGEN_ERROR:
            return NULL;
        default:
            Py_UNREACHABLE();
    }
}

static PyObject *
FutureIter_send(PyObject *self, PyObject *unused)
{
    /* Future.__iter__ doesn't care about values that are pushed to the
     * generator, it just returns self.result().
     */
    return FutureIter_iternext(self);
}

static PyObject *
FutureIter_throw(PyObject *op, PyObject *const *args, Py_ssize_t nargs)
{
    futureiterobject *self = (futureiterobject*)op;
    PyObject *type, *val = NULL, *tb = NULL;
    if (!_PyArg_CheckPositional("throw", nargs, 1, 3)) {
        return NULL;
    }
    if (nargs > 1) {
        if (PyErr_WarnEx(PyExc_DeprecationWarning,
                            "the (type, exc, tb) signature of throw() is deprecated, "
                            "use the single-arg signature instead.",
                            1) < 0) {
            return NULL;
        }
    }

    type = args[0];
    if (nargs == 3) {
        val = args[1];
        tb = args[2];
    }
    else if (nargs == 2) {
        val = args[1];
    }

    if (val == Py_None) {
        val = NULL;
    }
    if (tb == Py_None ) {
        tb = NULL;
    } else if (tb != NULL && !PyTraceBack_Check(tb)) {
        PyErr_SetString(PyExc_TypeError, "throw() third argument must be a traceback");
        return NULL;
    }

    Py_INCREF(type);
    Py_XINCREF(val);
    Py_XINCREF(tb);

    if (PyExceptionClass_Check(type)) {
        PyErr_NormalizeException(&type, &val, &tb);
        /* No need to call PyException_SetTraceback since we'll be calling
           PyErr_Restore for `type`, `val`, and `tb`. */
    } else if (PyExceptionInstance_Check(type)) {
        if (val) {
            PyErr_SetString(PyExc_TypeError,
                            "instance exception may not have a separate value");
            goto fail;
        }
        val = type;
        type = PyExceptionInstance_Class(type);
        Py_INCREF(type);
        if (tb == NULL)
            tb = PyException_GetTraceback(val);
    } else {
        PyErr_SetString(PyExc_TypeError,
                        "exceptions must be classes deriving BaseException or "
                        "instances of such a class");
        goto fail;
    }

    Py_BEGIN_CRITICAL_SECTION(self);
    Py_CLEAR(self->future);
    Py_END_CRITICAL_SECTION();

    PyErr_Restore(type, val, tb);

    return NULL;

  fail:
    Py_DECREF(type);
    Py_XDECREF(val);
    Py_XDECREF(tb);
    return NULL;
}

static PyObject *
FutureIter_close(PyObject *self, PyObject *arg)
{
    futureiterobject *it = (futureiterobject*)self;
    Py_BEGIN_CRITICAL_SECTION(self);
    Py_CLEAR(it->future);
    Py_END_CRITICAL_SECTION();
    Py_RETURN_NONE;
}

static int
FutureIter_clear(PyObject *op)
{
    futureiterobject *it = (futureiterobject*)op;
    Py_CLEAR(it->future);
    return 0;
}

static int
FutureIter_traverse(PyObject *op, visitproc visit, void *arg)
{
    futureiterobject *it = (futureiterobject*)op;
    Py_VISIT(Py_TYPE(it));
    Py_VISIT(it->future);
    return 0;
}

static PyMethodDef FutureIter_methods[] = {
    {"send",  FutureIter_send, METH_O, NULL},
    {"throw", _PyCFunction_CAST(FutureIter_throw), METH_FASTCALL, NULL},
    {"close", FutureIter_close, METH_NOARGS, NULL},
    {NULL, NULL}        /* Sentinel */
};

static PyObject *
FutureIter_get_fi_future(PyObject *op, void *Py_UNUSED(closure))
{
    futureiterobject *it = (futureiterobject*)op;
    PyObject *fut;
    Py_BEGIN_CRITICAL_SECTION(op);
    fut = it->future ? Py_NewRef(it->future) : Py_None;
    Py_END_CRITICAL_SECTION();
    return fut;
}

static PyGetSetDef FutureIter_getsetlist[] = {
    {"fi_future", FutureIter_get_fi_future, NULL, NULL},
    {NULL} /* Sentinel */
};

static PyType_Slot FutureIter_slots[] = {
    {Py_tp_dealloc, FutureIter_dealloc},
    {Py_tp_getattro, PyObject_GenericGetAttr},
    {Py_tp_traverse, FutureIter_traverse},
    {Py_tp_clear, FutureIter_clear},
    {Py_tp_iter, PyObject_SelfIter},
    {Py_tp_iternext, FutureIter_iternext},
    {Py_tp_methods, FutureIter_methods},
    {Py_tp_getset, FutureIter_getsetlist},

    // async methods
    {Py_am_send, FutureIter_am_send},
    {0, NULL},
};

static PyType_Spec FutureIter_spec = {
    .name = "_asyncio.FutureIter",
    .basicsize = sizeof(futureiterobject),
    .flags = (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC |
              Py_TPFLAGS_IMMUTABLETYPE),
    .slots = FutureIter_slots,
};

static PyObject *
future_new_iter(PyObject *fut)
{
    futureiterobject *it;

    asyncio_state *state = get_asyncio_state_by_def((PyObject *)fut);
    ENSURE_FUTURE_ALIVE(state, fut)

    it = _Py_FREELIST_POP(futureiterobject, futureiters);
    if (it == NULL) {
        it = PyObject_GC_New(futureiterobject, state->FutureIterType);
        if (it == NULL) {
            return NULL;
        }
    }

    it->future = (FutureObj*)Py_NewRef(fut);
    PyObject_GC_Track(it);
    return (PyObject*)it;
}


/*********************** Task **************************/


/*[clinic input]
class _asyncio.Task "TaskObj *" "&Task_Type"
[clinic start generated code]*/
/*[clinic end generated code: output=da39a3ee5e6b4b0d input=719dcef0fcc03b37]*/

static int task_call_step_soon(asyncio_state *state, TaskObj *, PyObject *);
static PyObject *task_wakeup(PyObject *op, PyObject *arg);
static PyObject *task_step(asyncio_state *, TaskObj *, PyObject *);
static int task_eager_start(_PyThreadStateImpl *ts, asyncio_state *state, TaskObj *task);

/* ----- Task._step wrapper */

static int
TaskStepMethWrapper_clear(PyObject *op)
{
    TaskStepMethWrapper *o = (TaskStepMethWrapper*)op;
    Py_CLEAR(o->sw_task);
    Py_CLEAR(o->sw_arg);
    return 0;
}

static void
TaskStepMethWrapper_dealloc(PyObject *op)
{
    TaskStepMethWrapper *o = (TaskStepMethWrapper*)op;
    PyTypeObject *tp = Py_TYPE(o);
    PyObject_GC_UnTrack(o);
    (void)TaskStepMethWrapper_clear(op);
    Py_TYPE(o)->tp_free(o);
    Py_DECREF(tp);
}

static PyObject *
TaskStepMethWrapper_call(PyObject *op,
                         PyObject *args, PyObject *kwds)
{
    TaskStepMethWrapper *o = (TaskStepMethWrapper*)op;
    if (kwds != NULL && PyDict_GET_SIZE(kwds) != 0) {
        PyErr_SetString(PyExc_TypeError, "function takes no keyword arguments");
        return NULL;
    }
    if (args != NULL && PyTuple_GET_SIZE(args) != 0) {
        PyErr_SetString(PyExc_TypeError, "function takes no positional arguments");
        return NULL;
    }
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)o);
    PyObject *res;
    Py_BEGIN_CRITICAL_SECTION(o->sw_task);
    res = task_step(state, o->sw_task, o->sw_arg);
    Py_END_CRITICAL_SECTION();
    return res;
}

static int
TaskStepMethWrapper_traverse(PyObject *op,
                             visitproc visit, void *arg)
{
    TaskStepMethWrapper *o = (TaskStepMethWrapper*)op;
    Py_VISIT(Py_TYPE(o));
    Py_VISIT(o->sw_task);
    Py_VISIT(o->sw_arg);
    return 0;
}

static PyObject *
TaskStepMethWrapper_get___self__(PyObject *op, void *Py_UNUSED(closure))
{
    TaskStepMethWrapper *o = (TaskStepMethWrapper*)op;
    if (o->sw_task) {
        return Py_NewRef(o->sw_task);
    }
    Py_RETURN_NONE;
}

static PyGetSetDef TaskStepMethWrapper_getsetlist[] = {
    {"__self__", TaskStepMethWrapper_get___self__, NULL, NULL},
    {NULL} /* Sentinel */
};

static PyType_Slot TaskStepMethWrapper_slots[] = {
    {Py_tp_getset, TaskStepMethWrapper_getsetlist},
    {Py_tp_dealloc, TaskStepMethWrapper_dealloc},
    {Py_tp_call, TaskStepMethWrapper_call},
    {Py_tp_getattro, PyObject_GenericGetAttr},
    {Py_tp_traverse, TaskStepMethWrapper_traverse},
    {Py_tp_clear, TaskStepMethWrapper_clear},
    {0, NULL},
};

static PyType_Spec TaskStepMethWrapper_spec = {
    .name = "_asyncio.TaskStepMethWrapper",
    .basicsize = sizeof(TaskStepMethWrapper),
    .flags = (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC |
              Py_TPFLAGS_IMMUTABLETYPE),
    .slots = TaskStepMethWrapper_slots,
};

static PyObject *
TaskStepMethWrapper_new(TaskObj *task, PyObject *arg)
{
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)task);
    TaskStepMethWrapper *o;
    o = PyObject_GC_New(TaskStepMethWrapper, state->TaskStepMethWrapper_Type);
    if (o == NULL) {
        return NULL;
    }

    o->sw_task = (TaskObj*)Py_NewRef(task);
    o->sw_arg = Py_XNewRef(arg);

    PyObject_GC_Track(o);
    return (PyObject*) o;
}

/* ----- Task._wakeup implementation */

static  PyMethodDef TaskWakeupDef = {
    "task_wakeup",
    task_wakeup,
    METH_O,
    NULL
};

/* ----- Task introspection helpers */

/* ----- gh-91887: per-loop task ownership -----
 *
 * The loop owns a strong reference to every task it has not finished, in a set
 * kept on the loop object itself. One registry per loop means:
 *   - loop.close() is the single release point;
 *   - ownership is not tied to a thread, so thread exit stops mattering and
 *     the per-thread task list, its transfer on PyThreadState_Clear and the
 *     interpreter lingering list all go away. current_task() is unchanged and
 *     still takes the stop-the-world path to look at another thread;
 *   - all_tasks(loop) is a per-loop lookup instead of a scan of every thread;
 *   - the loop <-> task cycle is visible to the GC, so a loop dropped with
 *     pending tasks is collectable instead of being an untracked root.
 * A loop that cannot hold the attribute (a mock, a foreign loop type) falls
 * back to the module's weak set, so nothing is leaked and nothing crashes.
 */
/* gh-91887: one registry per event loop, stored on the loop itself in its
 * instance dict under `_asyncio_tasks`, created on the first registration.
 *
 * Membership is the registry's own array plus the task_registered flag: there
 * is no set, so nothing hashes a Task subclass on the registration path.
 *
 *   - `node` chains every registry of the interpreter together. That chain is
 *     not a lookup, the loop's attribute is: it exists so the async-aware
 *     sampling profiler can find the loops, and so module_clear can release
 *     each registry while its interpreter is still alive;
 *   - `tasks` is the array of the tasks this loop owns, so the profiler walks
 *     loops and then each loop's tasks;
 *   - `py_tasks` holds the tasks registered through the private Python path
 *     (asyncio.tasks._py_register_task), so all_tasks() and close() see them
 *     too without either path touching the other's structure.
 *
 * Publication is a get-or-create inside one hold of the interpreter's index
 * lock, writing the instance dict directly so no user __setattr__ runs for this
 * one private key, and a thread that loses the race drops its registry before
 * linking it anywhere. No Python code runs under that lock: no hashing, no task
 * methods, no attribute access.
 */

/* Dealloc never looks up an interpreter: it uses the one this registry was
 * linked into, recorded when the registry was created. Looking one up would
 * give whatever interpreter the freeing thread happens to run in, which is not
 * necessarily the one whose list holds this node, and unlinking from the wrong
 * list corrupts both. module_clear unlinks every registry while its interpreter
 * is still alive, so a node still linked here means that interpreter is alive
 * too. */
static void
loop_task_registry_dealloc(PyObject *op)
{
    LoopTaskSetObject *registry = (LoopTaskSetObject *)op;
    PyTypeObject *tp = Py_TYPE(op);
    PyObject_GC_UnTrack(op);
    if (registry->node.next != NULL) {
        /* Dealloc is reached by an ordinary DECREF on any thread, while insert
           and release both take this lock. */
        PyInterpreterState *interp = registry->interp;
        PyMutex_Lock(&interp->asyncio_registries_lock);
        if (registry->node.next != NULL) {
            llist_remove(&registry->node);
        }
        PyMutex_Unlock(&interp->asyncio_registries_lock);
    }
    /* Detach the array before releasing anything, the way
       loop_task_registry_clear() does. A decref runs the task's finalizer, and a
       finalizer that re-enters unregister_task() must not find the task still
       in an array this loop is walking: it would swap-remove from that array
       and decref the same task a second time. Nothing can observe the detached
       array, because a registry is only deallocated once no reference to it
       remains. The back-pointers are cleared too, so a task that somehow
       outlives its registry cannot keep a pointer to freed memory. */
    PyObject **tasks = registry->tasks;
    Py_ssize_t ntasks = registry->ntasks;
    registry->tasks = NULL;
    registry->ntasks = 0;
    registry->tasks_cap = 0;
    registry->released = 1;
    registry->version++;
    for (Py_ssize_t i = 0; i < ntasks; i++) {
        TaskObj *task = (TaskObj *)tasks[i];
        task->task_registered = 0;
        if (task->task_registry == (PyObject *)registry) {
            /* Never decref this registry from its own dealloc: with the
               registry's refcount at zero no task can hold a reference to it,
               so this is defensive, and decref'ing here would be a
               use-after-free. */
            task->task_registry = NULL;
        }
        else {
            Py_CLEAR(task->task_registry);
        }
        Py_DECREF(task);
    }
    PyMem_Free(tasks);
    Py_CLEAR(registry->py_tasks);
    Py_TYPE(op)->tp_free(op);
    Py_DECREF(tp);
}

static int
loop_task_registry_traverse(PyObject *op, visitproc visit, void *arg)
{
    LoopTaskSetObject *registry = (LoopTaskSetObject *)op;
    Py_VISIT(Py_TYPE(op));
    /* This lock is here for the array, not for the tasks. A registration that
       finds the array full replaces it and frees the old one, so a walk that
       read registry->tasks without the lock could end up walking freed memory.
       The lock makes the pointer and the elements it points at consistent for
       the duration of the walk, and that is all it does: the tasks themselves
       are kept alive by the array's references, not by this lock, and nothing
       the walk does can run Python. */
    PyMutex_Lock(&registry->lock);
    for (Py_ssize_t i = 0; i < registry->ntasks; i++) {
        Py_VISIT(registry->tasks[i]);
    }
    PyMutex_Unlock(&registry->lock);
    Py_VISIT(registry->py_tasks);
    return 0;
}

/* Drop everything the registry holds. This is reached when the collector frees
 * a loop and its registry together, which is the only path for a loop that is
 * never closed. Each task keeps its own finalizer, so the pending ones still
 * report "Task was destroyed but it is pending!" and still have their coroutine
 * closed: the release and the report are one event here, exactly as they are in
 * close(). */
static int
loop_task_registry_clear(PyObject *op)
{
    LoopTaskSetObject *registry = (LoopTaskSetObject *)op;
    /* Unlink from the interpreter's index without the index lock and without
       touching the interpreter: a collection is the only caller that can reach
       a still-linked registry, and it runs either holding the GIL or with the
       world stopped, so no profiler walk can be in progress. */
    if (registry->node.next != NULL) {
        llist_remove(&registry->node);
    }
    /* Detach the array first, then release it. A decref runs the task's
       finalizer, which can re-enter, and it must not find a half-emptied array
       or this function's cursor. */
    PyMutex_Lock(&registry->lock);
    PyObject **tasks = registry->tasks;
    Py_ssize_t ntasks = registry->ntasks;
    registry->tasks = NULL;
    registry->ntasks = 0;
    registry->tasks_cap = 0;
    PyObject *py_tasks = registry->py_tasks;
    registry->py_tasks = NULL;
    /* Marked released with the detach, for the same reason release_registry
       does: a task created by a finalizer below must not be registered into a
       registry the collector is about to free. */
    registry->released = 1;
    registry->version++;
    PyMutex_Unlock(&registry->lock);
    for (Py_ssize_t i = 0; i < ntasks; i++) {
        TaskObj *task = (TaskObj *)tasks[i];
        task->task_registered = 0;
        PyObject *registry_ref = task->task_registry;
        task->task_registry = NULL;
        Py_XDECREF(registry_ref);
        Py_DECREF(task);
    }
    PyMem_Free(tasks);
    Py_XDECREF(py_tasks);
    return 0;
}

/* Make a registry. Allocated untracked and tracked only once its fields are
 * safe to visit, because the collector can run between any two allocations. */
static LoopTaskSetObject *
new_registry(asyncio_state *state)
{
    if (state->LoopTaskSetType == NULL) {
        /* The module has been cleared: a task created from a finalizer or a
           weakref callback must not dereference the type we no longer have. */
        PyErr_SetString(PyExc_RuntimeError,
                        "_asyncio module state is not available");
        return NULL;
    }
    /* PyObject_GC_New increfs the heap type through _PyObject_Init, and
       dealloc drops that one reference. */
    LoopTaskSetObject *registry = PyObject_GC_New(
        LoopTaskSetObject, state->LoopTaskSetType);
    if (registry == NULL) {
        return NULL;
    }
    registry->node.next = NULL;
    registry->node.prev = NULL;
    registry->tasks = NULL;
    registry->ntasks = 0;
    registry->tasks_cap = 0;
    registry->py_tasks = PyList_New(0);
    if (registry->py_tasks == NULL) {
        PyObject_GC_Del(registry);
        Py_DECREF(state->LoopTaskSetType);
        return NULL;
    }
    registry->lock = (PyMutex){0};
    registry->owner_tid = 0;
    registry->released = 0;
    registry->interp = _PyInterpreterState_GET();
    registry->version = 0;
    PyObject_GC_Track(registry);
    return registry;
}

/* Find the loop's registry, which lives on the loop as `_asyncio_tasks`. With
 * create set, make one and publish it with a single PyObject_SetAttr: that
 * assignment is the publication point, so two threads racing to make a registry
 * for the same loop cannot both win, and the loser discards its own before it
 * is ever linked into the interpreter's index.
 *
 * Returns a new reference, Py_None if the loop cannot hold the attribute or if
 * that name is already used for something else (the documented degradation:
 * such a loop keeps today's behaviour), or NULL with an exception set. */
static PyObject *
registry_for_loop(asyncio_state *state, PyObject *loop, int create)
{
    PyObject *registry = PyObject_GetAttr(loop, &_Py_ID(_asyncio_tasks));
    if (registry == NULL) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
            return NULL;
        }
        PyErr_Clear();
    }
    if (registry != NULL) {
        if (Py_IS_TYPE(registry, state->LoopTaskSetType)) {
            LoopTaskSetObject *existing = (LoopTaskSetObject *)registry;
            PyMutex_Lock(&existing->lock);
            int released = existing->released;
            PyMutex_Unlock(&existing->lock);
            if (released && create) {
                /* The loop is closed and its registry owns nothing. Do not
                   build a second one that no close() will ever release. */
                Py_DECREF(registry);
                Py_RETURN_NONE;
            }
            return registry;
        }
        /* Something that is not our registry came back from the attribute
           lookup. That may be a value the loop really stores under this name, or
           an attribute a loop fabricates on lookup (a mock). Only the instance
           dictionary can tell the two apart, so the decision is made there,
           below. */
        Py_DECREF(registry);
    }
    if (!create) {
        Py_RETURN_NONE;
    }
    /* A loop that cannot hold an instance attribute keeps today's behaviour.
       The dict is touched directly, so a loop's own __setattr__ or __getattr__
       is never run for this one private key: publication has to be pure C to be
       a single atomic step. */
    PyObject **dictptr = _PyObject_GetDictPtr(loop);
    if (dictptr == NULL || *dictptr == NULL) {
        Py_RETURN_NONE;
    }
    registry = (PyObject *)new_registry(state);
    if (registry == NULL) {
        return NULL;
    }
    LoopTaskSetObject *reg = (LoopTaskSetObject *)registry;
    PyInterpreterState *interp = _PyInterpreterState_GET();
    PyObject *winner = NULL;
    PyMutex_Lock(&interp->asyncio_registries_lock);
    int found = PyDict_GetItemRef(*dictptr, &_Py_ID(_asyncio_tasks), &winner);
    if (found < 0) {
        PyMutex_Unlock(&interp->asyncio_registries_lock);
        Py_DECREF(registry);
        return NULL;
    }
    if (found > 0) {
        if (Py_IS_TYPE(winner, state->LoopTaskSetType)) {
            /* Someone else published first: use theirs and never link ours. */
            PyMutex_Unlock(&interp->asyncio_registries_lock);
            Py_DECREF(registry);
            return winner;
        }
        /* The loop uses this name for something of its own. Leave the value
           exactly as it is and treat the loop as untrackable: it keeps today's
           behaviour through the module weak set rather than being overwritten. */
        PyMutex_Unlock(&interp->asyncio_registries_lock);
        Py_DECREF(winner);
        Py_DECREF(registry);
        Py_RETURN_NONE;
    }
    if (PyDict_SetItem(*dictptr, &_Py_ID(_asyncio_tasks), registry) < 0) {
        PyMutex_Unlock(&interp->asyncio_registries_lock);
        Py_DECREF(registry);
        return NULL;
    }
    if (reg->node.next == NULL) {
        llist_insert_tail(&interp->asyncio_registries_head, &reg->node);
    }
    PyMutex_Unlock(&interp->asyncio_registries_lock);
    return registry;
}

/* Release a loop's registry: unlink every task it still holds, empty the Python
 * list, and remove the registry from the interpreter's index. Returns a list of
 * the tasks that were still pending so the caller can report them after the
 * release, because reporting must not be able to abort the release.
 *
 * Each released task keeps task_registered set but loses its cached registry
 * pointer here, and this function drops the reference that pointer held. That
 * is what keeps a released registry out of unregister_task(): with no pointer
 * there is nothing to remove and no lock to take, which also means a child
 * forked while some thread held that lock can still unregister these tasks.
 */
static PyObject *
release_registry(LoopTaskSetObject *registry)
{
    /* Take the array off the registry in one step, then build the list outside
       the lock: the list allocates, allocation can collect, and a collection
       can run a finalizer that wants this same lock. */
    PyMutex_Lock(&registry->lock);
    registry->released = 1;
    registry->version++;
    PyObject **tasks = registry->tasks;
    Py_ssize_t ntasks = registry->ntasks;
    registry->tasks = NULL;
    registry->ntasks = 0;
    registry->tasks_cap = 0;
    PyObject *py_tasks = registry->py_tasks;
    registry->py_tasks = NULL;
    PyMutex_Unlock(&registry->lock);
    /* Unlinked before anything that can fail, because module_clear walks the
       index until it is empty: a registry that stayed linked when this
       function returned NULL would make that walk spin forever. */
    PyInterpreterState *interp = _PyInterpreterState_GET();
    PyMutex_Lock(&interp->asyncio_registries_lock);
    if (registry->node.next != NULL) {
        llist_remove(&registry->node);
    }
    PyMutex_Unlock(&interp->asyncio_registries_lock);
    /* The returned list is allocated at its final size, so moving a task into
       it cannot fail: an append that failed used to drop the task's reference
       and leave it in no list at all, which lost the report close() owes it.
       The registry's reference moves into the list, which the caller drops once
       it has reported the tasks. */
    /* The Python path's list is guarded by its own critical section, not by the
       registry lock, so its size and its contents are taken in one hold. Taking
       the size in one hold and filling in another would size the list below
       from a count that no longer holds: PyList_SET_ITEM does no bounds check,
       so an append in between writes past the end, and a removal leaves NULL
       holes that close() then iterates. */
    PyObject *py_copy = NULL;
    if (py_tasks != NULL) {
        Py_BEGIN_CRITICAL_SECTION(py_tasks);
        py_copy = PyList_GetSlice(py_tasks, 0, PyList_GET_SIZE(py_tasks));
        Py_END_CRITICAL_SECTION();
        if (py_copy == NULL) {
            /* Degrade rather than fail the release: the tasks on the C array
               are still released and reported here, and the Python path's
               tasks report from their own finalizers. */
            PyErr_Clear();
        }
    }
    Py_ssize_t npy = py_copy != NULL ? PyList_GET_SIZE(py_copy) : 0;
    PyObject *pending = PyList_New(ntasks + npy);
    if (pending == NULL) {
        /* Out of memory is the one case where the list cannot be built. The
           tasks are still dropped here, and each one reports from its own
           finalizer, so nothing is lost even then. */
        PyErr_Clear();
        for (Py_ssize_t i = 0; i < ntasks; i++) {
            Py_DECREF(tasks[i]);
        }
        /* Returning NULL from here with no exception set broke this function's
           contract, and the method wrapper turned that into SystemError. An
           empty list says what happened: nothing to report from this call, and
           each task reports from its own finalizer. If even an empty list
           cannot be allocated, PyList_New leaves MemoryError set, which is a
           contract the caller can act on. */
        pending = PyList_New(0);
    }
    else {
        for (Py_ssize_t i = 0; i < ntasks; i++) {
            TaskObj *task = (TaskObj *)tasks[i];
            /* The list took the array's reference; the task's own reference to
               the registry is dropped here, so a later unregister_task() finds
               no pointer and does not need the registry's lock. */
            if (task->task_registry != NULL) {
                task->task_registry = NULL;
                Py_DECREF(registry);
            }
            PyList_SET_ITEM(pending, i, tasks[i]);
        }
        for (Py_ssize_t i = 0; i < npy; i++) {
            PyList_SET_ITEM(pending, ntasks + i,
                            Py_NewRef(PyList_GET_ITEM(py_copy, i)));
        }
    }
    Py_XDECREF(py_copy);
    PyMem_Free(tasks);
    Py_XDECREF(py_tasks);
    return pending;
}

static int
register_task_in_weak_set(asyncio_state *state, TaskObj *task, PyObject *saved)
{
    if (state->non_asyncio_tasks == NULL) {
        PyErr_SetRaisedException(saved);
        PyErr_SetString(PyExc_RuntimeError,
                        "_asyncio module state is not available");
        return -1;
    }
    PyObject *res = PyObject_CallMethodOneArg(
        state->non_asyncio_tasks, &_Py_ID(add), (PyObject *)task);
    if (res == NULL) {
        PyErr_Clear();
        PyErr_SetRaisedException(saved);
        return -1;
    }
    Py_DECREF(res);
    task->task_registered = 1;
    task->task_foreign = 1;
    PyErr_SetRaisedException(saved);
    return 0;
}

/* register_task() runs inside Task.__init__ and inside the eager start path,
 * where an exception may already be set, and it runs before the task is
 * scheduled, so a failure raises before the coroutine is queued. It must not
 * disturb the caller's exception state and it must not run Python while the
 * registry lock is held. */
static int
register_task(TaskObj *task)
{
    if (task->task_registered) {
        return 0;
    }
    if (task->task_loop == NULL) {
        task->task_registered = 1;
        return 0;
    }
    PyObject *saved = PyErr_GetRaisedException();
    asyncio_state *state = get_asyncio_state_by_def((PyObject *)task);
    if (state == NULL) {
        PyErr_Clear();
        PyErr_SetRaisedException(saved);
        PyErr_SetString(PyExc_RuntimeError,
                        "_asyncio module state is not available");
        return -1;
    }
    PyObject *registry = registry_for_loop(state, task->task_loop, 1);
    if (registry == NULL) {
        if (saved == NULL) {
            /* Keep the real failure instead of leaving the caller to raise
               SystemError from a NULL exception. */
            return -1;
        }
        PyErr_Clear();
        PyErr_SetRaisedException(saved);
        return -1;
    }
    if (registry == Py_None) {
        /* The loop cannot be tracked (it does not support weak references):
           the task goes to the module's weak set, which is the documented
           degradation. */
        Py_DECREF(registry);
        return register_task_in_weak_set(state, task, saved);
    }
    LoopTaskSetObject *reg = (LoopTaskSetObject *)registry;
    int rc = 0;
    int released = 0;
    for (;;) {
        PyMutex_Lock(&reg->lock);
        if (reg->released) {
            /* The loop was closed between the lookup and this lock.
               Registering here would put the task in a registry that owns
               nothing and that close() has already reported, so it falls back
               to the weak set instead: in no container at all, with the
               registry reference still held, is the one outcome that loses the
               task and leaks the registry. */
            released = 1;
            PyMutex_Unlock(&reg->lock);
            break;
        }
        /* Idempotent without scanning: task_registered is the flag that says
           this task is already in a registry, and register_task returns early
           on it. Searching the array here made building a loop's task set
           quadratic. */
        if (reg->ntasks < reg->tasks_cap) {
            reg->tasks[reg->ntasks++] = Py_NewRef(task);
            reg->version++;
            reg->owner_tid = (uint64_t)_PyThreadState_GET()->native_thread_id;
            task->task_registered = 1;
            task->task_registry = registry;   /* the reference is transferred */
            PyMutex_Unlock(&reg->lock);
            break;
        }
        /* Full. Grow outside the lock, because the lock is held for pointer
           surgery only and never across an allocation: that is also what keeps
           a concurrent traverse from blocking behind malloc.

           The order below is what makes this safe. The new array is filled
           completely, from the old one, while it is still invisible; only then
           is the pointer published, under the lock, and only if the pointer is
           still the array this thread copied from and its length has not
           changed, so a walk can never see a half-copied array. A thread that
           loses that race frees its own array and looks again: it neither
           leaks it nor installs it.

           The old array is freed after the lock is released, never while it is
           held. That is safe because every reader of registry->tasks reads it
           under this same lock: once the pointer has been replaced under the
           lock, no reader can obtain the old array again, and any reader that
           already had it has finished before this thread could take the lock
           to swap. */
        Py_ssize_t cap = reg->tasks_cap ? reg->tasks_cap * 2 : 8;
        PyObject **old = reg->tasks;
        uint64_t version = reg->version;
        PyMutex_Unlock(&reg->lock);
        PyObject **fresh = PyMem_Malloc(cap * sizeof(PyObject *));
        if (fresh == NULL) {
            rc = -1;
            break;
        }
        int swapped = 0;
        PyMutex_Lock(&reg->lock);
        /* A version, not a length: an unregister and a register in the window
           restore the same ntasks with different contents, and the copy would
           then carry a task whose reference unregister already dropped and
           miss the one just added. The copy is made here, under the lock, so
           that it never reads an array another grower has replaced and freed. */
        if (reg->tasks == old && reg->version == version) {
            /* A fresh registry has no array yet, and copying zero bytes from a
               NULL source is undefined behaviour even though the length is
               zero: UBSan reports it as a null pointer passed to a parameter
               declared never to be null. Copy only what exists. */
            if (reg->ntasks) {
                memcpy(fresh, old, reg->ntasks * sizeof(PyObject *));
            }
            reg->tasks = fresh;
            reg->tasks_cap = cap;
            reg->version++;
            swapped = 1;
        }
        PyMutex_Unlock(&reg->lock);
        if (!swapped) {
            /* Another thread grew or released the registry first: drop this
               copy and look again. */
            PyMem_Free(fresh);
            continue;
        }
        PyMem_Free(old);
    }
    if (released) {
        Py_DECREF(registry);
        return register_task_in_weak_set(state, task, saved);
    }
    if (rc < 0) {
        Py_DECREF(registry);
        PyErr_Clear();
        PyErr_SetRaisedException(saved);
        if (saved == NULL) {
            PyErr_NoMemory();
        }
        return -1;
    }
    PyErr_SetRaisedException(saved);
    return 0;
}

/* unregister_task() may run from TaskObj_dealloc, so it must not call into
 * Python when it does: the foreign branch's WeakSet.discard would run a
 * finalizer from a dealloc and abort the interpreter. A weak set drops its
 * entry when the object dies anyway, so skipping the discard there is safe. */
static void
unregister_task(TaskObj *task, int from_dealloc)
{
    /* Claim the unregistration under the task's own critical section: two
       threads can reach this for the same task (a step completing on one and a
       finalizer on another), and both would otherwise see task_registered set,
       both remove the entry, and both drop the array's reference. The flags and
       the pointer are taken together so the claim happens exactly once.
       Nothing that can run Python happens while the section is held. */
    int registered;
    int foreign;
    PyObject *registry;
    Py_BEGIN_CRITICAL_SECTION(task);
    registered = task->task_registered;
    if (registered) {
        task->task_registered = 0;
        foreign = task->task_foreign;
        task->task_foreign = 0;
        registry = task->task_registry;
        task->task_registry = NULL;
    }
    Py_END_CRITICAL_SECTION();
    if (!registered) {
        return;
    }
    if (foreign) {
        if (from_dealloc) {
            return;
        }
        asyncio_state *state = get_asyncio_state_by_def((PyObject *)task);
        if (state != NULL && state->non_asyncio_tasks != NULL) {
            PyObject *saved = PyErr_GetRaisedException();
            PyObject *res = PyObject_CallMethodOneArg(
                state->non_asyncio_tasks, &_Py_ID(discard), (PyObject *)task);
            Py_XDECREF(res);
            PyErr_Clear();
            PyErr_SetRaisedException(saved);
        }
        return;
    }
    if (registry != NULL) {
        /* The pointer was cleared above, before the entry is removed, so for a
           moment the array holds this task with no pointer back to the
           registry. The reference that pointer held stays alive in this local
           until the entry is gone, which is what keeps "a populated array
           implies at least that many references to the registry" true across
           the window: every entry's reference is held either by its task or by
           the thread removing it. release_registry's conditional drop exists
           for that moment. */
        LoopTaskSetObject *reg = (LoopTaskSetObject *)registry;
        int was_registered = 0;
        PyMutex_Lock(&reg->lock);
        for (Py_ssize_t i = 0; i < reg->ntasks; i++) {
            if (reg->tasks[i] == (PyObject *)task) {
                /* Order is not part of the contract: fill the hole with the
                   last element instead of shifting the array. */
                reg->tasks[i] = reg->tasks[--reg->ntasks];
                reg->version++;
                was_registered = 1;
                break;
            }
        }
        PyMutex_Unlock(&reg->lock);
        if (was_registered) {
            Py_DECREF(task);
        }
        Py_DECREF(registry);
    }
}

static int
enter_task(_PyThreadStateImpl *ts, PyObject *loop, PyObject *task)
{
    if (ts->asyncio_running_loop != loop) {
        PyErr_Format(PyExc_RuntimeError, "loop %R is not the running loop", loop);
        return -1;
    }

    if (ts->asyncio_running_task != NULL) {
        PyErr_Format(
            PyExc_RuntimeError,
            "Cannot enter into task %R while another " \
            "task %R is being executed.",
            task, ts->asyncio_running_task);
        return -1;
    }

    ts->asyncio_running_task = Py_NewRef(task);
    return 0;
}

static int
leave_task(_PyThreadStateImpl *ts, PyObject *loop, PyObject *task)
{
    if (ts->asyncio_running_loop != loop) {
        PyErr_Format(PyExc_RuntimeError, "loop %R is not the running loop", loop);
        return -1;
    }

    if (ts->asyncio_running_task != task) {
        PyErr_Format(
            PyExc_RuntimeError,
            "Invalid attempt to leave task %R while " \
            "task %R is entered.",
            task, ts->asyncio_running_task ? ts->asyncio_running_task : Py_None);
        return -1;
    }
    Py_CLEAR(ts->asyncio_running_task);
    return 0;
}

static PyObject *
swap_current_task(_PyThreadStateImpl *ts, PyObject *loop, PyObject *task)
{
    if (ts->asyncio_running_loop != loop) {
        PyErr_Format(PyExc_RuntimeError, "loop %R is not the running loop", loop);
        return NULL;
    }

    /* transfer ownership to avoid redundant ref counting */
    PyObject *prev_task = ts->asyncio_running_task;
    if (task != Py_None) {
        ts->asyncio_running_task = Py_NewRef(task);
    } else {
        ts->asyncio_running_task = NULL;
    }
    if (prev_task == NULL) {
        Py_RETURN_NONE;
    }
    return prev_task;
}

/* ----- Task */

/*[clinic input]
@vectorcall
_asyncio.Task.__init__

    coro: object
    *
    loop: object = None
    name: object = None
    context: object = None
    eager_start: bool = False

A coroutine wrapped in a Future.
[clinic start generated code]*/

static int
_asyncio_Task___init___impl(TaskObj *self, PyObject *coro, PyObject *loop,
                            PyObject *name, PyObject *context,
                            int eager_start)
/*[clinic end generated code: output=7aced2d27836f1a1 input=de87c52b0800ab4b]*/
{
    if (future_init((FutureObj*)self, loop)) {
        return -1;
    }
    self->task_is_task = 1;

    asyncio_state *state = get_asyncio_state_by_def((PyObject *)self);
    int is_coro = is_coroutine(state, coro);
    if (is_coro == -1) {
        return -1;
    }
    if (is_coro == 0) {
        self->task_log_destroy_pending = 0;
        PyErr_Format(PyExc_TypeError,
                     "a coroutine was expected, got %R",
                     coro);
        return -1;
    }

    if (context == Py_None) {
        Py_XSETREF(self->task_context, PyContext_CopyCurrent());
        if (self->task_context == NULL) {
            return -1;
        }
    } else if (!PyContext_CheckExact(context)) {
        // gh-157301: the passed value must be a contextvars.Context
        self->task_log_destroy_pending = 0;
        PyErr_Format(PyExc_TypeError,
                     "a contextvars.Context was expected, got %T",
                     context);
        return -1;
    } else {
        Py_XSETREF(self->task_context, Py_NewRef(context));
    }

    Py_CLEAR(self->task_fut_waiter);
    self->task_must_cancel = 0;
    self->task_log_destroy_pending = 1;
    self->task_num_cancels_requested = 0;
    set_task_coro(self, coro);

    if (name == Py_None) {
        // optimization: defer task name formatting
        // store the task counter as PyLong in the name
        // for deferred formatting in get_name
#ifdef Py_GIL_DISABLED
        unsigned long long counter = _Py_atomic_add_uint64_relaxed(&state->task_name_counter, 1) + 1;
#else
        unsigned long long counter = ++state->task_name_counter;
#endif
        name = PyLong_FromUnsignedLongLong(counter);
    } else if (!PyUnicode_CheckExact(name)) {
        name = PyObject_Str(name);
    } else {
        Py_INCREF(name);
    }
    Py_XSETREF(self->task_name, name);
    if (self->task_name == NULL) {
        return -1;
    }
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
#ifdef Py_GIL_DISABLED
    // This is required so that _Py_TryIncref(self)
    // works correctly in non-owning threads.
    _PyObject_SetMaybeWeakref((PyObject *)self);
#endif
    if (eager_start) {
        // gh-154695: loop may be None here, future_init() resolved it into task_loop.
        PyObject *res = PyObject_CallMethodNoArgs(self->task_loop,
                                                  &_Py_ID(is_running));
        if (res == NULL) {
            return -1;
        }
        int is_loop_running = Py_IsTrue(res);
        Py_DECREF(res);
        if (is_loop_running) {
            if (task_eager_start(ts, state, self)) {
                return -1;
            }
            return 0;
        }
    }

    /* Registered before the step is queued, not after: a registration that
       failed used to leave the step already queued, so the task ran to
       completion while no registry knew about it, invisible to all_tasks() and
       absent from the close-time report. */
    if (register_task(self) < 0) {
        return -1;
    }
    if (task_call_step_soon(state, self, NULL)) {
        /* The step was never queued, so this task will never run: take it back
           out of the registry. It keeps task_log_destroy_pending, so its own
           finalizer still reports it as destroyed while pending, which is what
           a task that was never handed to the loop has always done. */
        unregister_task(self, 0);
        return -1;
    }
    return 0;
}

static int
TaskObj_clear(PyObject *op)
{
    TaskObj *task = (TaskObj*)op;
    (void)FutureObj_clear(op);
    /* unregister_task() owns the flag and the pointer together. Clearing the
       pointer here and leaving task_registered set left a task the registry
       could never drop: the array entry that refers to it is only removed by
       unregister_task(), so the registry pinned it for the rest of its life. */
    unregister_task(task, 1);
    clear_task_coro(task);
    Py_CLEAR(task->task_context);
    Py_CLEAR(task->task_name);
    Py_CLEAR(task->task_fut_waiter);
    return 0;
}

static int
TaskObj_traverse(PyObject *op, visitproc visit, void *arg)
{
    TaskObj *task = (TaskObj*)op;
    /* gh-91887: task_registry is read here without a critical section on the
       task, and that is safe only because a traverse runs during a collection
       and a collection stops the world before it walks: no other thread can be
       clearing that pointer while this walk runs. If that pause is ever
       removed, this read and the ones below it become unsafe. */
    Py_VISIT(Py_TYPE(task));
    Py_VISIT(task->task_context);
    Py_VISIT(task->task_registry);
    Py_VISIT(task->task_coro);
    Py_VISIT(task->task_name);
    Py_VISIT(task->task_fut_waiter);
    FutureObj *fut = (FutureObj *)task;
    Py_VISIT(fut->fut_loop);
    Py_VISIT(fut->fut_callback0);
    Py_VISIT(fut->fut_context0);
    Py_VISIT(fut->fut_callbacks);
    Py_VISIT(fut->fut_result);
    Py_VISIT(fut->fut_exception);
    Py_VISIT(fut->fut_exception_tb);
    Py_VISIT(fut->fut_source_tb);
    Py_VISIT(fut->fut_cancel_msg);
    Py_VISIT(fut->fut_cancelled_exc);
    Py_VISIT(fut->fut_awaited_by);
    return PyObject_VisitManagedDict((PyObject *)fut, visit, arg);
}

/*[clinic input]
@critical_section
@getter
_asyncio.Task._log_destroy_pending -> bool
[clinic start generated code]*/

static int
_asyncio_Task__log_destroy_pending_get_impl(TaskObj *self)
/*[clinic end generated code: output=98b5f7bad24a2381 input=a87002bdf72e380b]*/
{
    return self->task_log_destroy_pending;
}

/*[clinic input]
@critical_section
@setter
_asyncio.Task._log_destroy_pending
    value: bool
[clinic start generated code]*/

static int
_asyncio_Task__log_destroy_pending_set_impl(TaskObj *self, int value)
/*[clinic end generated code: output=132bbf2b4c627777 input=533fea7776daa075]*/
{
    self->task_log_destroy_pending = value;
    return 0;
}


/*[clinic input]
@critical_section
@getter
_asyncio.Task._must_cancel
[clinic start generated code]*/

static PyObject *
_asyncio_Task__must_cancel_get_impl(TaskObj *self)
/*[clinic end generated code: output=70e79b900996c363 input=2d04529fb23feedf]*/
{
    if (self->task_must_cancel) {
        Py_RETURN_TRUE;
    }
    else {
        Py_RETURN_FALSE;
    }
}

/*[clinic input]
@critical_section
@getter
_asyncio.Task._coro
[clinic start generated code]*/

static PyObject *
_asyncio_Task__coro_get_impl(TaskObj *self)
/*[clinic end generated code: output=a2726012ab5fd531 input=323c31a272020624]*/
{
    if (self->task_coro) {
        return Py_NewRef(self->task_coro);
    }

    Py_RETURN_NONE;
}


/*[clinic input]
@critical_section
@getter
_asyncio.Task._fut_waiter
[clinic start generated code]*/

static PyObject *
_asyncio_Task__fut_waiter_get_impl(TaskObj *self)
/*[clinic end generated code: output=c4f966b847fefcdf input=4d1005d725e72db7]*/
{
    if (self->task_fut_waiter) {
        return Py_NewRef(self->task_fut_waiter);
    }

    Py_RETURN_NONE;
}

static PyObject *
TaskObj_repr(PyObject *task)
{
    asyncio_state *state = get_asyncio_state_by_def(task);
    return PyObject_CallOneArg(state->asyncio_task_repr_func, task);
}


/*[clinic input]
@critical_section
_asyncio.Task._make_cancelled_error

Create the CancelledError to raise if the Task is cancelled.

This should only be called once when handling a cancellation since
it erases the context exception value.
[clinic start generated code]*/

static PyObject *
_asyncio_Task__make_cancelled_error_impl(TaskObj *self)
/*[clinic end generated code: output=55a819e8b4276fab input=2d3213be0cb02390]*/
{
    FutureObj *fut = (FutureObj*)self;
    return _asyncio_Future__make_cancelled_error_impl(fut);
}


/*[clinic input]
@critical_section
_asyncio.Task.cancel

    msg: object = None

Request that this task cancel itself.

This arranges for a CancelledError to be thrown into the
wrapped coroutine on the next cycle through the event loop.
The coroutine then has a chance to clean up or even deny
the request using try/except/finally.

Unlike Future.cancel, this does not guarantee that the
task will be cancelled: the exception might be caught and
acted upon, delaying cancellation of the task or preventing
cancellation completely.  The task may also return a value or
raise a different exception.

Immediately after this method is called, Task.cancelled() will
not return True (unless the task was already cancelled).  A
task will be marked as cancelled when the wrapped coroutine
terminates with a CancelledError exception (even if cancel()
was not called).

This also increases the task's count of cancellation requests.
[clinic start generated code]*/

static PyObject *
_asyncio_Task_cancel_impl(TaskObj *self, PyObject *msg)
/*[clinic end generated code: output=c66b60d41c74f9f1 input=6125d45b9a6a5abd]*/
{
    self->task_log_tb = 0;

    if (self->task_state != STATE_PENDING) {
        Py_RETURN_FALSE;
    }

    self->task_num_cancels_requested += 1;

    // These three lines are controversial.  See discussion starting at
    // https://github.com/python/cpython/pull/31394#issuecomment-1053545331
    // and corresponding code in tasks.py.
    // if (self->task_num_cancels_requested > 1) {
    //     Py_RETURN_FALSE;
    // }

    if (self->task_fut_waiter) {
        PyObject *res;
        int is_true;

        res = PyObject_CallMethodOneArg(self->task_fut_waiter,
                                           &_Py_ID(cancel), msg);
        if (res == NULL) {
            return NULL;
        }

        is_true = PyObject_IsTrue(res);
        Py_DECREF(res);
        if (is_true < 0) {
            return NULL;
        }

        if (is_true) {
            Py_RETURN_TRUE;
        }
    }

    self->task_must_cancel = 1;
    Py_XINCREF(msg);
    Py_XSETREF(self->task_cancel_msg, msg);
    Py_RETURN_TRUE;
}

/*[clinic input]
@critical_section
_asyncio.Task.cancelling

Return the count of the task's cancellation requests.

This count is incremented when .cancel() is called
and may be decremented using .uncancel().
[clinic start generated code]*/

static PyObject *
_asyncio_Task_cancelling_impl(TaskObj *self)
/*[clinic end generated code: output=803b3af96f917d7e input=5ef89b1b38f080ee]*/
/*[clinic end generated code]*/
{
    return PyLong_FromLong(self->task_num_cancels_requested);
}

/*[clinic input]
@critical_section
_asyncio.Task.uncancel

Decrement the task's count of cancellation requests.

This should be used by tasks that catch CancelledError
and wish to continue indefinitely until they are cancelled again.

Returns the remaining number of cancellation requests.
[clinic start generated code]*/

static PyObject *
_asyncio_Task_uncancel_impl(TaskObj *self)
/*[clinic end generated code: output=58184d236a817d3c input=cb3220b0e5afd61d]*/
/*[clinic end generated code]*/
{
    if (self->task_num_cancels_requested > 0) {
        self->task_num_cancels_requested -= 1;
        if (self->task_num_cancels_requested == 0) {
            self->task_must_cancel = 0;
        }
    }
    return PyLong_FromLong(self->task_num_cancels_requested);
}

/*[clinic input]
_asyncio.Task.get_stack

    cls: defining_class
    /
    *
    limit: object = None

Return the list of stack frames for this task's coroutine.

If the coroutine is not done, this returns the stack where it is
suspended.  If the coroutine has completed successfully or was
cancelled, this returns an empty list.  If the coroutine was
terminated by an exception, this returns the list of traceback
frames.

The frames are always ordered from oldest to newest.

The optional limit gives the maximum number of frames to
return; by default all available frames are returned.  Its
meaning differs depending on whether a stack or a traceback is
returned: the newest frames of a stack are returned, but the
oldest frames of a traceback are returned.  (This matches the
behavior of the traceback module.)

For reasons beyond our control, only one stack frame is
returned for a suspended coroutine.
[clinic start generated code]*/

static PyObject *
_asyncio_Task_get_stack_impl(TaskObj *self, PyTypeObject *cls,
                             PyObject *limit)
/*[clinic end generated code: output=6774dfc10d3857fa input=8e01c9b2618ae953]*/
{
    asyncio_state *state = get_asyncio_state_by_cls(cls);
    PyObject *stack[] = {(PyObject *)self, limit};
    return PyObject_Vectorcall(state->asyncio_task_get_stack_func,
                               stack, 2, NULL);
}

/*[clinic input]
_asyncio.Task.print_stack

    cls: defining_class
    /
    *
    limit: object = None
    file: object = None

Print the stack or traceback for this task's coroutine.

This produces output similar to that of the traceback module,
for the frames retrieved by get_stack().  The limit argument
is passed to get_stack().  The file argument is an I/O stream
to which the output is written; by default output is written
to sys.stderr.
[clinic start generated code]*/

static PyObject *
_asyncio_Task_print_stack_impl(TaskObj *self, PyTypeObject *cls,
                               PyObject *limit, PyObject *file)
/*[clinic end generated code: output=b38affe9289ec826 input=150b35ba2d3a7dee]*/
{
    asyncio_state *state = get_asyncio_state_by_cls(cls);
    PyObject *stack[] = {(PyObject *)self, limit, file};
    return PyObject_Vectorcall(state->asyncio_task_print_stack_func,
                               stack, 3, NULL);
}

/*[clinic input]
_asyncio.Task.set_result

    result: object
    /
[clinic start generated code]*/

static PyObject *
_asyncio_Task_set_result_impl(TaskObj *self, PyObject *result)
/*[clinic end generated code: output=e9d8e3cdaf18e258 input=9d1a00c07be41bab]*/
{
    PyErr_SetString(PyExc_RuntimeError,
                    "Task does not support set_result operation");
    return NULL;
}

/*[clinic input]
_asyncio.Task.set_exception

    exception: object
    /
[clinic start generated code]*/

static PyObject *
_asyncio_Task_set_exception_impl(TaskObj *self, PyObject *exception)
/*[clinic end generated code: output=96a91790c192cc7d input=9a8f65c83dcf893a]*/
{
    PyErr_SetString(PyExc_RuntimeError,
                    "Task does not support set_exception operation");
    return NULL;
}

/*[clinic input]
@critical_section
_asyncio.Task.get_coro
[clinic start generated code]*/

static PyObject *
_asyncio_Task_get_coro_impl(TaskObj *self)
/*[clinic end generated code: output=bcac27c8cc6c8073 input=a47f81427e39fe0c]*/
{
    if (self->task_coro) {
        return Py_NewRef(self->task_coro);
    }

    Py_RETURN_NONE;
}

/*[clinic input]
_asyncio.Task.get_context
[clinic start generated code]*/

static PyObject *
_asyncio_Task_get_context_impl(TaskObj *self)
/*[clinic end generated code: output=6996f53d3dc01aef input=87c0b209b8fceeeb]*/
{
    if (self->task_context) {
        return Py_NewRef(self->task_context);
    }

    Py_RETURN_NONE;
}

/*[clinic input]
@critical_section
_asyncio.Task.get_name
[clinic start generated code]*/

static PyObject *
_asyncio_Task_get_name_impl(TaskObj *self)
/*[clinic end generated code: output=0ecf1570c3b37a8f input=92a8f30c85034249]*/
{
    if (self->task_name) {
        if (PyLong_CheckExact(self->task_name)) {
            // Formatting can run arbitrary code (e.g. a GC finalizer that logs
            // and re-enters get_name()), which may replace self->task_name.
            // Hold a strong reference to the counter while formatting it.
            PyObject *counter = Py_NewRef(self->task_name);
            PyObject *name = PyUnicode_FromFormat("Task-%S", counter);
            Py_DECREF(counter);
            if (name == NULL) {
                return NULL;
            }
            Py_SETREF(self->task_name, name);
        }
        return Py_NewRef(self->task_name);
    }

    Py_RETURN_NONE;
}

/*[clinic input]
@critical_section
_asyncio.Task.set_name

    value: object
    /
[clinic start generated code]*/

static PyObject *
_asyncio_Task_set_name_impl(TaskObj *self, PyObject *value)
/*[clinic end generated code: output=f88ff4c0d64a9a6f input=e8d400ad64bad799]*/
{
    if (!PyUnicode_CheckExact(value)) {
        value = PyObject_Str(value);
        if (value == NULL) {
            return NULL;
        }
    } else {
        Py_INCREF(value);
    }

    Py_XSETREF(self->task_name, value);
    Py_RETURN_NONE;
}

static void
TaskObj_finalize(PyObject *op)
{
    TaskObj *task = (TaskObj*)op;
    PyObject *context;
    PyObject *message = NULL;
    PyObject *func;

    if (task->task_state != STATE_PENDING || !task->task_log_destroy_pending) {
        goto done;
    }
    /* Whoever reports first claims the task: close() may already have done so
       in the same collection, or a task can outlive its loop and be finalised
       much later. */
    {
        int already;
        Py_BEGIN_CRITICAL_SECTION(task);
        already = task->task_reported;
        task->task_reported = 1;
        Py_END_CRITICAL_SECTION();
        if (already) {
            goto done;
        }
    }

    /* Save the current exception, if any. */
    PyObject *exc = PyErr_GetRaisedException();

    context = PyDict_New();
    if (context == NULL) {
        goto finally;
    }

    message = PyUnicode_FromString("Task was destroyed but it is pending!");
    if (message == NULL) {
        goto finally;
    }

    if (PyDict_SetItem(context, &_Py_ID(message), message) < 0 ||
        PyDict_SetItem(context, &_Py_ID(task), (PyObject*)task) < 0)
    {
        goto finally;
    }

    if (task->task_source_tb != NULL) {
        if (PyDict_SetItem(context, &_Py_ID(source_traceback),
                              task->task_source_tb) < 0)
        {
            goto finally;
        }
    }

    func = PyObject_GetAttr(task->task_loop, &_Py_ID(call_exception_handler));
    if (func != NULL) {
        PyObject *res = PyObject_CallOneArg(func, context);
        if (res == NULL) {
            PyErr_FormatUnraisable("Exception ignored while calling asyncio "
                                   "function %R", func);
        }
        else {
            Py_DECREF(res);
        }
        Py_DECREF(func);
    }

finally:
    Py_XDECREF(context);
    Py_XDECREF(message);

    /* Restore the saved exception. */
    PyErr_SetRaisedException(exc);

done:
    FutureObj_finalize((PyObject*)task);
}

static void TaskObj_dealloc(PyObject *);  /* Needs Task_CheckExact */

static PyMethodDef TaskType_methods[] = {
    _ASYNCIO_FUTURE_RESULT_METHODDEF
    _ASYNCIO_FUTURE_EXCEPTION_METHODDEF
    _ASYNCIO_FUTURE_ADD_DONE_CALLBACK_METHODDEF
    _ASYNCIO_FUTURE_REMOVE_DONE_CALLBACK_METHODDEF
    _ASYNCIO_FUTURE_CANCELLED_METHODDEF
    _ASYNCIO_FUTURE_DONE_METHODDEF
    _ASYNCIO_TASK_SET_RESULT_METHODDEF
    _ASYNCIO_TASK_SET_EXCEPTION_METHODDEF
    _ASYNCIO_TASK_CANCEL_METHODDEF
    _ASYNCIO_TASK_CANCELLING_METHODDEF
    _ASYNCIO_TASK_UNCANCEL_METHODDEF
    _ASYNCIO_TASK_GET_STACK_METHODDEF
    _ASYNCIO_TASK_PRINT_STACK_METHODDEF
    _ASYNCIO_TASK__MAKE_CANCELLED_ERROR_METHODDEF
    _ASYNCIO_TASK_GET_NAME_METHODDEF
    _ASYNCIO_TASK_SET_NAME_METHODDEF
    _ASYNCIO_TASK_GET_CORO_METHODDEF
    _ASYNCIO_TASK_GET_CONTEXT_METHODDEF
    {"__class_getitem__", Py_GenericAlias, METH_O|METH_CLASS,
    PyDoc_STR("Tasks are generic over the return type of their wrapped coroutines")},
    {NULL, NULL}        /* Sentinel */
};

static PyGetSetDef TaskType_getsetlist[] = {
    _ASYNCIO_TASK__LOG_DESTROY_PENDING_GETSETDEF
    _ASYNCIO_TASK__MUST_CANCEL_GETSETDEF
    _ASYNCIO_TASK__CORO_GETSETDEF
    _ASYNCIO_TASK__FUT_WAITER_GETSETDEF
    {NULL} /* Sentinel */
};

static PyType_Slot Task_slots[] = {
    {Py_tp_dealloc, TaskObj_dealloc},
    {Py_tp_repr, TaskObj_repr},
    {Py_tp_doc, (void *)_asyncio_Task___init____doc__},
    {Py_tp_traverse, TaskObj_traverse},
    {Py_tp_clear, TaskObj_clear},
    {Py_tp_iter, future_new_iter},
    {Py_tp_methods, TaskType_methods},
    {Py_tp_getset, TaskType_getsetlist},
    {Py_tp_init, _asyncio_Task___init__},
    {Py_tp_vectorcall, _asyncio_Task_vectorcall},
    {Py_tp_new, PyType_GenericNew},
    {Py_tp_finalize, TaskObj_finalize},

    // async slots
    {Py_am_await, future_new_iter},
    {0, NULL},
};

static PyType_Spec Task_spec = {
    .name = "_asyncio.Task",
    .basicsize = sizeof(TaskObj),
    .flags = (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_BASETYPE |
              Py_TPFLAGS_IMMUTABLETYPE | Py_TPFLAGS_MANAGED_DICT |
              Py_TPFLAGS_MANAGED_WEAKREF),
    .slots = Task_slots,
};

static void
TaskObj_dealloc(PyObject *self)
{
    if (PyObject_CallFinalizerFromDealloc(self) < 0) {
        return; // resurrected
    }
    // Untrack the object before unregistering the task, since the
    // latter can cause a stop-the-world pause, after which another
    // thread might call the GC and reach the object while it is
    // semi-deallocated but still tracked
    PyObject_GC_UnTrack(self);

    // unregister the task after finalization so that
    // if the task gets resurrected, it remains registered
    unregister_task((TaskObj *)self, 1);

    PyTypeObject *tp = Py_TYPE(self);
    PyObject_ClearWeakRefs(self);

    (void)TaskObj_clear(self);
    tp->tp_free(self);
    Py_DECREF(tp);
}

static int
task_call_step_soon(asyncio_state *state, TaskObj *task, PyObject *arg)
{
    PyObject *cb = TaskStepMethWrapper_new(task, arg);
    if (cb == NULL) {
        return -1;
    }

    int ret = call_soon(state, task->task_loop, cb, NULL, task->task_context);
    Py_DECREF(cb);
    return ret;
}

static PyObject *
task_set_error_soon(asyncio_state *state, TaskObj *task, PyObject *et,
                    const char *format, ...)
{
    PyObject* msg;

    va_list vargs;
    va_start(vargs, format);
    msg = PyUnicode_FromFormatV(format, vargs);
    va_end(vargs);

    if (msg == NULL) {
        return NULL;
    }

    PyObject *e = PyObject_CallOneArg(et, msg);
    Py_DECREF(msg);
    if (e == NULL) {
        return NULL;
    }

    if (task_call_step_soon(state, task, e) == -1) {
        Py_DECREF(e);
        return NULL;
    }

    Py_DECREF(e);
    Py_RETURN_NONE;
}

static inline int
gen_status_from_result(PyObject **result)
{
    if (*result != NULL) {
        return PYGEN_NEXT;
    }
    if (_PyGen_FetchStopIterationValue(result) == 0) {
        return PYGEN_RETURN;
    }

    assert(PyErr_Occurred());
    return PYGEN_ERROR;
}

static PyObject *
task_step_impl(asyncio_state *state, TaskObj *task, PyObject *exc)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(task);

    int clear_exc = 0;
    PyObject *result = NULL;
    PyObject *coro;
    PyObject *o;

    if (task->task_state != STATE_PENDING) {
        PyErr_Format(state->asyncio_InvalidStateError,
                     "__step(): already done: %R %R",
                     task,
                     exc ? exc : Py_None);
        goto fail;
    }

    if (task->task_must_cancel) {
        assert(exc != Py_None);

        /* Replace exc with a CancelledError unless it already is one, or
        it is SystemExit/KeyboardInterrupt, which must propagate
        unchanged (gh-108549). */
        if (!exc ||
            (!PyErr_GivenExceptionMatches(exc, state->asyncio_CancelledError) &&
            !PyErr_GivenExceptionMatches(exc, PyExc_KeyboardInterrupt) &&
            !PyErr_GivenExceptionMatches(exc, PyExc_SystemExit))) {
            exc = create_cancelled_error(state, (FutureObj*)task);

            if (!exc) {
                goto fail;
            }
            clear_exc = 1;
        }

        task->task_must_cancel = 0;
    }

    Py_CLEAR(task->task_fut_waiter);

    coro = task->task_coro;
    if (coro == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "uninitialized Task object");
        if (clear_exc) {
            /* We created 'exc' during this call */
            Py_DECREF(exc);
        }
        return NULL;
    }

    int gen_status = PYGEN_ERROR;
    if (exc == NULL) {
        gen_status = PyIter_Send(coro, Py_None, &result);
    }
    else {
        result = PyObject_CallMethodOneArg(coro, &_Py_ID(throw), exc);
        gen_status = gen_status_from_result(&result);
        if (clear_exc) {
            /* We created 'exc' during this call */
            Py_DECREF(exc);
        }
    }

    if (gen_status == PYGEN_RETURN || gen_status == PYGEN_ERROR) {
        if (result != NULL) {
            /* The error is StopIteration and that means that
               the underlying coroutine has resolved */

            PyObject *tmp;
            if (task->task_must_cancel) {
                // Task is cancelled right before coro stops.
                task->task_must_cancel = 0;
                tmp = future_cancel(state, (FutureObj*)task,
                                    task->task_cancel_msg);
            }
            else {
                tmp = future_set_result(state, (FutureObj*)task, result);
            }

            Py_DECREF(result);

            if (tmp == NULL) {
                return NULL;
            }
            Py_DECREF(tmp);
            Py_RETURN_NONE;
        }

        if (PyErr_ExceptionMatches(state->asyncio_CancelledError)) {
            /* CancelledError */

            PyObject *exc = PyErr_GetRaisedException();
            assert(exc);

            FutureObj *fut = (FutureObj*)task;
            /* transfer ownership */
            fut->fut_cancelled_exc = exc;

            return future_cancel(state, fut, NULL);
        }

        /* Some other exception; pop it and call Task.set_exception() */
        PyObject *exc = PyErr_GetRaisedException();
        assert(exc);

        o = future_set_exception(state, (FutureObj*)task, exc);
        if (!o) {
            /* An exception in Task.set_exception() */
            Py_DECREF(exc);
            goto fail;
        }
        assert(o == Py_None);
        Py_DECREF(o);

        if (PyErr_GivenExceptionMatches(exc, PyExc_KeyboardInterrupt) ||
            PyErr_GivenExceptionMatches(exc, PyExc_SystemExit))
        {
            /* We've got a KeyboardInterrupt or a SystemError; re-raise it */
            PyErr_SetRaisedException(exc);
            goto fail;
        }

        Py_DECREF(exc);

        Py_RETURN_NONE;
    }

    PyObject *ret = task_step_handle_result_impl(state, task, result);
    return ret;

fail:
    return NULL;
}


static PyObject *
task_step_handle_result_impl(asyncio_state *state, TaskObj *task, PyObject *result)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(task);

    int res;
    PyObject *o;

    if (result == (PyObject*)task) {
        /* We have a task that wants to await on itself */
        goto self_await;
    }

    /* Check if `result` is FutureObj or TaskObj (and not a subclass) */
    if (Future_CheckExact(state, result) || Task_CheckExact(state, result)) {
        PyObject *wrapper;
        PyObject *tmp;
        FutureObj *fut = (FutureObj*)result;

        /* Check if `result` future is attached to a different loop */
        if (fut->fut_loop != task->task_loop) {
            goto different_loop;
        }

        if (!fut->fut_blocking) {
            goto yield_insteadof_yf;
        }
        int res;
        Py_BEGIN_CRITICAL_SECTION(result);
        res = future_awaited_by_add(state, (FutureObj *)result, (PyObject *)task);
        Py_END_CRITICAL_SECTION();
        if (res) {
            goto fail;
        }

        fut->fut_blocking = 0;

        /* result.add_done_callback(task._wakeup) */
        wrapper = PyCFunction_New(&TaskWakeupDef, (PyObject *)task);
        if (wrapper == NULL) {
            goto fail;
        }
        Py_BEGIN_CRITICAL_SECTION(result);
        tmp = future_add_done_callback(state,
            (FutureObj*)result, wrapper, task->task_context);
        Py_END_CRITICAL_SECTION();
        Py_DECREF(wrapper);
        if (tmp == NULL) {
            goto fail;
        }
        Py_DECREF(tmp);

        /* task._fut_waiter = result */
        task->task_fut_waiter = result;  /* no incref is necessary */

        if (task->task_must_cancel) {
            PyObject *r;
            int is_true;

            // Beware: An evil `__getattribute__` could
            // prematurely delete task->task_cancel_msg before the
            // task is cancelled, thereby causing a UAF crash.
            //
            // See https://github.com/python/cpython/issues/126138
            PyObject *task_cancel_msg = Py_NewRef(task->task_cancel_msg);
            r = PyObject_CallMethodOneArg(result, &_Py_ID(cancel),
                                          task_cancel_msg);
            Py_DECREF(task_cancel_msg);

            if (r == NULL) {
                return NULL;
            }
            is_true = PyObject_IsTrue(r);
            Py_DECREF(r);
            if (is_true < 0) {
                return NULL;
            }
            else if (is_true) {
                task->task_must_cancel = 0;
            }
        }

        Py_RETURN_NONE;
    }

    /* Check if `result` is None */
    if (result == Py_None) {
        /* Bare yield relinquishes control for one event loop iteration. */
        if (task_call_step_soon(state, task, NULL)) {
            goto fail;
        }
        return result;
    }

    /* Check if `result` is a Future-compatible object */
    if (PyObject_GetOptionalAttr(result, &_Py_ID(_asyncio_future_blocking), &o) < 0) {
        goto fail;
    }
    if (o != NULL && o != Py_None) {
        /* `result` is a Future-compatible object */
        PyObject *wrapper;
        PyObject *tmp;

        int blocking = PyObject_IsTrue(o);
        Py_DECREF(o);
        if (blocking < 0) {
            goto fail;
        }

        /* Check if `result` future is attached to a different loop */
        PyObject *oloop = get_future_loop(state, result);
        if (oloop == NULL) {
            goto fail;
        }
        if (oloop != task->task_loop) {
            Py_DECREF(oloop);
            goto different_loop;
        }
        Py_DECREF(oloop);

        if (!blocking) {
            goto yield_insteadof_yf;
        }

        if (TaskOrFuture_Check(state, result)) {
            int res;
            Py_BEGIN_CRITICAL_SECTION(result);
            res = future_awaited_by_add(state, (FutureObj *)result, (PyObject *)task);
            Py_END_CRITICAL_SECTION();
            if (res) {
                goto fail;
            }
        }

        /* result._asyncio_future_blocking = False */
        if (PyObject_SetAttr(
                result, &_Py_ID(_asyncio_future_blocking), Py_False) == -1) {
            goto fail;
        }

        wrapper = PyCFunction_New(&TaskWakeupDef, (PyObject *)task);
        if (wrapper == NULL) {
            goto fail;
        }

        /* result.add_done_callback(task._wakeup) */
        PyObject *add_cb = PyObject_GetAttr(
            result, &_Py_ID(add_done_callback));
        if (add_cb == NULL) {
            Py_DECREF(wrapper);
            goto fail;
        }
        PyObject *stack[2];
        stack[0] = wrapper;
        stack[1] = (PyObject *)task->task_context;
        EVAL_CALL_STAT_INC_IF_FUNCTION(EVAL_CALL_API, add_cb);
        tmp = PyObject_Vectorcall(add_cb, stack, 1, state->context_kwname);
        Py_DECREF(add_cb);
        Py_DECREF(wrapper);
        if (tmp == NULL) {
            goto fail;
        }
        Py_DECREF(tmp);

        /* task._fut_waiter = result */
        task->task_fut_waiter = result;  /* no incref is necessary */

        if (task->task_must_cancel) {
            PyObject *r;
            int is_true;

            // Beware: An evil `__getattribute__` could
            // prematurely delete task->task_cancel_msg before the
            // task is cancelled, thereby causing a UAF crash.
            //
            // See https://github.com/python/cpython/issues/126138
            PyObject *task_cancel_msg = Py_NewRef(task->task_cancel_msg);
            r = PyObject_CallMethodOneArg(result, &_Py_ID(cancel),
                                          task_cancel_msg);
            Py_DECREF(task_cancel_msg);

            if (r == NULL) {
                return NULL;
            }
            is_true = PyObject_IsTrue(r);
            Py_DECREF(r);
            if (is_true < 0) {
                return NULL;
            }
            else if (is_true) {
                task->task_must_cancel = 0;
            }
        }

        Py_RETURN_NONE;
    }

    Py_XDECREF(o);
    /* Check if `result` is a generator */
    res = PyObject_IsInstance(result, (PyObject*)&PyGen_Type);
    if (res < 0) {
        goto fail;
    }
    if (res) {
        /* `result` is a generator */
        o = task_set_error_soon(
            state, task, PyExc_RuntimeError,
            "yield was used instead of yield from for "
            "generator in task %R with %R", task, result);
        Py_DECREF(result);
        return o;
    }

    /* The `result` is none of the above */
    o = task_set_error_soon(
        state, task, PyExc_RuntimeError, "Task got bad yield: %R", result);
    Py_DECREF(result);
    return o;

self_await:
    o = task_set_error_soon(
        state, task, PyExc_RuntimeError,
        "Task cannot await on itself: %R", task);
    Py_DECREF(result);
    return o;

yield_insteadof_yf:
    o = task_set_error_soon(
        state, task, PyExc_RuntimeError,
        "yield was used instead of yield from "
        "in task %R with %R",
        task, result);
    Py_DECREF(result);
    return o;

different_loop:
    o = task_set_error_soon(
        state, task, PyExc_RuntimeError,
        "Task %R got Future %R attached to a different loop",
        task, result);
    Py_DECREF(result);
    return o;

fail:
    Py_XDECREF(result);
    return NULL;
}

static PyObject *
task_step(asyncio_state *state, TaskObj *task, PyObject *exc)
{
    PyObject *res;

    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();

    if (enter_task(ts, task->task_loop, (PyObject*)task) < 0) {
        return NULL;
    }

    res = task_step_impl(state, task, exc);

    if (res == NULL) {
        PyObject *exc = PyErr_GetRaisedException();
        leave_task(ts, task->task_loop, (PyObject*)task);
        _PyErr_ChainExceptions1(exc);
        return NULL;
    }
    else {
        if (leave_task(ts, task->task_loop, (PyObject*)task) < 0) {
            Py_DECREF(res);
            return NULL;
        }
        else {
            return res;
        }
    }
}

static int
task_eager_start(_PyThreadStateImpl *ts, asyncio_state *state, TaskObj *task)
{
    assert(task != NULL);
    PyObject *prevtask = swap_current_task(ts, task->task_loop, (PyObject *)task);
    if (prevtask == NULL) {
        return -1;
    }
    // register the task into the linked list of tasks
    // if the task completes eagerly (without suspending) then it will unregister itself
    // in future_schedule_callbacks when done, otherwise
    // it will continue as a regular (non-eager) asyncio task
    if (register_task(task) < 0) {
        /* Same unwind as the _PyContext_Enter failure below: leave the thread
           pointing at the task that was current before this one. */
        PyObject *curtask = swap_current_task(ts, task->task_loop, prevtask);
        Py_XDECREF(curtask);
        Py_DECREF(prevtask);
        return -1;
    }

    assert(PyContext_CheckExact(task->task_context));
    if (_PyContext_Enter(&ts->base, task->task_context) == -1) {
        // gh-157301: a failed enter must not leave the task current and registered
        task->task_log_destroy_pending = 0;
        PyObject *curtask = swap_current_task(ts, task->task_loop, prevtask);
        Py_XDECREF(curtask);
        unregister_task(task, 0);
        Py_DECREF(prevtask);
        return -1;
    }

    int retval = 0;

    // gh-157299: the eager step must record the awaited_by edge
    int eager_edge = TaskOrFuture_Check(state, prevtask);
    PyObject *stepres;
    Py_BEGIN_CRITICAL_SECTION(task);
    if (eager_edge &&
        future_awaited_by_add(state, (FutureObj *)task, prevtask) < 0)
    {
        eager_edge = 0;
        task->task_log_destroy_pending = 0;
        unregister_task(task, 0);
        stepres = NULL;
    }
    else {
        stepres = task_step_impl(state, task, NULL);
    }

    PyObject *exc = stepres == NULL ? PyErr_GetRaisedException() : NULL;
    if (eager_edge) {
        int res = future_awaited_by_discard(state, (FutureObj *)task, prevtask);
        if (res) {
            retval = -1;
        }
    }
    if (stepres == NULL) {
        _PyErr_ChainExceptions1(exc);
        retval = -1;
    } else {
        Py_DECREF(stepres);
    }
    Py_END_CRITICAL_SECTION();

    PyObject *curtask = swap_current_task(ts, task->task_loop, prevtask);
    Py_DECREF(prevtask);
    if (curtask == NULL) {
        retval = -1;
    } else {
        assert(curtask == (PyObject *)task);
        Py_DECREF(curtask);
    }

    if (_PyContext_Exit(&ts->base, task->task_context) == -1) {
        retval = -1;
    }

    if (task->task_state != STATE_PENDING) {
        // This seems to really help performance on pyperformance benchmarks
        clear_task_coro(task);
    }

    return retval;
}

static PyObject *
task_wakeup_lock_held(TaskObj *task, PyObject *o)
{
    _Py_CRITICAL_SECTION_ASSERT_OBJECT_LOCKED(task);

    PyObject *result;
    assert(o);

    asyncio_state *state = get_asyncio_state_by_def((PyObject *)task);

    if (TaskOrFuture_Check(state, o)) {
        int res;
        Py_BEGIN_CRITICAL_SECTION(o);
        res = future_awaited_by_discard(state, (FutureObj *)o, (PyObject *)task);
        Py_END_CRITICAL_SECTION();
        if (res) {
            return NULL;
        }
    }

    if (Future_CheckExact(state, o) || Task_CheckExact(state, o)) {
        PyObject *fut_result = NULL;
        int res;
        Py_BEGIN_CRITICAL_SECTION(o);
        res = future_get_result(state, (FutureObj*)o, &fut_result);
        Py_END_CRITICAL_SECTION();
        switch(res) {
        case -1:
            assert(fut_result == NULL);
            break; /* exception raised */
        case 0:
            Py_DECREF(fut_result);
            return task_step(state, task, NULL);
        default:
            assert(res == 1);
            result = task_step(state, task, fut_result);
            Py_DECREF(fut_result);
            return result;
        }
    }
    else {
        PyObject *fut_result = PyObject_CallMethod(o, "result", NULL);
        if (fut_result != NULL) {
            Py_DECREF(fut_result);
            return task_step(state, task, NULL);
        }
        /* exception raised */
    }

    PyObject *exc = PyErr_GetRaisedException();
    assert(exc);

    result = task_step(state, task, exc);

    Py_DECREF(exc);

    return result;
}

static PyObject *
task_wakeup(PyObject *op, PyObject *arg)
{
    TaskObj *task = (TaskObj*)op;
    PyObject *res;
    Py_BEGIN_CRITICAL_SECTION(task);
    res = task_wakeup_lock_held(task, arg);
    Py_END_CRITICAL_SECTION();
    return res;
}


/*********************** Functions **************************/


/*[clinic input]
_asyncio._get_running_loop

Return the running event loop or None.

This is a low-level function intended to be used by event loops.
This function is thread-specific.

[clinic start generated code]*/

static PyObject *
_asyncio__get_running_loop_impl(PyObject *module)
/*[clinic end generated code: output=b4390af721411a0a input=0a21627e25a4bd43]*/
{
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    PyObject *loop = Py_XNewRef(ts->asyncio_running_loop);
    if (loop == NULL) {
        /* There's no currently running event loop */
        Py_RETURN_NONE;
    }
    return loop;
}

/*[clinic input]
_asyncio._set_running_loop
    loop: 'O'
    /

Set the running event loop.

This is a low-level function intended to be used by event loops.
This function is thread-specific.
[clinic start generated code]*/

static PyObject *
_asyncio__set_running_loop(PyObject *module, PyObject *loop)
/*[clinic end generated code: output=ae56bf7a28ca189a input=4c9720233d606604]*/
{
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    if (loop == Py_None) {
        loop = NULL;
    }
    Py_XSETREF(ts->asyncio_running_loop, Py_XNewRef(loop));
    Py_RETURN_NONE;
}

/*[clinic input]
_asyncio.get_event_loop

Return an asyncio event loop.

When called from a coroutine or a callback (e.g. scheduled with
call_soon or similar API), this function will always return the
running event loop.

If there is no running event loop set, the function will return
the loop set by `set_event_loop()`, or raise a RuntimeError if
no loop has been set.
[clinic start generated code]*/

static PyObject *
_asyncio_get_event_loop_impl(PyObject *module)
/*[clinic end generated code: output=2a2d8b2f824c648b input=fa104f00dc7995dc]*/
{
    asyncio_state *state = get_asyncio_state(module);
    return get_event_loop(state);
}

/*[clinic input]
_asyncio.get_running_loop

Return the running event loop.  Raise a RuntimeError if there is none.

This function is thread-specific.
[clinic start generated code]*/

static PyObject *
_asyncio_get_running_loop_impl(PyObject *module)
/*[clinic end generated code: output=c247b5f9e529530e input=2a3bf02ba39f173d]*/
{
    PyObject *loop;
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    loop = Py_XNewRef(ts->asyncio_running_loop);
    if (loop == NULL) {
        /* There's no currently running event loop */
        PyErr_SetString(
            PyExc_RuntimeError, "no running event loop");
        return NULL;
    }
    return loop;
}

/*[clinic input]
_asyncio._register_task

    task: object

Register a new task in asyncio as executed by loop.

Returns None.
[clinic start generated code]*/

static PyObject *
_asyncio__register_task_impl(PyObject *module, PyObject *task)
/*[clinic end generated code: output=8672dadd69a7d4e2 input=21075aaea14dfbad]*/
{
    asyncio_state *state = get_asyncio_state(module);
    /* The registry keeps a strong reference to what it is given and reports what
       is still pending at close(), so an object that cannot answer done() is
       refused here exactly as asyncio.tasks._register_task refuses it. */
    PyObject *done = PyObject_GetAttr(task, &_Py_ID(done));
    if (done == NULL) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
            return NULL;
        }
        PyErr_Clear();
        PyErr_Format(PyExc_TypeError,
                     "cannot register %R: the task registry needs done()",
                     task);
        return NULL;
    }
    int callable = PyCallable_Check(done);
    Py_DECREF(done);
    if (!callable) {
        PyErr_Format(PyExc_TypeError,
                     "cannot register %R: the task registry needs done()",
                     task);
        return NULL;
    }
    if (Task_Check(state, task)) {
        // task is an asyncio.Task instance or subclass, use efficient
        // linked-list implementation.
        if (register_task((TaskObj *)task) < 0) {
            return NULL;
        }
        Py_RETURN_NONE;
    }
    // As task does not inherit from asyncio.Task, fallback to less efficient
    // weakset implementation.
    if (state->non_asyncio_tasks == NULL) {
        PyErr_SetString(PyExc_RuntimeError,
                        "_asyncio module state was cleared");
        return NULL;
    }
    PyObject *res = PyObject_CallMethodOneArg(state->non_asyncio_tasks,
                                              &_Py_ID(add), task);
    if (res == NULL) {
        return NULL;
    }
    Py_DECREF(res);
    Py_RETURN_NONE;
}

/*[clinic input]
_asyncio._register_eager_task

    task: object

Register a new task in asyncio as executed by loop.

Returns None.
[clinic start generated code]*/

static PyObject *
_asyncio__register_eager_task_impl(PyObject *module, PyObject *task)
/*[clinic end generated code: output=dfe1d45367c73f1a input=237f684683398c51]*/
{
    asyncio_state *state = get_asyncio_state(module);

    if (Task_Check(state, task)) {
        // task is an asyncio.Task instance or subclass, use efficient
        // linked-list implementation.
        if (register_task((TaskObj *)task) < 0) {
            return NULL;
        }
        Py_RETURN_NONE;
    }

    if (state->non_asyncio_eager_tasks == NULL) {
        PyErr_SetString(PyExc_RuntimeError,
                        "_asyncio module state was cleared");
        return NULL;
    }
    if (PySet_Add(state->non_asyncio_eager_tasks, task) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


/*[clinic input]
_asyncio._unregister_task

    task: object

Unregister a task.

Returns None.
[clinic start generated code]*/

static PyObject *
_asyncio__unregister_task_impl(PyObject *module, PyObject *task)
/*[clinic end generated code: output=6e5585706d568a46 input=28fb98c3975f7bdc]*/
{
    asyncio_state *state = get_asyncio_state(module);
    if (Task_Check(state, task)) {
        unregister_task((TaskObj *)task, 0);
        Py_RETURN_NONE;
    }
    if (state->non_asyncio_tasks == NULL) {
        Py_RETURN_NONE;
    }
    PyObject *res = PyObject_CallMethodOneArg(state->non_asyncio_tasks,
                                              &_Py_ID(discard), task);
    if (res == NULL) {
        return NULL;
    }
    Py_DECREF(res);
    Py_RETURN_NONE;
}

/*[clinic input]
_asyncio._unregister_eager_task

    task: object

Unregister a task.

Returns None.
[clinic start generated code]*/

static PyObject *
_asyncio__unregister_eager_task_impl(PyObject *module, PyObject *task)
/*[clinic end generated code: output=a426922bd07f23d1 input=9d07401ef14ee048]*/
{
    asyncio_state *state = get_asyncio_state(module);
    if (Task_Check(state, task)) {
        // task is an asyncio.Task instance or subclass, use efficient
        // linked-list implementation.
        unregister_task((TaskObj *)task, 0);
        Py_RETURN_NONE;
    }

    if (state->non_asyncio_eager_tasks == NULL) {
        Py_RETURN_NONE;
    }
    if (PySet_Discard(state->non_asyncio_eager_tasks, task) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


/*[clinic input]
_asyncio._enter_task

    loop: object
    task: object

Enter into task execution or resume suspended task.

Task belongs to loop.

Returns None.
[clinic start generated code]*/

static PyObject *
_asyncio__enter_task_impl(PyObject *module, PyObject *loop, PyObject *task)
/*[clinic end generated code: output=a22611c858035b73 input=de1b06dca70d8737]*/
{
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    if (enter_task(ts, loop, task) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


/*[clinic input]
_asyncio._leave_task

    loop: object
    task: object

Leave task execution or suspend a task.

Task belongs to loop.

Returns None.
[clinic start generated code]*/

static PyObject *
_asyncio__leave_task_impl(PyObject *module, PyObject *loop, PyObject *task)
/*[clinic end generated code: output=0ebf6db4b858fb41 input=51296a46313d1ad8]*/
{
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    if (leave_task(ts, loop, task) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


/*[clinic input]
@permit_long_summary
_asyncio._swap_current_task

    loop: object
    task: object

Temporarily swap in the supplied task and return the original one (or None).

This is intended for use during eager coroutine execution.

[clinic start generated code]*/

static PyObject *
_asyncio__swap_current_task_impl(PyObject *module, PyObject *loop,
                                 PyObject *task)
/*[clinic end generated code: output=9f88de958df74c7e input=ec14ed25855e3068]*/
{
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    return swap_current_task(ts, loop, task);
}


/*[clinic input]
_asyncio.current_task

    loop: object = None

Return a currently executed task.

[clinic start generated code]*/

static PyObject *
_asyncio_current_task_impl(PyObject *module, PyObject *loop)
/*[clinic end generated code: output=fe15ac331a7f981a input=58910f61a5627112]*/
{
    if (loop == Py_None) {
        loop = _asyncio_get_running_loop_impl(module);
        if (loop == NULL) {
            return NULL;
        }
    } else {
        Py_INCREF(loop);
    }

    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    // Fast path for the current running loop of current thread
    // no locking or stop the world pause is required
    if (ts->asyncio_running_loop == loop) {
        if (ts->asyncio_running_task != NULL) {
            Py_DECREF(loop);
            return Py_NewRef(ts->asyncio_running_task);
        }
        Py_DECREF(loop);
        Py_RETURN_NONE;
    }

    PyObject *ret = Py_None;
    // Stop the world and traverse the per-thread current tasks
    // and return the task if the loop matches
    PyInterpreterState *interp = ts->base.interp;
    _PyEval_StopTheWorld(interp);
    _Py_FOR_EACH_TSTATE_BEGIN(interp, p) {
        ts = (_PyThreadStateImpl *)p;
        if (ts->asyncio_running_loop == loop) {
            if (ts->asyncio_running_task != NULL) {
                ret = Py_NewRef(ts->asyncio_running_task);
            }
            goto exit;
        }
    }
exit:
    _Py_FOR_EACH_TSTATE_END(interp);
    _PyEval_StartTheWorld(interp);
    Py_DECREF(loop);
    return ret;
}


static inline int
add_one_task(asyncio_state *state, PyObject *tasks, PyObject *task, PyObject *loop)
{
    assert(PySet_CheckExact(tasks));
    if (Task_CheckExact(state, task)) {
        int pending = 0;
        Py_BEGIN_CRITICAL_SECTION(task);
        pending = ((TaskObj *)task)->task_state == STATE_PENDING && ((TaskObj *)task)->task_loop == loop;
        Py_END_CRITICAL_SECTION();
        if (pending) {
            if (PySet_Add(tasks, task) < 0) {
                return -1;
            }
        }
        return 0;
    }

    PyObject *done = PyObject_CallMethodNoArgs(task, &_Py_ID(done));
    if (done == NULL) {
        return -1;
    }
    if (Py_IsTrue(done)) {
        return 0;
    }
    Py_DECREF(done);
    PyObject *task_loop = get_future_loop(state, task);
    if (task_loop == NULL) {
        return -1;
    }
    if (task_loop == loop) {
        if (PySet_Add(tasks, task) < 0) {
            Py_DECREF(task_loop);
            return -1;
        }
    }
    Py_DECREF(task_loop);
    return 0;
}

/*********************** Module **************************/

/*[clinic input]
_asyncio.all_tasks

    loop: object = None

Return a set of all tasks for the loop.

[clinic start generated code]*/

static PyObject *
_asyncio_all_tasks_impl(PyObject *module, PyObject *loop)
/*[clinic end generated code: output=0e107cbb7f72aa7b input=43a1b423c2d95bfa]*/
{
    asyncio_state *state = get_asyncio_state(module);
    if (loop == Py_None) {
        loop = _asyncio_get_running_loop_impl(module);
        if (loop == NULL) {
            return NULL;
        }
    } else {
        Py_INCREF(loop);
    }
    // gh-91887: the loop owns its tasks, so this is a per-loop lookup: one
    // snapshot under the set's critical section, filtered outside it, because
    // done() and get_loop() can run Python.
    PyObject *res = PySet_New(NULL);
    if (res == NULL) {
        Py_DECREF(loop);
        return NULL;
    }
    /* gh-91887: one snapshot of the loop's tasks, taken under the interpreter's
       registry lock, then filtered outside it, because done() and get_loop()
       can run Python. Nothing allocates while the lock is held: the array is
       sized by a counting pass and grown outside the lock if the count moved. */
    PyObject *registry = registry_for_loop(state, loop, 0);
    if (registry == NULL) {
        PyErr_Clear();
    }
    else if (registry == Py_None) {
        /* registry_for_loop() returns a new reference even for None, and this
           branch used to fall through without releasing it. None is immortal
           today, which hid it; the other three callers decref it. */
        Py_DECREF(registry);
    }
    else {
        LoopTaskSetObject *reg = (LoopTaskSetObject *)registry;
        PyMutex *lock = &reg->lock;
        TaskObj **items = NULL;
        Py_ssize_t cap = 0;
        Py_ssize_t count = 0;
        for (;;) {
            PyMutex_Lock(lock);
            /* Count once and fill with the counted values: the Python list is
               not protected by this lock, so its size can change between the
               count and the fill. */
            Py_ssize_t ntasks = reg->ntasks;
            Py_ssize_t npy = reg->py_tasks != NULL ? PyList_Size(reg->py_tasks) : 0;
            Py_ssize_t n = ntasks + npy;
            if (n <= cap) {
                Py_ssize_t i = 0;
                for (Py_ssize_t k = 0; k < ntasks; k++) {
                    Py_INCREF(reg->tasks[k]);
                    items[i++] = (TaskObj *)reg->tasks[k];
                }
                if (reg->py_tasks != NULL) {
                    for (Py_ssize_t j = 0; j < npy && i < cap; j++) {
                        PyObject *item = PyList_GetItemRef(reg->py_tasks, j);
                        if (item == NULL) {
                            PyErr_Clear();
                            break;
                        }
                        items[i++] = (TaskObj *)item;
                    }
                }
                count = i;
                PyMutex_Unlock(lock);
                break;
            }
            PyMutex_Unlock(lock);
            PyMem_Free(items);
            items = PyMem_New(TaskObj *, n);
            if (items == NULL) {
                Py_DECREF(registry);
                Py_DECREF(res);
                Py_DECREF(loop);
                return PyErr_NoMemory();
            }
            cap = n;
        }
        Py_DECREF(registry);
        PyObject *snapshot = PyList_New(count);
        if (snapshot == NULL) {
            for (Py_ssize_t i = 0; i < count; i++) {
                Py_DECREF(items[i]);
            }
            PyMem_Free(items);
            Py_DECREF(res);
            Py_DECREF(loop);
            return NULL;
        }
        for (Py_ssize_t i = 0; i < count; i++) {
            PyList_SET_ITEM(snapshot, i, (PyObject *)items[i]);
        }
        PyMem_Free(items);

        PyObject *deferred = PyList_New(0);
        if (deferred == NULL) {
            Py_DECREF(snapshot);
            Py_DECREF(res);
            Py_DECREF(loop);
            return NULL;
        }
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(snapshot); i++) {
            PyObject *item = PyList_GET_ITEM(snapshot, i);
            if (Task_CheckExact(state, item)) {
                int include;
                Py_BEGIN_CRITICAL_SECTION(item);
                include = (((TaskObj *)item)->task_state == STATE_PENDING &&
                           ((TaskObj *)item)->task_loop == loop);
                Py_END_CRITICAL_SECTION();
                if (include && PySet_Add(res, item) < 0) {
                    break;
                }
            }
            else if (PyList_Append(deferred, item) < 0) {
                break;
            }
        }
        Py_DECREF(snapshot);
        if (PyErr_Occurred()) {
            Py_DECREF(deferred);
            Py_DECREF(res);
            Py_DECREF(loop);
            return NULL;
        }
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(deferred); i++) {
            if (add_one_task(state, res, PyList_GET_ITEM(deferred, i), loop) < 0) {
                Py_DECREF(deferred);
                Py_DECREF(res);
                Py_DECREF(loop);
                return NULL;
            }
        }
        Py_DECREF(deferred);
    }
    // Foreign weak sets are copied before filtering: add_one_task can run
    // Python that would mutate them mid-iteration.
    PyObject *foreign = PyList_New(0);
    if (foreign == NULL) {
        Py_DECREF(res);
        Py_DECREF(loop);
        return NULL;
    }
    if ((state->non_asyncio_eager_tasks != NULL &&
         PyList_Extend(foreign, state->non_asyncio_eager_tasks) < 0) ||
        (state->non_asyncio_tasks != NULL &&
         PyList_Extend(foreign, state->non_asyncio_tasks) < 0))
    {
        Py_DECREF(foreign);
        Py_DECREF(res);
        Py_DECREF(loop);
        return NULL;
    }
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(foreign); i++) {
        if (add_one_task(state, res, PyList_GET_ITEM(foreign, i), loop) < 0) {
            Py_DECREF(foreign);
            Py_DECREF(res);
            Py_DECREF(loop);
            return NULL;
        }
    }
    Py_DECREF(foreign);
    Py_DECREF(loop);
    return res;
}

/*[clinic input]
_asyncio.future_add_to_awaited_by

    fut: object
    waiter: object
    /

Record that `fut` is awaited on by `waiter`.

[clinic start generated code]*/

static PyObject *
_asyncio_future_add_to_awaited_by_impl(PyObject *module, PyObject *fut,
                                       PyObject *waiter)
/*[clinic end generated code: output=0ab9a1a63389e4df input=06e6eaac51f532b9]*/
{
    asyncio_state *state = get_asyncio_state(module);
    if (TaskOrFuture_Check(state, fut) && TaskOrFuture_Check(state, waiter)) {
        int res;
        Py_BEGIN_CRITICAL_SECTION(fut);
        res = future_awaited_by_add(state, (FutureObj *)fut, waiter);
        Py_END_CRITICAL_SECTION();
        if (res) {
            return NULL;
        }
    }
    Py_RETURN_NONE;
}

/*[clinic input]
_asyncio.future_discard_from_awaited_by

    fut: object
    waiter: object
    /

[clinic start generated code]*/

static PyObject *
_asyncio_future_discard_from_awaited_by_impl(PyObject *module, PyObject *fut,
                                             PyObject *waiter)
/*[clinic end generated code: output=a03b0b4323b779de input=3833f7639e88e483]*/
{
    asyncio_state *state = get_asyncio_state(module);
    if (TaskOrFuture_Check(state, fut) && TaskOrFuture_Check(state, waiter)) {
        int res;
        Py_BEGIN_CRITICAL_SECTION(fut);
        res = future_awaited_by_discard(state, (FutureObj *)fut, waiter);
        Py_END_CRITICAL_SECTION();
        if (res) {
            return NULL;
        }
    }
    Py_RETURN_NONE;
}

/*[clinic input]
_asyncio._clear_caches

Clear internal caches. Used for internal tests.
[clinic start generated code]*/

static PyObject *
_asyncio__clear_caches_impl(PyObject *module)
/*[clinic end generated code: output=9691a293f83d4303 input=6e1ae31e51dc906c]*/
{
    asyncio_state *state = get_asyncio_state(module);
    if (PySet_Clear(state->iscoroutine_typecache) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}

static int
module_traverse(PyObject *mod, visitproc visit, void *arg)
{
    asyncio_state *state = get_asyncio_state(mod);

    Py_VISIT(state->FutureIterType);
    Py_VISIT(state->TaskStepMethWrapper_Type);
    Py_VISIT(state->FutureType);
    Py_VISIT(state->TaskType);

    Py_VISIT(state->asyncio_mod);
    Py_VISIT(state->traceback_extract_stack);
    Py_VISIT(state->asyncio_future_repr_func);
    Py_VISIT(state->asyncio_get_event_loop);
    Py_VISIT(state->asyncio_iscoroutine_func);
    Py_VISIT(state->asyncio_task_get_stack_func);
    Py_VISIT(state->asyncio_task_print_stack_func);
    Py_VISIT(state->asyncio_task_repr_func);
    Py_VISIT(state->asyncio_InvalidStateError);
    Py_VISIT(state->asyncio_CancelledError);

    Py_VISIT(state->non_asyncio_tasks);
    Py_VISIT(state->non_asyncio_eager_tasks);
    Py_VISIT(state->iscoroutine_typecache);
    Py_VISIT(state->LoopTaskSetType);

    Py_VISIT(state->context_kwname);

    return 0;
}

static int
module_clear(PyObject *mod)
{
    asyncio_state *state = get_asyncio_state(mod);

    /* Every registry must be unlinked while its interpreter is still alive;
       the registry dealloc must never touch the interpreter. Walk the index and
       release each registry in it. A registry stays alive while the lock is not
       held because its loop owns it.
       This runs first, before anything is cleared, because releasing the tasks
       drops the last reference to each of them: their finalizers run, and a
       finalizer calls the exception handler, which is Python code that reads
       this module's state. Running it after the Py_CLEARs below would run that
       code against a half-cleared module. release_registry unlinks before it
       can fail, so this walk always makes progress. */
    PyInterpreterState *interp = _PyInterpreterState_GET();
    for (;;) {
        PyMutex_Lock(&interp->asyncio_registries_lock);
        struct llist_node *first = interp->asyncio_registries_head.next;
        LoopTaskSetObject *registry = NULL;
        if (first != &interp->asyncio_registries_head) {
            registry = llist_data(first, LoopTaskSetObject, node);
            /* Hold a reference across the gap: the loop that owns it may be
               freed while the lock is not held. */
            Py_INCREF(registry);
        }
        PyMutex_Unlock(&interp->asyncio_registries_lock);
        if (registry == NULL) {
            break;
        }
        PyObject *pending = release_registry(registry);
        Py_XDECREF(pending);
        Py_DECREF(registry);
    }

    Py_CLEAR(state->FutureIterType);
    Py_CLEAR(state->TaskStepMethWrapper_Type);
    Py_CLEAR(state->FutureType);
    Py_CLEAR(state->TaskType);

    Py_CLEAR(state->asyncio_mod);
    Py_CLEAR(state->traceback_extract_stack);
    Py_CLEAR(state->asyncio_future_repr_func);
    Py_CLEAR(state->asyncio_get_event_loop);
    Py_CLEAR(state->asyncio_iscoroutine_func);
    Py_CLEAR(state->asyncio_task_get_stack_func);
    Py_CLEAR(state->asyncio_task_print_stack_func);
    Py_CLEAR(state->asyncio_task_repr_func);
    Py_CLEAR(state->asyncio_InvalidStateError);
    Py_CLEAR(state->asyncio_CancelledError);

    Py_CLEAR(state->non_asyncio_tasks);
    Py_CLEAR(state->non_asyncio_eager_tasks);
    Py_CLEAR(state->iscoroutine_typecache);
    Py_CLEAR(state->LoopTaskSetType);

    Py_CLEAR(state->context_kwname);
    // Clear the ref to running loop so that finalizers can run early.
    // If there are other running loops in different threads,
    // those get cleared in PyThreadState_Clear.
    _PyThreadStateImpl *ts = (_PyThreadStateImpl *)_PyThreadState_GET();
    Py_CLEAR(ts->asyncio_running_loop);
    Py_CLEAR(ts->asyncio_running_task);

    return 0;
}

static void
module_free(void *mod)
{
    (void)module_clear((PyObject *)mod);
}

static int
module_init(asyncio_state *state)
{
    PyObject *module = NULL;

    state->asyncio_mod = PyImport_ImportModule("asyncio");
    if (state->asyncio_mod == NULL) {
        goto fail;
    }

    state->iscoroutine_typecache = PySet_New(NULL);
    if (state->iscoroutine_typecache == NULL) {
        goto fail;
    }

    state->context_kwname = Py_BuildValue("(s)", "context");
    if (state->context_kwname == NULL) {
        goto fail;
    }

#define WITH_MOD(NAME) \
    Py_CLEAR(module); \
    module = PyImport_ImportModule(NAME); \
    if (module == NULL) { \
        goto fail; \
    }

#define GET_MOD_ATTR(VAR, NAME) \
    VAR = PyObject_GetAttrString(module, NAME); \
    if (VAR == NULL) { \
        goto fail; \
    }

    WITH_MOD("asyncio.events")
    GET_MOD_ATTR(state->asyncio_get_event_loop, "_get_event_loop")

    WITH_MOD("asyncio.base_futures")
    GET_MOD_ATTR(state->asyncio_future_repr_func, "_future_repr")

    WITH_MOD("asyncio.exceptions")
    GET_MOD_ATTR(state->asyncio_InvalidStateError, "InvalidStateError")
    GET_MOD_ATTR(state->asyncio_CancelledError, "CancelledError")

    WITH_MOD("asyncio.base_tasks")
    GET_MOD_ATTR(state->asyncio_task_repr_func, "_task_repr")
    GET_MOD_ATTR(state->asyncio_task_get_stack_func, "_task_get_stack")
    GET_MOD_ATTR(state->asyncio_task_print_stack_func, "_task_print_stack")

    WITH_MOD("asyncio.coroutines")
    GET_MOD_ATTR(state->asyncio_iscoroutine_func, "iscoroutine")

    WITH_MOD("traceback")
    GET_MOD_ATTR(state->traceback_extract_stack, "extract_stack")

    PyObject *weak_set;
    WITH_MOD("weakref")
    GET_MOD_ATTR(weak_set, "WeakSet");
    state->non_asyncio_tasks = PyObject_CallNoArgs(weak_set);
    if (state->non_asyncio_tasks == NULL) {
        Py_CLEAR(weak_set);
        goto fail;
    }

    Py_CLEAR(weak_set);
    /* Strong, like it was before gh-91887: an eager task that is not an
       _asyncio.Task is held by this set across its first step, and a set does
       not require the object to be weak-referenceable. */
    state->non_asyncio_eager_tasks = PySet_New(NULL);
    if (state->non_asyncio_eager_tasks == NULL) {
        goto fail;
    }


    /* gh-91887: the per-loop task registry is a set subclass, so a loop's tasks
       stay a set for all_tasks() while the registry also carries the two C-side
       links the sampling profiler walks. */
    if (state->LoopTaskSetType == NULL) {
        /* A real traverse and clear, so loop -> registry -> task -> loop is a
           cycle the collector sees and breaks. */
        PyType_Slot registry_slots[] = {
            {Py_tp_dealloc, (void *)loop_task_registry_dealloc},
            {Py_tp_traverse, (void *)loop_task_registry_traverse},
            {Py_tp_clear, (void *)loop_task_registry_clear},
            {0, NULL},
        };
        PyType_Spec registry_spec = {
            .name = "_asyncio._LoopTaskSet",
            .basicsize = sizeof(LoopTaskSetObject),
            .itemsize = 0,
            .flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC,
            .slots = registry_slots,
        };
        /* A plain object, not a set subclass: the registry's membership is the
           intrusive list, so nothing hashes a Task subclass. */
        state->LoopTaskSetType = (PyTypeObject *)PyType_FromSpec(&registry_spec);
        if (state->LoopTaskSetType == NULL) {
            goto fail;
        }
    }

    state->debug_offsets = &_Py_AsyncioDebug;

    Py_DECREF(module);
    return 0;

fail:
    Py_CLEAR(module);
    return -1;

#undef WITH_MOD
#undef GET_MOD_ATTR
}

PyDoc_STRVAR(module_doc, "Accelerator module for asyncio");

/* Snapshot of everything the registry holds, taken under the interpreter's
 * registry lock with no allocation inside it. */
static PyObject *
registry_snapshot(LoopTaskSetObject *reg)
{
    PyMutex *lock = &reg->lock;
    TaskObj **items = NULL;
    Py_ssize_t cap = 0;
    Py_ssize_t count = 0;
    for (;;) {
        PyMutex_Lock(lock);
        /* Count once and fill with the counted values: the Python list is
           not protected by this lock, so its size can change between the
           count and the fill. */
        Py_ssize_t ntasks = reg->ntasks;
        Py_ssize_t npy = reg->py_tasks != NULL ? PyList_Size(reg->py_tasks) : 0;
        Py_ssize_t n = ntasks + npy;
        if (n <= cap) {
            Py_ssize_t i = 0;
            for (Py_ssize_t k = 0; k < ntasks; k++) {
                Py_INCREF(reg->tasks[k]);
                items[i++] = (TaskObj *)reg->tasks[k];
            }
            if (reg->py_tasks != NULL) {
                for (Py_ssize_t j = 0; j < npy && i < cap; j++) {
                    PyObject *item = PyList_GetItemRef(reg->py_tasks, j);
                    if (item == NULL) {
                        PyErr_Clear();
                        break;
                    }
                    items[i++] = (TaskObj *)item;
                }
            }
            count = i;
            PyMutex_Unlock(lock);
            break;
        }
        PyMutex_Unlock(lock);
        PyMem_Free(items);
        items = PyMem_New(TaskObj *, n);
        if (items == NULL) {
            return PyErr_NoMemory();
        }
        cap = n;
    }
    PyObject *list = PyList_New(count);
    if (list == NULL) {
        for (Py_ssize_t i = 0; i < count; i++) {
            Py_DECREF(items[i]);
        }
        PyMem_Free(items);
        return NULL;
    }
    for (Py_ssize_t i = 0; i < count; i++) {
        PyList_SET_ITEM(list, i, (PyObject *)items[i]);
    }
    PyMem_Free(items);
    return list;
}

/* Claim the destroy-pending report for a task. Returns True if this call is
 * the one that should report it, False if some other path already did. close()
 * uses this instead of disarming _log_destroy_pending, which is the user's
 * opt-out and not ours to reuse for bookkeeping. */
static PyObject *
_asyncio_mark_task_reported(PyObject *module, PyObject *task)
{
    asyncio_state *state = get_asyncio_state(module);
    if (!PyObject_TypeCheck(task, state->TaskType)) {
        /* Not one of ours: the Python path has no flag to set, so let the
           caller report it. */
        Py_RETURN_TRUE;
    }
    int already;
    Py_BEGIN_CRITICAL_SECTION(task);
    already = ((TaskObj *)task)->task_reported;
    ((TaskObj *)task)->task_reported = 1;
    Py_END_CRITICAL_SECTION();
    return PyBool_FromLong(!already);
}

#ifdef HAVE_FORK
/* gh-91887: a forked child inherits every registry of the parent, and with them
 * any lock a thread of the parent was holding when fork() was called. The child
 * has only the forking thread, so those locks are reset here, the way
 * threading and multiprocessing reset theirs through
 * _thread.lock._at_fork_reinit. Lib/asyncio/events.py calls this from its
 * after-in-child hook.
 *
 * Only the locks this module owns are reset. The locks of inherited container
 * objects (the loop's dict, the registry's list) are CPython's general
 * after-fork problem and are not reachable from here. */
static PyObject *
_asyncio_reinit_locks_after_fork(PyObject *module, PyObject *Py_UNUSED(ignored))
{
    PyInterpreterState *interp = _PyInterpreterState_GET();
    _PyMutex_at_fork_reinit(&interp->asyncio_registries_lock);
    PyMutex_Lock(&interp->asyncio_registries_lock);
    struct llist_node *head = &interp->asyncio_registries_head;
    for (struct llist_node *n = head->next; n != head; n = n->next) {
        LoopTaskSetObject *registry = llist_data(n, LoopTaskSetObject, node);
        _PyMutex_at_fork_reinit(&registry->lock);
    }
    PyMutex_Unlock(&interp->asyncio_registries_lock);
    Py_RETURN_NONE;
}
#endif  /* HAVE_FORK */

static PyObject *
_asyncio_pending_tasks(PyObject *module, PyObject *args)
{
    PyObject *loop;
    if (!PyArg_ParseTuple(args, "O:_pending_tasks", &loop)) {
        return NULL;
    }
    asyncio_state *state = get_asyncio_state(module);
    PyObject *registry = registry_for_loop(state, loop, 0);
    if (registry == NULL) {
        if (PyErr_Occurred()) {
            return NULL;
        }
        return PyList_New(0);
    }
    if (registry == Py_None) {
        Py_DECREF(registry);
        return PyList_New(0);
    }
    PyObject *list = registry_snapshot((LoopTaskSetObject *)registry);
    Py_DECREF(registry);
    return list;
}

/* gh-91887: the private Python registration path keeps its tasks in the
 * registry's own list. The list is only ever mutated with the list's own
 * per-object lock (PyList_Append / PyList_SetSlice), never with the registry
 * lock held, because allocation under the registry lock could run a collection
 * and a finalizer that unregisters a task. Returns True if the task was
 * recorded, False if the loop has no registry (the caller then falls back). */
static PyObject *
_asyncio_register_py_task_impl(PyObject *module, PyObject *loop, PyObject *task)
{
    asyncio_state *state = get_asyncio_state(module);
    PyObject *registry = registry_for_loop(state, loop, 1);
    if (registry == NULL) {
        return NULL;
    }
    if (registry == Py_None) {
        Py_DECREF(registry);
        Py_RETURN_FALSE;
    }
    LoopTaskSetObject *reg = (LoopTaskSetObject *)registry;
    PyMutex_Lock(&reg->lock);
    PyObject *py_tasks = reg->py_tasks;
    Py_XINCREF(py_tasks);
    PyMutex_Unlock(&reg->lock);
    Py_DECREF(registry);
    if (py_tasks == NULL) {
        Py_RETURN_FALSE;
    }
    /* Idempotent by identity: the C array dedupes, so the Python list must
       too, or a second registration leaves a reference nothing removes. The
       scan and the append are one step: another thread can be appending to or
       removing from this same list, so the check-then-act has to be atomic on
       the list itself rather than on the registry. */
    int already = 0;
    int rc = 0;
    Py_BEGIN_CRITICAL_SECTION(py_tasks);
    for (Py_ssize_t i = 0, n = PyList_Size(py_tasks); i < n; i++) {
        if (PyList_GetItem(py_tasks, i) == task) {
            already = 1;
            break;
        }
    }
    if (!already) {
        rc = PyList_Append(py_tasks, task);
    }
    Py_END_CRITICAL_SECTION();
    Py_DECREF(py_tasks);
    if (already) {
        Py_RETURN_TRUE;
    }
    if (rc < 0) {
        return NULL;
    }
    Py_RETURN_TRUE;
}

/* Remove a task from the Python path's list by identity, never by equality:
 * list.remove() would call a user __eq__ and could remove the wrong object. */
static PyObject *
_asyncio_unregister_py_task_impl(PyObject *module, PyObject *loop, PyObject *task)
{
    asyncio_state *state = get_asyncio_state(module);
    PyObject *registry = registry_for_loop(state, loop, 0);
    if (registry == NULL) {
        if (PyErr_Occurred()) {
            return NULL;
        }
        Py_RETURN_NONE;
    }
    if (registry == Py_None) {
        Py_DECREF(registry);
        Py_RETURN_FALSE;
    }
    LoopTaskSetObject *reg = (LoopTaskSetObject *)registry;
    PyMutex_Lock(&reg->lock);
    PyObject *py_tasks = reg->py_tasks;
    Py_XINCREF(py_tasks);
    PyMutex_Unlock(&reg->lock);
    Py_DECREF(registry);
    if (py_tasks == NULL) {
        Py_RETURN_FALSE;
    }
    /* True when this call removed the task. The caller falls back to the
       Python-level registry when it did not, so that a task registered there
       is unregistered there too instead of staying in all_tasks() for good. */
    int removed = 0;
    int rc = 0;
    Py_BEGIN_CRITICAL_SECTION(py_tasks);
    for (Py_ssize_t i = 0, n = PyList_Size(py_tasks); i < n; i++) {
        if (PyList_GetItem(py_tasks, i) == task) {
            if (PyList_SetSlice(py_tasks, i, i + 1, NULL) < 0) {
                rc = -1;
            }
            else {
                removed = 1;
            }
            break;
        }
    }
    Py_END_CRITICAL_SECTION();
    Py_DECREF(py_tasks);
    if (rc < 0) {
        return NULL;
    }
    return PyBool_FromLong(removed);
}

/* The supported release hook: a loop implementation that replaces close() must
 * call asyncio.tasks._release_loop_tasks(loop), which lands here. Returns the
 * list of tasks that were still pending so the caller can report them after
 * the release. */
static PyObject *
_asyncio_release_loop_tasks_impl(PyObject *module, PyObject *loop)
{
    asyncio_state *state = get_asyncio_state(module);
    PyObject *registry = registry_for_loop(state, loop, 0);
    if (registry == NULL) {
        if (PyErr_Occurred()) {
            return NULL;
        }
        return PyList_New(0);
    }
    if (registry == Py_None) {
        Py_DECREF(registry);
        return PyList_New(0);
    }
    PyObject *pending = release_registry((LoopTaskSetObject *)registry);
    Py_DECREF(registry);
    return pending;
}

static PyObject *
_asyncio_register_py_task(PyObject *module, PyObject *args)
{
    PyObject *loop, *task;
    if (!PyArg_ParseTuple(args, "OO:_register_py_task", &loop, &task)) {
        return NULL;
    }
    return _asyncio_register_py_task_impl(module, loop, task);
}

static PyObject *
_asyncio_unregister_py_task(PyObject *module, PyObject *args)
{
    PyObject *loop, *task;
    if (!PyArg_ParseTuple(args, "OO:_unregister_py_task", &loop, &task)) {
        return NULL;
    }
    return _asyncio_unregister_py_task_impl(module, loop, task);
}

static PyObject *
_asyncio_release_loop_tasks(PyObject *module, PyObject *args)
{
    PyObject *loop;
    if (!PyArg_ParseTuple(args, "O:_release_loop_tasks", &loop)) {
        return NULL;
    }
    return _asyncio_release_loop_tasks_impl(module, loop);
}

static PyMethodDef asyncio_methods[] = {
    {"_register_py_task", _asyncio_register_py_task, METH_VARARGS, NULL},
    {"_unregister_py_task", _asyncio_unregister_py_task, METH_VARARGS, NULL},
    {"_release_loop_tasks", _asyncio_release_loop_tasks, METH_VARARGS, NULL},
    {"_pending_tasks", _asyncio_pending_tasks, METH_VARARGS, NULL},
    {"_mark_task_reported", _asyncio_mark_task_reported, METH_O, NULL},
#ifdef HAVE_FORK
    {"_reinit_locks_after_fork", _asyncio_reinit_locks_after_fork,
     METH_NOARGS, NULL},
#endif
    _ASYNCIO_CURRENT_TASK_METHODDEF
    _ASYNCIO_GET_EVENT_LOOP_METHODDEF
    _ASYNCIO_GET_RUNNING_LOOP_METHODDEF
    _ASYNCIO__GET_RUNNING_LOOP_METHODDEF
    _ASYNCIO__SET_RUNNING_LOOP_METHODDEF
    _ASYNCIO__REGISTER_TASK_METHODDEF
    _ASYNCIO__REGISTER_EAGER_TASK_METHODDEF
    _ASYNCIO__UNREGISTER_TASK_METHODDEF
    _ASYNCIO__UNREGISTER_EAGER_TASK_METHODDEF
    _ASYNCIO__ENTER_TASK_METHODDEF
    _ASYNCIO__LEAVE_TASK_METHODDEF
    _ASYNCIO__SWAP_CURRENT_TASK_METHODDEF
    _ASYNCIO_ALL_TASKS_METHODDEF
    _ASYNCIO_FUTURE_ADD_TO_AWAITED_BY_METHODDEF
    _ASYNCIO_FUTURE_DISCARD_FROM_AWAITED_BY_METHODDEF
    _ASYNCIO__CLEAR_CACHES_METHODDEF
    {NULL, NULL}
};

static int
module_exec(PyObject *mod)
{
    asyncio_state *state = get_asyncio_state(mod);


#define CREATE_TYPE(m, tp, spec, base)                                  \
    do {                                                                \
        tp = (PyTypeObject *)PyType_FromMetaclass(NULL, m, spec,        \
                                                  (PyObject *)base);    \
        if (tp == NULL) {                                               \
            return -1;                                                  \
        }                                                               \
    } while (0)

    CREATE_TYPE(mod, state->TaskStepMethWrapper_Type, &TaskStepMethWrapper_spec, NULL);
    CREATE_TYPE(mod, state->FutureIterType, &FutureIter_spec, NULL);
    CREATE_TYPE(mod, state->FutureType, &Future_spec, NULL);
    CREATE_TYPE(mod, state->TaskType, &Task_spec, state->FutureType);

#undef CREATE_TYPE

    if (PyModule_AddType(mod, state->FutureType) < 0) {
        return -1;
    }

    if (PyModule_AddType(mod, state->TaskType) < 0) {
        return -1;
    }
    // Must be done after types are added to avoid a circular dependency
    if (module_init(state) < 0) {
        return -1;
    }

    return 0;
}

static struct PyModuleDef_Slot module_slots[] = {
    _Py_ABI_SLOT,
    {Py_mod_exec, module_exec},
    {Py_mod_multiple_interpreters, Py_MOD_PER_INTERPRETER_GIL_SUPPORTED},
    {Py_mod_gil, Py_MOD_GIL_NOT_USED},
    {0, NULL},
};

static struct PyModuleDef _asynciomodule = {
    .m_base = PyModuleDef_HEAD_INIT,
    .m_name = "_asyncio",
    .m_doc = module_doc,
    .m_size = sizeof(asyncio_state),
    .m_methods = asyncio_methods,
    .m_slots = module_slots,
    .m_traverse = module_traverse,
    .m_clear = module_clear,
    .m_free = module_free,
};

PyMODINIT_FUNC
PyInit__asyncio(void)
{
    return PyModuleDef_Init(&_asynciomodule);
}
