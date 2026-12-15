#ifndef Py_INTERNAL_SCRATCH_H
#define Py_INTERNAL_SCRATCH_H
#ifdef __cplusplus
extern "C" {
#endif

#ifndef Py_BUILD_CORE
#  error "this header requires Py_BUILD_CORE define"
#endif

/* Small scratch buffers.

   A scratch buffer is a temporary array which does not outlive the function
   using it.  If the requested size fits into a fixed-size array on the C
   stack, that array is used; otherwise the buffer is allocated on the heap
   with PyMem_Malloc().  This avoids a heap allocation in the common case of
   a small buffer, while still supporting arbitrary sizes.

   Usage:

       _Py_SCRATCH_DECLARE(digit, tmp, 8);

       if (_Py_SCRATCH_ALLOC(tmp, n) == NULL) {
           return NULL;  // MemoryError is set
       }
       ... use tmp[0] ... tmp[n-1] ...
       _Py_SCRATCH_FREE(tmp);

   _Py_SCRATCH_FREE() can be called before _Py_SCRATCH_ALLOC() and after a
   failed _Py_SCRATCH_ALLOC(), so it can be used in a common error path.

   The fixed size should be small: the array uses C stack space in every
   active call of the function, also when the heap is used.  Take extra care
   in functions which can be called recursively. */

/* Declare the scratch buffer NAME with room for FIXED_SIZE items of type TYPE
   on the C stack. */
#define _Py_SCRATCH_DECLARE(TYPE, NAME, FIXED_SIZE) \
    TYPE NAME##_static[FIXED_SIZE]; \
    TYPE *NAME = NAME##_static

static inline void *
_Py_scratch_alloc(void *static_buf, size_t static_size,
                  size_t size, size_t itemsize)
{
    if (size <= static_size) {
        return static_buf;
    }
    if (size > (size_t)PY_SSIZE_T_MAX / itemsize) {
        return PyErr_NoMemory();
    }
    void *buf = PyMem_Malloc(size * itemsize);
    if (buf == NULL) {
        return PyErr_NoMemory();
    }
    return buf;
}

/* Make the scratch buffer NAME large enough for SIZE items.  Evaluate to
   NAME, or to NULL with MemoryError set if the allocation failed.  The
   items are not initialized. */
#define _Py_SCRATCH_ALLOC(NAME, SIZE) \
    (NAME = _Py_scratch_alloc(NAME##_static, \
                              Py_ARRAY_LENGTH(NAME##_static), \
                              (size_t)(SIZE), sizeof(NAME##_static[0])))

/* Release the scratch buffer NAME. */
#define _Py_SCRATCH_FREE(NAME) \
    do { \
        if (NAME != NAME##_static) { \
            PyMem_Free(NAME); \
        } \
    } while (0)

#ifdef __cplusplus
}
#endif
#endif  // !Py_INTERNAL_SCRATCH_H
