#include "pyconfig.h"   // Py_GIL_DISABLED
#ifdef Py_GIL_DISABLED
#  define Py_TARGET_ABI3T 0x030f0000
#else
   // Need limited C API version 3.9 for PyInterpreterState_Get()
#  define Py_LIMITED_API 0x03090000
#endif

#include "parts.h"
#include "util.h"

static PyObject *
threadstate_set_async_exc(PyObject *module, PyObject *args)
{
    unsigned long id;
    PyObject *exc;
    if (!PyArg_ParseTuple(args, "kO", &id, &exc)) {
        return NULL;
    }
    int result = PyThreadState_SetAsyncExc(id, exc);
    return PyLong_FromLong(result);
}

static PyObject *
interpreterstate_get_dict(PyObject *Py_UNUSED(module), PyObject *Py_UNUSED(args))
{
    PyObject *dict = PyInterpreterState_GetDict(PyInterpreterState_Get());
    if (dict == NULL) {
        // No dict is available; no exception is set
        Py_RETURN_NONE;
    }
    return Py_NewRef(dict);
}

static PyMethodDef test_methods[] = {
    {"threadstate_set_async_exc", threadstate_set_async_exc, METH_VARARGS, NULL},
    {"interpreterstate_get_dict", interpreterstate_get_dict, METH_NOARGS, NULL},
    {NULL},
};

int
_PyTestLimitedCAPI_Init_ThreadState(PyObject *m)
{
    return PyModule_AddFunctions(m, test_methods);
}
