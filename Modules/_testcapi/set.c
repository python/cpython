#include "parts.h"
#include "util.h"

// Test PySet_GET_SIZE() macro
static PyObject *
set_get_size(PyObject *self, PyObject *obj)
{
    NULLABLE(obj);
    RETURN_SIZE(PySet_GET_SIZE(obj));
}


// Get PySetObject.mask + 1
static PyObject*
set_get_table_size(PyObject *self_raw, PyObject *arg)
{
    PySetObject *set = _PySet_CAST(arg);
    Py_ssize_t table_size = set->mask + 1;
    return PyLong_FromSsize_t(table_size);
}


static PyMethodDef test_methods[] = {
    {"set_get_size", set_get_size, METH_O},
    {"set_get_table_size", set_get_table_size, METH_O},
    {NULL},
};

int
_PyTestCapi_Init_Set(PyObject *m)
{
    if (PyModule_AddFunctions(m, test_methods) < 0) {
        return -1;
    }

    if (PyModule_AddIntMacro(m, PySet_MINSIZE) < 0) {
        return -1;
    }

    return 0;
}
