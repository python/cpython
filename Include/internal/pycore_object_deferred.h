#ifndef Py_INTERNAL_OBJECT_DEFERRED_H
#define Py_INTERNAL_OBJECT_DEFERRED_H

#ifdef __cplusplus
extern "C" {
#endif

#include "pycore_gc.h"

#ifndef Py_BUILD_CORE
#  error "this header requires Py_BUILD_CORE define"
#endif

// Mark an object as supporting deferred reference counting. This is a no-op
// in the default (with GIL) build. Objects that use deferred reference
// counting should be tracked by the GC so that they are eventually collected.
extern void _PyObject_SetDeferredRefcount(PyObject *op);

// Track an untracked GC object and enable deferred reference counting on it
// in a single atomic step, so that it is never observed as deferred but
// untracked, or tracked but not yet deferred.  Returns 1 if this call
// enabled deferred reference counting, 0 if it was already enabled.  Only
// use this on objects that are safe to track, such as exact tuples and
// frozensets that were untracked as an optimization.  This is a no-op in
// the default (with GIL) build.
extern int _PyObject_TrackAndEnableDeferredRefcount(PyObject *op);

static inline int
_PyObject_HasDeferredRefcount(PyObject *op)
{
#ifdef Py_GIL_DISABLED
    return _PyObject_HAS_GC_BITS(op, _PyGC_BITS_DEFERRED);
#else
    return 0;
#endif
}

#ifdef __cplusplus
}
#endif
#endif  // !Py_INTERNAL_OBJECT_DEFERRED_H
