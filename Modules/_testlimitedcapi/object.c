#include "pyconfig.h"   // Py_GIL_DISABLED
// Need limited C API version 3.16 for Py_GetConstant() values
#  define Py_LIMITED_API 0x03100000

#include "parts.h"
#include "util.h"


/* Test Py_GetConstant() */
static PyObject *
get_constant(PyObject *Py_UNUSED(module), PyObject *args)
{
    int constant_id;
    if (!PyArg_ParseTuple(args, "i", &constant_id)) {
        return NULL;
    }

    PyObject *obj = Py_GetConstant(constant_id);
    if (obj == NULL) {
        assert(PyErr_Occurred());
        return NULL;
    }
    return obj;
}


/* Test Py_GetConstantBorrowed() */
static PyObject *
get_constant_borrowed(PyObject *Py_UNUSED(module), PyObject *args)
{
    int constant_id;
    if (!PyArg_ParseTuple(args, "i", &constant_id)) {
        return NULL;
    }

    PyObject *obj = Py_GetConstantBorrowed(constant_id);
    if (obj == NULL) {
        assert(PyErr_Occurred());
        return NULL;
    }
    return Py_NewRef(obj);
}


/* Test constants */
static PyObject *
test_constants(PyObject *Py_UNUSED(module), PyObject *Py_UNUSED(args))
{
    // Test that implementation of constants in the limited C API:
    // check that the C code compiles.
    //
    // Test also that constants and Py_GetConstant() return the same
    // objects.
    assert(Py_None == Py_GetConstant(Py_CONSTANT_NONE));
    assert(Py_False == Py_GetConstant(Py_CONSTANT_FALSE));
    assert(Py_True == Py_GetConstant(Py_CONSTANT_TRUE));
    assert(Py_Ellipsis == Py_GetConstant(Py_CONSTANT_ELLIPSIS));
    assert(Py_NotImplemented == Py_GetConstant(Py_CONSTANT_NOT_IMPLEMENTED));
    // Other constants are tested in test_capi.test_object
    Py_RETURN_NONE;
}


static PyObject *
_test_incref(PyObject *ob)
{
    return Py_NewRef(ob);
}

static PyObject *
test_xincref_doesnt_leak(PyObject *ob, PyObject *Py_UNUSED(ignored))
{
    PyObject *obj = PyLong_FromLong(0);
    Py_XINCREF(_test_incref(obj));
    Py_DECREF(obj);
    Py_DECREF(obj);
    Py_DECREF(obj);
    Py_RETURN_NONE;
}


static PyObject *
test_incref_doesnt_leak(PyObject *ob, PyObject *Py_UNUSED(ignored))
{
    PyObject *obj = PyLong_FromLong(0);
    Py_INCREF(_test_incref(obj));
    Py_DECREF(obj);
    Py_DECREF(obj);
    Py_DECREF(obj);
    Py_RETURN_NONE;
}


static PyObject *
test_xdecref_doesnt_leak(PyObject *ob, PyObject *Py_UNUSED(ignored))
{
    Py_XDECREF(PyLong_FromLong(0));
    Py_RETURN_NONE;
}


static PyObject *
test_decref_doesnt_leak(PyObject *ob, PyObject *Py_UNUSED(ignored))
{
    Py_DECREF(PyLong_FromLong(0));
    Py_RETURN_NONE;
}


static PyObject *
test_incref_decref_API(PyObject *ob, PyObject *Py_UNUSED(ignored))
{
    PyObject *obj = PyLong_FromLong(0);
    Py_IncRef(obj);
    Py_DecRef(obj);
    Py_DecRef(obj);
    Py_RETURN_NONE;
}


// Test Py_CLEAR() macro
static PyObject*
test_py_clear(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    // simple case with a variable
    PyObject *obj = PyList_New(0);
    if (obj == NULL) {
        return NULL;
    }
    Py_CLEAR(obj);
    assert(obj == NULL);

    // gh-98724: complex case, Py_CLEAR() argument has a side effect
    PyObject* array[1];
    array[0] = PyList_New(0);
    if (array[0] == NULL) {
        return NULL;
    }

    PyObject **p = array;
    Py_CLEAR(*p++);
    assert(array[0] == NULL);
    assert(p == array + 1);

    Py_RETURN_NONE;
}


// Test Py_SETREF() and Py_XSETREF() macros, similar to test_py_clear()
static PyObject*
test_py_setref(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    // Py_SETREF() simple case with a variable
    PyObject *obj = PyList_New(0);
    if (obj == NULL) {
        return NULL;
    }
    Py_SETREF(obj, NULL);
    assert(obj == NULL);

    // Py_XSETREF() simple case with a variable
    PyObject *obj2 = PyList_New(0);
    if (obj2 == NULL) {
        return NULL;
    }
    Py_XSETREF(obj2, NULL);
    assert(obj2 == NULL);
    // test Py_XSETREF() when the argument is NULL
    Py_XSETREF(obj2, NULL);
    assert(obj2 == NULL);

    // gh-98724: complex case, Py_SETREF() argument has a side effect
    PyObject* array[1];
    array[0] = PyList_New(0);
    if (array[0] == NULL) {
        return NULL;
    }

    PyObject **p = array;
    Py_SETREF(*p++, NULL);
    assert(array[0] == NULL);
    assert(p == array + 1);

    // gh-98724: complex case, Py_XSETREF() argument has a side effect
    PyObject* array2[1];
    array2[0] = PyList_New(0);
    if (array2[0] == NULL) {
        return NULL;
    }

    PyObject **p2 = array2;
    Py_XSETREF(*p2++, NULL);
    assert(array2[0] == NULL);
    assert(p2 == array2 + 1);

    // test Py_XSETREF() when the argument is NULL
    p2 = array2;
    Py_XSETREF(*p2++, NULL);
    assert(array2[0] == NULL);
    assert(p2 == array2 + 1);

    Py_RETURN_NONE;
}


#define TEST_REFCOUNT() \
    do { \
        PyObject *obj = PyList_New(0); \
        if (obj == NULL) { \
            return NULL; \
        } \
        assert(Py_REFCNT(obj) == 1); \
        \
        /* test Py_NewRef() */ \
        PyObject *ref = Py_NewRef(obj); \
        assert(ref == obj); \
        assert(Py_REFCNT(obj) == 2); \
        Py_DECREF(ref); \
        \
        /* test Py_XNewRef() */ \
        PyObject *xref = Py_XNewRef(obj); \
        assert(xref == obj); \
        assert(Py_REFCNT(obj) == 2); \
        Py_DECREF(xref); \
        \
        assert(Py_XNewRef(NULL) == NULL); \
        \
        Py_DECREF(obj); \
        Py_RETURN_NONE; \
    } while (0)


// Test Py_NewRef() and Py_XNewRef() macros
static PyObject*
test_refcount_macros(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    TEST_REFCOUNT();
}


// Test Py_MIN(), Py_MAX() and Py_ABS() macros.
// On GCC/clang, they are implemented as a statement expression to only
// evaluate each argument only once.
static PyObject*
test_min_max_abs_macros(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    int x = 5, y = 7, z = -11;

    // Simple usage
    assert(Py_MIN(x, y) == 5);
    assert(Py_MAX(x, y) == 7);
    assert(Py_ABS(z) == 11);

    // Combined macros
    assert(Py_MIN(x, Py_MIN(y, z)) == -11);
    assert(Py_MAX(x, Py_MAX(y, z)) == 7);
    assert(Py_MIN(x, Py_MAX(y, z)) == 5);
    assert(Py_MAX(x, Py_MIN(y, z)) == 5);
    assert(Py_ABS(Py_ABS(z)) == 11);

    // A few more tests
    assert(Py_MIN(2, Py_MIN(6, 12)) == 2);
    assert(Py_MAX(2, Py_MAX(6, 12)) == 12);
    assert(Py_MIN(2, Py_MAX(6, 12)) == 2);
    assert(Py_MAX(2, Py_MIN(6, 12)) == 6);
    assert(Py_MIN(Py_MIN(2, 6), 12) == 2);
    assert(Py_MAX(Py_MAX(2, 6), 12) == 12);
    assert(Py_MIN(Py_MAX(2, 6), 12) == 6);
    assert(Py_MAX(Py_MIN(2, 6), 12) == 12);
    assert(Py_ABS(Py_ABS(12)) == 12);
    assert(Py_ABS(Py_ABS(12)) == 12);

    // Integer limits
    assert(Py_MIN(123, INT_MIN) == INT_MIN);
    assert(Py_MAX(123, INT_MAX) == INT_MAX);
    assert(Py_ABS(INT_MAX) == INT_MAX);
    // Do not tests Py_ABS(INT_MIN), since the behavior is documented.
    // This limitation is documented in Py_ABS() documentation.

#if ((defined(__GNUC__) || defined(__clang__)) \
     && defined(_Py_TYPEOF) && !defined(__cplusplus))
    // Check that arguments are only evaluated once
    int a = 5, b = 7, c = -11;
    assert(Py_MIN(++a, ++b) == 6);
    assert(a == 6);
    assert(b == 8);
    assert(Py_MAX(++a, ++b) == 9);
    assert(a == 7);
    assert(b == 9);
    assert(Py_ABS(--c) == 12);
    assert(c == -12);
#endif

    Py_RETURN_NONE;
}

#undef Py_NewRef
#undef Py_XNewRef

// Test Py_NewRef() and Py_XNewRef() functions, after undefining macros.
static PyObject*
test_refcount_funcs(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    TEST_REFCOUNT();
}


// Test Py_Is() function
#define TEST_PY_IS() \
    do { \
        PyObject *o_none = Py_None; \
        PyObject *o_true = Py_True; \
        PyObject *o_false = Py_False; \
        PyObject *obj = PyList_New(0); \
        if (obj == NULL) { \
            return NULL; \
        } \
        \
        /* test Py_Is() */ \
        assert(Py_Is(obj, obj)); \
        assert(!Py_Is(obj, o_none)); \
        \
        /* test Py_None */ \
        assert(Py_Is(o_none, o_none)); \
        assert(!Py_Is(obj, o_none)); \
        \
        /* test Py_True */ \
        assert(Py_Is(o_true, o_true)); \
        assert(!Py_Is(o_false, o_true)); \
        assert(!Py_Is(obj, o_true)); \
        \
        /* test Py_False */ \
        assert(Py_Is(o_false, o_false)); \
        assert(!Py_Is(o_true, o_false)); \
        assert(!Py_Is(obj, o_false)); \
        \
        Py_DECREF(obj); \
        Py_RETURN_NONE; \
    } while (0)

// Test Py_Is() macro
static PyObject*
test_py_is_macros(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    TEST_PY_IS();
}

#undef Py_Is

// Test Py_Is() function, after undefining its macro.
static PyObject*
test_py_is_funcs(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    TEST_PY_IS();
}


static PyObject *
test_constant_defines(PyObject *Py_UNUSED(module), PyObject *Py_UNUSED(args))
{
    // Test that definitions of `PyExc_*` and `Py*_Type` macros are usable

    // Positive type checks
    assert(PyObject_IsInstance(Py_True,
                               (PyObject*)&PyBool_Type));
    assert(PyBool_Check(Py_True));
    assert(PyObject_IsInstance(Py_GetConstant(Py_CONSTANT_ONE),
                               (PyObject*)&PyLong_Type));

    // Negative type checks
    assert(!PyObject_IsInstance(Py_True,
                                (PyObject*)&PyUnicode_Type));
    assert(!PyUnicode_Check(Py_True));
    assert(!PyObject_IsInstance(Py_GetConstant(Py_CONSTANT_ONE),
                                (PyObject*)&PyZip_Type));

    // Exception checks
    assert(Py_GetConstant((unsigned int)-1) == NULL); // raises SystemError
    assert(PyErr_ExceptionMatches(PyExc_SystemError));
    assert(PyErr_ExceptionMatches(Py_GetConstant(Py_CONSTANT_Exc_SystemError)));
    assert(!PyErr_ExceptionMatches(PyExc_ValueError));
    assert(!PyErr_ExceptionMatches(Py_GetConstant(Py_CONSTANT_Exc_ValueError)));
    PyErr_Clear();

    Py_RETURN_NONE;
}

static PyMethodDef test_methods[] = {
    {"get_constant", get_constant, METH_VARARGS},
    {"get_constant_borrowed", get_constant_borrowed, METH_VARARGS},
    {"test_constants", test_constants, METH_NOARGS},
    {"test_xincref_doesnt_leak",test_xincref_doesnt_leak,        METH_NOARGS},
    {"test_incref_doesnt_leak", test_incref_doesnt_leak,         METH_NOARGS},
    {"test_xdecref_doesnt_leak",test_xdecref_doesnt_leak,        METH_NOARGS},
    {"test_decref_doesnt_leak", test_decref_doesnt_leak,         METH_NOARGS},
    {"test_incref_decref_API",  test_incref_decref_API,          METH_NOARGS},
    {"test_py_clear", test_py_clear, METH_NOARGS},
    {"test_py_setref", test_py_setref, METH_NOARGS},
    {"test_refcount_macros", test_refcount_macros, METH_NOARGS},
    {"test_refcount_funcs", test_refcount_funcs, METH_NOARGS},
    {"test_min_max_abs_macros", test_min_max_abs_macros, METH_NOARGS},
    {"test_py_is_macros", test_py_is_macros, METH_NOARGS},
    {"test_py_is_funcs", test_py_is_funcs, METH_NOARGS},
    {"test_constant_defines", test_constant_defines, METH_NOARGS},
    {NULL},
};

int
_PyTestLimitedCAPI_Init_Object(PyObject *m)
{
    if (PyModule_AddFunctions(m, test_methods) < 0) {
        return -1;
    }

#define ADD(MACRO) \
        if (PyModule_AddIntConstant(m, #MACRO, MACRO) < 0) { \
            return -1; \
        }

    ADD(Py_CONSTANT_NONE);
    ADD(Py_CONSTANT_NONE);
    ADD(Py_CONSTANT_FALSE);
    ADD(Py_CONSTANT_TRUE);
    ADD(Py_CONSTANT_ELLIPSIS);
    ADD(Py_CONSTANT_NOT_IMPLEMENTED);
    ADD(Py_CONSTANT_ZERO);
    ADD(Py_CONSTANT_ONE);
    ADD(Py_CONSTANT_EMPTY_STR);
    ADD(Py_CONSTANT_EMPTY_BYTES);
    ADD(Py_CONSTANT_EMPTY_TUPLE);

    ADD(Py_CONSTANT_Exc_ArithmeticError);
    ADD(Py_CONSTANT_Exc_AssertionError);
    ADD(Py_CONSTANT_Exc_AttributeError);
    ADD(Py_CONSTANT_Exc_BaseException);
    ADD(Py_CONSTANT_Exc_BaseExceptionGroup);
    ADD(Py_CONSTANT_Exc_BlockingIOError);
    ADD(Py_CONSTANT_Exc_BrokenPipeError);
    ADD(Py_CONSTANT_Exc_BufferError);
    ADD(Py_CONSTANT_Exc_BytesWarning);
    ADD(Py_CONSTANT_Exc_ChildProcessError);
    ADD(Py_CONSTANT_Exc_ConnectionAbortedError);
    ADD(Py_CONSTANT_Exc_ConnectionError);
    ADD(Py_CONSTANT_Exc_ConnectionRefusedError);
    ADD(Py_CONSTANT_Exc_ConnectionResetError);
    ADD(Py_CONSTANT_Exc_DeprecationWarning);
    ADD(Py_CONSTANT_Exc_EOFError);
    ADD(Py_CONSTANT_Exc_EncodingWarning);
    ADD(Py_CONSTANT_Exc_Exception);
    ADD(Py_CONSTANT_Exc_FileExistsError);
    ADD(Py_CONSTANT_Exc_FileNotFoundError);
    ADD(Py_CONSTANT_Exc_FloatingPointError);
    ADD(Py_CONSTANT_Exc_FutureWarning);
    ADD(Py_CONSTANT_Exc_GeneratorExit);
    ADD(Py_CONSTANT_Exc_ImportError);
    ADD(Py_CONSTANT_Exc_ImportWarning);
    ADD(Py_CONSTANT_Exc_IndentationError);
    ADD(Py_CONSTANT_Exc_IndexError);
    ADD(Py_CONSTANT_Exc_InterruptedError);
    ADD(Py_CONSTANT_Exc_IsADirectoryError);
    ADD(Py_CONSTANT_Exc_KeyError);
    ADD(Py_CONSTANT_Exc_KeyboardInterrupt);
    ADD(Py_CONSTANT_Exc_LookupError);
    ADD(Py_CONSTANT_Exc_MemoryError);
    ADD(Py_CONSTANT_Exc_ModuleNotFoundError);
    ADD(Py_CONSTANT_Exc_NameError);
    ADD(Py_CONSTANT_Exc_NotADirectoryError);
    ADD(Py_CONSTANT_Exc_NotImplementedError);
    ADD(Py_CONSTANT_Exc_OSError);
    ADD(Py_CONSTANT_Exc_OverflowError);
    ADD(Py_CONSTANT_Exc_PendingDeprecationWarning);
    ADD(Py_CONSTANT_Exc_PermissionError);
    ADD(Py_CONSTANT_Exc_ProcessLookupError);
    ADD(Py_CONSTANT_Exc_RecursionError);
    ADD(Py_CONSTANT_Exc_ReferenceError);
    ADD(Py_CONSTANT_Exc_ResourceWarning);
    ADD(Py_CONSTANT_Exc_RuntimeError);
    ADD(Py_CONSTANT_Exc_RuntimeWarning);
    ADD(Py_CONSTANT_Exc_StopAsyncIteration);
    ADD(Py_CONSTANT_Exc_StopIteration);
    ADD(Py_CONSTANT_Exc_SyntaxError);
    ADD(Py_CONSTANT_Exc_SyntaxWarning);
    ADD(Py_CONSTANT_Exc_SystemError);
    ADD(Py_CONSTANT_Exc_SystemExit);
    ADD(Py_CONSTANT_Exc_TabError);
    ADD(Py_CONSTANT_Exc_TimeoutError);
    ADD(Py_CONSTANT_Exc_TypeError);
    ADD(Py_CONSTANT_Exc_UnboundLocalError);
    ADD(Py_CONSTANT_Exc_UnicodeDecodeError);
    ADD(Py_CONSTANT_Exc_UnicodeEncodeError);
    ADD(Py_CONSTANT_Exc_UnicodeError);
    ADD(Py_CONSTANT_Exc_UnicodeTranslateError);
    ADD(Py_CONSTANT_Exc_UnicodeWarning);
    ADD(Py_CONSTANT_Exc_UserWarning);
    ADD(Py_CONSTANT_Exc_ValueError);
    ADD(Py_CONSTANT_Exc_Warning);
    ADD(Py_CONSTANT_Exc_ZeroDivisionError);

    ADD(Py_CONSTANT_BaseObject_Type);
    ADD(Py_CONSTANT_Bool_Type);
    ADD(Py_CONSTANT_ByteArray_Type);
    ADD(Py_CONSTANT_Bytes_Type);
    ADD(Py_CONSTANT_CFunction_Type);
    ADD(Py_CONSTANT_Capsule_Type);
    ADD(Py_CONSTANT_ClassMethodDescr_Type);
    ADD(Py_CONSTANT_Complex_Type);
    ADD(Py_CONSTANT_DictProxy_Type);
    ADD(Py_CONSTANT_Dict_Type);
    ADD(Py_CONSTANT_Ellipsis_Type);
    ADD(Py_CONSTANT_Enum_Type);
    ADD(Py_CONSTANT_Filter_Type);
    ADD(Py_CONSTANT_Float_Type);
    ADD(Py_CONSTANT_FrozenSet_Type);
    ADD(Py_CONSTANT_GetSetDescr_Type);
    ADD(Py_CONSTANT_List_Type);
    ADD(Py_CONSTANT_Long_Type);
    ADD(Py_CONSTANT_Map_Type);
    ADD(Py_CONSTANT_MemberDescr_Type);
    ADD(Py_CONSTANT_MemoryView_Type);
    ADD(Py_CONSTANT_MethodDescr_Type);
    ADD(Py_CONSTANT_Module_Type);
    ADD(Py_CONSTANT_Property_Type);
    ADD(Py_CONSTANT_Range_Type);
    ADD(Py_CONSTANT_Reversed_Type);
    ADD(Py_CONSTANT_Set_Type);
    ADD(Py_CONSTANT_Slice_Type);
    ADD(Py_CONSTANT_Super_Type);
    ADD(Py_CONSTANT_TraceBack_Type);
    ADD(Py_CONSTANT_Tuple_Type);
    ADD(Py_CONSTANT_Type_Type);
    ADD(Py_CONSTANT_Unicode_Type);
    ADD(Py_CONSTANT_WrapperDescr_Type);
    ADD(Py_CONSTANT_Zip_Type);
    ADD(Py_CONSTANT_GenericAlias_Type);
    ADD(Py_CONSTANT_Method_Type);
    ADD(Py_CONSTANT_FrozenDict_Type);

    ADD(_Py_CONSTANT_END);

    return 0;

#undef ADD
}
