// Error handling definitions

#ifndef Py_ERRORS_H
#define Py_ERRORS_H
#ifdef __cplusplus
extern "C" {
#endif

PyAPI_FUNC(void) PyErr_SetNone(PyObject *);
PyAPI_FUNC(void) PyErr_SetObject(PyObject *, PyObject *);
PyAPI_FUNC(void) PyErr_SetString(
    PyObject *exception,
    const char *string   /* decoded from utf-8 */
    );
PyAPI_FUNC(PyObject *) PyErr_Occurred(void);
PyAPI_FUNC(void) PyErr_Clear(void);
PyAPI_FUNC(void) PyErr_Fetch(PyObject **, PyObject **, PyObject **);
PyAPI_FUNC(void) PyErr_Restore(PyObject *, PyObject *, PyObject *);
PyAPI_FUNC(PyObject *) PyErr_GetRaisedException(void);
PyAPI_FUNC(void) PyErr_SetRaisedException(PyObject *);
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= _Py_PACK_VERSION(3, 11)
PyAPI_FUNC(PyObject*) PyErr_GetHandledException(void);
PyAPI_FUNC(void) PyErr_SetHandledException(PyObject *);
#endif
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03030000
PyAPI_FUNC(void) PyErr_GetExcInfo(PyObject **, PyObject **, PyObject **);
PyAPI_FUNC(void) PyErr_SetExcInfo(PyObject *, PyObject *, PyObject *);
#endif

/* Defined in Python/pylifecycle.c

   The Py_FatalError() function is replaced with a macro which logs
   automatically the name of the current function, unless the Py_LIMITED_API
   macro is defined. */
PyAPI_FUNC(void) _Py_NO_RETURN Py_FatalError(const char *message);

/* Error testing and normalization */
PyAPI_FUNC(int) PyErr_GivenExceptionMatches(PyObject *, PyObject *);
PyAPI_FUNC(int) PyErr_ExceptionMatches(PyObject *);
PyAPI_FUNC(void) PyErr_NormalizeException(PyObject**, PyObject**, PyObject**);

/* Traceback manipulation (PEP 3134) */
PyAPI_FUNC(int) PyException_SetTraceback(PyObject *, PyObject *);
PyAPI_FUNC(PyObject *) PyException_GetTraceback(PyObject *);

/* Cause manipulation (PEP 3134) */
PyAPI_FUNC(PyObject *) PyException_GetCause(PyObject *);
PyAPI_FUNC(void) PyException_SetCause(PyObject *, PyObject *);

/* Context manipulation (PEP 3134) */
PyAPI_FUNC(PyObject *) PyException_GetContext(PyObject *);
PyAPI_FUNC(void) PyException_SetContext(PyObject *, PyObject *);


PyAPI_FUNC(PyObject *) PyException_GetArgs(PyObject *);
PyAPI_FUNC(void) PyException_SetArgs(PyObject *, PyObject *);

/* */

#define PyExceptionClass_Check(x)                                       \
    (PyType_Check((x)) &&                                               \
     PyType_FastSubclass((PyTypeObject*)(x), Py_TPFLAGS_BASE_EXC_SUBCLASS))

#define PyExceptionInstance_Check(x)                    \
    PyType_FastSubclass(Py_TYPE(x), Py_TPFLAGS_BASE_EXC_SUBCLASS)

PyAPI_FUNC(const char *) PyExceptionClass_Name(PyObject *);

#define PyExceptionInstance_Class(x) _PyObject_CAST(Py_TYPE(x))

#define _PyBaseExceptionGroup_Check(x)                   \
    PyObject_TypeCheck((x), (PyTypeObject *)PyExc_BaseExceptionGroup)

/* Predefined exceptions */

#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 < _Py_PACK_VERSION(3, 16)

PyAPI_DATA(PyObject *) PyExc_BaseException;
PyAPI_DATA(PyObject *) PyExc_Exception;
PyAPI_DATA(PyObject *) PyExc_BaseExceptionGroup;
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03050000
PyAPI_DATA(PyObject *) PyExc_StopAsyncIteration;
#endif
PyAPI_DATA(PyObject *) PyExc_StopIteration;
PyAPI_DATA(PyObject *) PyExc_GeneratorExit;
PyAPI_DATA(PyObject *) PyExc_ArithmeticError;
PyAPI_DATA(PyObject *) PyExc_LookupError;

PyAPI_DATA(PyObject *) PyExc_AssertionError;
PyAPI_DATA(PyObject *) PyExc_AttributeError;
PyAPI_DATA(PyObject *) PyExc_BufferError;
PyAPI_DATA(PyObject *) PyExc_EOFError;
PyAPI_DATA(PyObject *) PyExc_FloatingPointError;
PyAPI_DATA(PyObject *) PyExc_OSError;
PyAPI_DATA(PyObject *) PyExc_ImportError;
#if !defined(Py_LIMITED_API)
PyAPI_DATA(PyObject *) PyExc_ImportCycleError;
#endif
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03060000
PyAPI_DATA(PyObject *) PyExc_ModuleNotFoundError;
#endif
PyAPI_DATA(PyObject *) PyExc_IndexError;
PyAPI_DATA(PyObject *) PyExc_KeyError;
PyAPI_DATA(PyObject *) PyExc_KeyboardInterrupt;
PyAPI_DATA(PyObject *) PyExc_MemoryError;
PyAPI_DATA(PyObject *) PyExc_NameError;
PyAPI_DATA(PyObject *) PyExc_OverflowError;
PyAPI_DATA(PyObject *) PyExc_RuntimeError;
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03050000
PyAPI_DATA(PyObject *) PyExc_RecursionError;
#endif
PyAPI_DATA(PyObject *) PyExc_NotImplementedError;
PyAPI_DATA(PyObject *) PyExc_SyntaxError;
PyAPI_DATA(PyObject *) PyExc_IndentationError;
PyAPI_DATA(PyObject *) PyExc_TabError;
PyAPI_DATA(PyObject *) PyExc_ReferenceError;
PyAPI_DATA(PyObject *) PyExc_SystemError;
PyAPI_DATA(PyObject *) PyExc_SystemExit;
PyAPI_DATA(PyObject *) PyExc_TypeError;
PyAPI_DATA(PyObject *) PyExc_UnboundLocalError;
PyAPI_DATA(PyObject *) PyExc_UnicodeError;
PyAPI_DATA(PyObject *) PyExc_UnicodeEncodeError;
PyAPI_DATA(PyObject *) PyExc_UnicodeDecodeError;
PyAPI_DATA(PyObject *) PyExc_UnicodeTranslateError;
PyAPI_DATA(PyObject *) PyExc_ValueError;
PyAPI_DATA(PyObject *) PyExc_ZeroDivisionError;

#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03030000
PyAPI_DATA(PyObject *) PyExc_BlockingIOError;
PyAPI_DATA(PyObject *) PyExc_BrokenPipeError;
PyAPI_DATA(PyObject *) PyExc_ChildProcessError;
PyAPI_DATA(PyObject *) PyExc_ConnectionError;
PyAPI_DATA(PyObject *) PyExc_ConnectionAbortedError;
PyAPI_DATA(PyObject *) PyExc_ConnectionRefusedError;
PyAPI_DATA(PyObject *) PyExc_ConnectionResetError;
PyAPI_DATA(PyObject *) PyExc_FileExistsError;
PyAPI_DATA(PyObject *) PyExc_FileNotFoundError;
PyAPI_DATA(PyObject *) PyExc_InterruptedError;
PyAPI_DATA(PyObject *) PyExc_IsADirectoryError;
PyAPI_DATA(PyObject *) PyExc_NotADirectoryError;
PyAPI_DATA(PyObject *) PyExc_PermissionError;
PyAPI_DATA(PyObject *) PyExc_ProcessLookupError;
PyAPI_DATA(PyObject *) PyExc_TimeoutError;
#endif


/* Compatibility aliases */
PyAPI_DATA(PyObject *) PyExc_EnvironmentError;
PyAPI_DATA(PyObject *) PyExc_IOError;
#ifdef MS_WINDOWS
PyAPI_DATA(PyObject *) PyExc_WindowsError;
#endif

/* Predefined warning categories */
PyAPI_DATA(PyObject *) PyExc_Warning;
PyAPI_DATA(PyObject *) PyExc_UserWarning;
PyAPI_DATA(PyObject *) PyExc_DeprecationWarning;
PyAPI_DATA(PyObject *) PyExc_PendingDeprecationWarning;
PyAPI_DATA(PyObject *) PyExc_SyntaxWarning;
PyAPI_DATA(PyObject *) PyExc_RuntimeWarning;
PyAPI_DATA(PyObject *) PyExc_FutureWarning;
PyAPI_DATA(PyObject *) PyExc_ImportWarning;
PyAPI_DATA(PyObject *) PyExc_UnicodeWarning;
PyAPI_DATA(PyObject *) PyExc_BytesWarning;
PyAPI_DATA(PyObject *) PyExc_EncodingWarning;
PyAPI_DATA(PyObject *) PyExc_ResourceWarning;

#else

#define PyExc_ArithmeticError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ArithmeticError))
#define PyExc_AssertionError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_AssertionError))
#define PyExc_AttributeError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_AttributeError))
#define PyExc_BaseException (Py_GetConstantBorrowed(Py_CONSTANT_Exc_BaseException))
#define PyExc_BaseExceptionGroup (Py_GetConstantBorrowed(Py_CONSTANT_Exc_BaseExceptionGroup))
#define PyExc_BlockingIOError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_BlockingIOError))
#define PyExc_BrokenPipeError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_BrokenPipeError))
#define PyExc_BufferError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_BufferError))
#define PyExc_BytesWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_BytesWarning))
#define PyExc_ChildProcessError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ChildProcessError))
#define PyExc_ConnectionAbortedError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ConnectionAbortedError))
#define PyExc_ConnectionError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ConnectionError))
#define PyExc_ConnectionRefusedError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ConnectionRefusedError))
#define PyExc_ConnectionResetError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ConnectionResetError))
#define PyExc_DeprecationWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_DeprecationWarning))
#define PyExc_EOFError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_EOFError))
#define PyExc_EncodingWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_EncodingWarning))
#define PyExc_Exception (Py_GetConstantBorrowed(Py_CONSTANT_Exc_Exception))
#define PyExc_FileExistsError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_FileExistsError))
#define PyExc_FileNotFoundError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_FileNotFoundError))
#define PyExc_FloatingPointError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_FloatingPointError))
#define PyExc_FutureWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_FutureWarning))
#define PyExc_GeneratorExit (Py_GetConstantBorrowed(Py_CONSTANT_Exc_GeneratorExit))
#define PyExc_ImportError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ImportError))
#define PyExc_ImportWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ImportWarning))
#define PyExc_IndentationError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_IndentationError))
#define PyExc_IndexError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_IndexError))
#define PyExc_InterruptedError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_InterruptedError))
#define PyExc_IsADirectoryError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_IsADirectoryError))
#define PyExc_KeyError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_KeyError))
#define PyExc_KeyboardInterrupt (Py_GetConstantBorrowed(Py_CONSTANT_Exc_KeyboardInterrupt))
#define PyExc_LookupError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_LookupError))
#define PyExc_MemoryError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_MemoryError))
#define PyExc_ModuleNotFoundError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ModuleNotFoundError))
#define PyExc_NameError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_NameError))
#define PyExc_NotADirectoryError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_NotADirectoryError))
#define PyExc_NotImplementedError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_NotImplementedError))
#define PyExc_OSError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_OSError))
#define PyExc_OverflowError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_OverflowError))
#define PyExc_PendingDeprecationWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_PendingDeprecationWarning))
#define PyExc_PermissionError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_PermissionError))
#define PyExc_ProcessLookupError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ProcessLookupError))
#define PyExc_RecursionError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_RecursionError))
#define PyExc_ReferenceError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ReferenceError))
#define PyExc_ResourceWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ResourceWarning))
#define PyExc_RuntimeError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_RuntimeError))
#define PyExc_RuntimeWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_RuntimeWarning))
#define PyExc_StopAsyncIteration (Py_GetConstantBorrowed(Py_CONSTANT_Exc_StopAsyncIteration))
#define PyExc_StopIteration (Py_GetConstantBorrowed(Py_CONSTANT_Exc_StopIteration))
#define PyExc_SyntaxError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_SyntaxError))
#define PyExc_SyntaxWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_SyntaxWarning))
#define PyExc_SystemError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_SystemError))
#define PyExc_SystemExit (Py_GetConstantBorrowed(Py_CONSTANT_Exc_SystemExit))
#define PyExc_TabError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_TabError))
#define PyExc_TimeoutError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_TimeoutError))
#define PyExc_TypeError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_TypeError))
#define PyExc_UnboundLocalError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_UnboundLocalError))
#define PyExc_UnicodeDecodeError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_UnicodeDecodeError))
#define PyExc_UnicodeEncodeError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_UnicodeEncodeError))
#define PyExc_UnicodeError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_UnicodeError))
#define PyExc_UnicodeTranslateError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_UnicodeTranslateError))
#define PyExc_UnicodeWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_UnicodeWarning))
#define PyExc_UserWarning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_UserWarning))
#define PyExc_ValueError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ValueError))
#define PyExc_Warning (Py_GetConstantBorrowed(Py_CONSTANT_Exc_Warning))
#define PyExc_ZeroDivisionError (Py_GetConstantBorrowed(Py_CONSTANT_Exc_ZeroDivisionError))

#define PyExc_EnvironmentError PyExc_OSError
#define PyExc_IOError PyExc_OSError
#ifdef MS_WINDOWS
#define PyExc_WindowsError PyExc_OSError
#endif

#endif  // limited API < 3.16

/* Convenience functions */

PyAPI_FUNC(int) PyErr_BadArgument(void);
PyAPI_FUNC(PyObject *) PyErr_NoMemory(void);
PyAPI_FUNC(PyObject *) PyErr_SetFromErrno(PyObject *);
PyAPI_FUNC(PyObject *) PyErr_SetFromErrnoWithFilenameObject(
    PyObject *, PyObject *);
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03040000
PyAPI_FUNC(PyObject *) PyErr_SetFromErrnoWithFilenameObjects(
    PyObject *, PyObject *, PyObject *);
#endif
PyAPI_FUNC(PyObject *) PyErr_SetFromErrnoWithFilename(
    PyObject *exc,
    const char *filename   /* decoded from the filesystem encoding */
    );

PyAPI_FUNC(PyObject *) PyErr_Format(
    PyObject *exception,
    const char *format,   /* ASCII-encoded string  */
    ...
    );
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03050000
PyAPI_FUNC(PyObject *) PyErr_FormatV(
    PyObject *exception,
    const char *format,
    va_list vargs);
#endif

#ifdef MS_WINDOWS
PyAPI_FUNC(PyObject *) PyErr_SetFromWindowsErrWithFilename(
    int ierr,
    const char *filename        /* decoded from the filesystem encoding */
    );
PyAPI_FUNC(PyObject *) PyErr_SetFromWindowsErr(int);
PyAPI_FUNC(PyObject *) PyErr_SetExcFromWindowsErrWithFilenameObject(
    PyObject *,int, PyObject *);
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03040000
PyAPI_FUNC(PyObject *) PyErr_SetExcFromWindowsErrWithFilenameObjects(
    PyObject *,int, PyObject *, PyObject *);
#endif
PyAPI_FUNC(PyObject *) PyErr_SetExcFromWindowsErrWithFilename(
    PyObject *exc,
    int ierr,
    const char *filename        /* decoded from the filesystem encoding */
    );
PyAPI_FUNC(PyObject *) PyErr_SetExcFromWindowsErr(PyObject *, int);
#endif /* MS_WINDOWS */

#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03060000
PyAPI_FUNC(PyObject *) PyErr_SetImportErrorSubclass(PyObject *, PyObject *,
    PyObject *, PyObject *);
#endif
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= 0x03030000
PyAPI_FUNC(PyObject *) PyErr_SetImportError(PyObject *, PyObject *,
    PyObject *);
#endif

/* Export the old function so that the existing API remains available: */
PyAPI_FUNC(void) PyErr_BadInternalCall(void);
PyAPI_FUNC(void) _PyErr_BadInternalCall(const char *filename, int lineno);
/* Mask the old API with a call to the new API for code compiled under
   Python 2.0: */
#define PyErr_BadInternalCall() _PyErr_BadInternalCall(__FILE__, __LINE__)

/* Function to create a new exception */
PyAPI_FUNC(PyObject *) PyErr_NewException(
    const char *name, PyObject *base, PyObject *dict);
PyAPI_FUNC(PyObject *) PyErr_NewExceptionWithDoc(
    const char *name, const char *doc, PyObject *base, PyObject *dict);
PyAPI_FUNC(void) PyErr_WriteUnraisable(PyObject *);


/* In signalmodule.c */
PyAPI_FUNC(int) PyErr_CheckSignals(void);
PyAPI_FUNC(void) PyErr_SetInterrupt(void);
#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 >= _Py_PACK_VERSION(3, 10)
PyAPI_FUNC(int) PyErr_SetInterruptEx(int signum);
#endif

/* Support for adding program text to SyntaxErrors */
PyAPI_FUNC(void) PyErr_SyntaxLocation(
    const char *filename,       /* decoded from the filesystem encoding */
    int lineno);
PyAPI_FUNC(void) PyErr_SyntaxLocationEx(
    const char *filename,       /* decoded from the filesystem encoding */
    int lineno,
    int col_offset);
PyAPI_FUNC(PyObject *) PyErr_ProgramText(
    const char *filename,       /* decoded from the filesystem encoding */
    int lineno);

/* The following functions are used to create and modify unicode
   exceptions from C */

/* create a UnicodeDecodeError object */
PyAPI_FUNC(PyObject *) PyUnicodeDecodeError_Create(
    const char *encoding,       /* UTF-8 encoded string */
    const char *object,
    Py_ssize_t length,
    Py_ssize_t start,
    Py_ssize_t end,
    const char *reason          /* UTF-8 encoded string */
    );

/* get the encoding attribute */
PyAPI_FUNC(PyObject *) PyUnicodeEncodeError_GetEncoding(PyObject *);
PyAPI_FUNC(PyObject *) PyUnicodeDecodeError_GetEncoding(PyObject *);

/* get the object attribute */
PyAPI_FUNC(PyObject *) PyUnicodeEncodeError_GetObject(PyObject *);
PyAPI_FUNC(PyObject *) PyUnicodeDecodeError_GetObject(PyObject *);
PyAPI_FUNC(PyObject *) PyUnicodeTranslateError_GetObject(PyObject *);

/* get the value of the start attribute (the int * may not be NULL)
   return 0 on success, -1 on failure */
PyAPI_FUNC(int) PyUnicodeEncodeError_GetStart(PyObject *, Py_ssize_t *);
PyAPI_FUNC(int) PyUnicodeDecodeError_GetStart(PyObject *, Py_ssize_t *);
PyAPI_FUNC(int) PyUnicodeTranslateError_GetStart(PyObject *, Py_ssize_t *);

/* assign a new value to the start attribute
   return 0 on success, -1 on failure */
PyAPI_FUNC(int) PyUnicodeEncodeError_SetStart(PyObject *, Py_ssize_t);
PyAPI_FUNC(int) PyUnicodeDecodeError_SetStart(PyObject *, Py_ssize_t);
PyAPI_FUNC(int) PyUnicodeTranslateError_SetStart(PyObject *, Py_ssize_t);

/* get the value of the end attribute (the int *may not be NULL)
 return 0 on success, -1 on failure */
PyAPI_FUNC(int) PyUnicodeEncodeError_GetEnd(PyObject *, Py_ssize_t *);
PyAPI_FUNC(int) PyUnicodeDecodeError_GetEnd(PyObject *, Py_ssize_t *);
PyAPI_FUNC(int) PyUnicodeTranslateError_GetEnd(PyObject *, Py_ssize_t *);

/* assign a new value to the end attribute
   return 0 on success, -1 on failure */
PyAPI_FUNC(int) PyUnicodeEncodeError_SetEnd(PyObject *, Py_ssize_t);
PyAPI_FUNC(int) PyUnicodeDecodeError_SetEnd(PyObject *, Py_ssize_t);
PyAPI_FUNC(int) PyUnicodeTranslateError_SetEnd(PyObject *, Py_ssize_t);

/* get the value of the reason attribute */
PyAPI_FUNC(PyObject *) PyUnicodeEncodeError_GetReason(PyObject *);
PyAPI_FUNC(PyObject *) PyUnicodeDecodeError_GetReason(PyObject *);
PyAPI_FUNC(PyObject *) PyUnicodeTranslateError_GetReason(PyObject *);

/* assign a new value to the reason attribute
   return 0 on success, -1 on failure */
PyAPI_FUNC(int) PyUnicodeEncodeError_SetReason(
    PyObject *exc,
    const char *reason          /* UTF-8 encoded string */
    );
PyAPI_FUNC(int) PyUnicodeDecodeError_SetReason(
    PyObject *exc,
    const char *reason          /* UTF-8 encoded string */
    );
PyAPI_FUNC(int) PyUnicodeTranslateError_SetReason(
    PyObject *exc,
    const char *reason          /* UTF-8 encoded string */
    );

PyAPI_FUNC(int) PyOS_snprintf(char *str, size_t size, const char  *format, ...)
                        Py_GCC_ATTRIBUTE((format(printf, 3, 4)));
PyAPI_FUNC(int) PyOS_vsnprintf(char *str, size_t size, const char  *format, va_list va)
                        Py_GCC_ATTRIBUTE((format(printf, 3, 0)));

#ifndef Py_LIMITED_API
#  define Py_CPYTHON_ERRORS_H
#  include "cpython/pyerrors.h"
#  undef Py_CPYTHON_ERRORS_H
#endif

#ifdef __cplusplus
}
#endif
#endif /* !Py_ERRORS_H */
