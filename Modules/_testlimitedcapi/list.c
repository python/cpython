// Need limited C API version 3.16 for PyListBuilder API
#define Py_LIMITED_API 0x03100000

#include "parts.h"
#include "util.h"

static PyObject *
list_check(PyObject* Py_UNUSED(module), PyObject *obj)
{
    NULLABLE(obj);
    return PyLong_FromLong(PyList_Check(obj));
}

static PyObject *
list_check_exact(PyObject* Py_UNUSED(module), PyObject *obj)
{
    NULLABLE(obj);
    return PyLong_FromLong(PyList_CheckExact(obj));
}

static PyObject *
list_new(PyObject* Py_UNUSED(module), PyObject *obj)
{
    return PyList_New(PyLong_AsSsize_t(obj));
}

static PyObject *
list_size(PyObject *Py_UNUSED(module), PyObject *obj)
{
    NULLABLE(obj);
    RETURN_SIZE(PyList_Size(obj));
}

static PyObject *
list_getitem(PyObject *Py_UNUSED(module), PyObject *args)
{
    PyObject *obj;
    Py_ssize_t i;
    if (!PyArg_ParseTuple(args, "On", &obj, &i)) {
        return NULL;
    }
    NULLABLE(obj);
    return Py_XNewRef(PyList_GetItem(obj, i));
}

static PyObject *
list_get_item_ref(PyObject *Py_UNUSED(module), PyObject *args)
{
    PyObject *obj;
    Py_ssize_t i;
    if (!PyArg_ParseTuple(args, "On", &obj, &i)) {
        return NULL;
    }
    NULLABLE(obj);
    return PyList_GetItemRef(obj, i);
}

static PyObject *
list_setitem(PyObject *Py_UNUSED(module), PyObject *args)
{
    PyObject *obj, *value;
    Py_ssize_t i;
    if (!PyArg_ParseTuple(args, "OnO", &obj, &i, &value)) {
        return NULL;
    }
    NULLABLE(obj);
    NULLABLE(value);
    RETURN_INT(PyList_SetItem(obj, i, Py_XNewRef(value)));

}

static PyObject *
list_insert(PyObject *Py_UNUSED(module), PyObject *args)
{
    PyObject *obj, *value;
    Py_ssize_t where;
    if (!PyArg_ParseTuple(args, "OnO", &obj, &where, &value)) {
        return NULL;
    }
    NULLABLE(obj);
    NULLABLE(value);
    RETURN_INT(PyList_Insert(obj, where, Py_XNewRef(value)));

}

static PyObject *
list_append(PyObject *Py_UNUSED(module), PyObject *args)
{
    PyObject *obj, *value;
    if (!PyArg_ParseTuple(args, "OO", &obj, &value)) {
        return NULL;
    }
    NULLABLE(obj);
    NULLABLE(value);
    RETURN_INT(PyList_Append(obj, value));
}

static PyObject *
list_getslice(PyObject *Py_UNUSED(module), PyObject *args)
{
    PyObject *obj;
    Py_ssize_t ilow, ihigh;
    if (!PyArg_ParseTuple(args, "Onn", &obj, &ilow, &ihigh)) {
        return NULL;
    }
    NULLABLE(obj);
    return PyList_GetSlice(obj, ilow, ihigh);

}

static PyObject *
list_setslice(PyObject *Py_UNUSED(module), PyObject *args)
{
    PyObject *obj, *value;
    Py_ssize_t ilow, ihigh;
    if (!PyArg_ParseTuple(args, "OnnO", &obj, &ilow, &ihigh, &value)) {
        return NULL;
    }
    NULLABLE(obj);
    NULLABLE(value);
    RETURN_INT(PyList_SetSlice(obj, ilow, ihigh, value));
}

static PyObject *
list_sort(PyObject* Py_UNUSED(module), PyObject *obj)
{
    NULLABLE(obj);
    RETURN_INT(PyList_Sort(obj));
}

static PyObject *
list_reverse(PyObject* Py_UNUSED(module), PyObject *obj)
{
    NULLABLE(obj);
    RETURN_INT(PyList_Reverse(obj));
}

static PyObject *
list_astuple(PyObject* Py_UNUSED(module), PyObject *obj)
{
    NULLABLE(obj);
    return PyList_AsTuple(obj);
}


static PyMethodDef test_methods[] = {
    {"list_check", list_check, METH_O},
    {"list_check_exact", list_check_exact, METH_O},
    {"list_new", list_new, METH_O},
    {"list_size", list_size, METH_O},
    {"list_getitem", list_getitem, METH_VARARGS},
    {"list_get_item_ref", list_get_item_ref, METH_VARARGS},
    {"list_setitem", list_setitem, METH_VARARGS},
    {"list_insert", list_insert, METH_VARARGS},
    {"list_append", list_append, METH_VARARGS},
    {"list_getslice", list_getslice, METH_VARARGS},
    {"list_setslice", list_setslice, METH_VARARGS},
    {"list_sort", list_sort, METH_O},
    {"list_reverse", list_reverse, METH_O},
    {"list_astuple", list_astuple, METH_O},
    {NULL},
};


typedef struct {
    PyListBuilder *builder;
} BuilderObject;

#define BuilderObject_GET(obj) PyObject_GetTypeData((obj), Py_TYPE(obj))


static inline int
builder_check(BuilderObject *self)
{
    if (self->builder == NULL) {
        PyErr_SetString(PyExc_ValueError,
                        "operation on finished/discarded builder");
        return -1;
    }
    return 0;
}


static PyObject *
builder_new(PyTypeObject *type, PyObject *args, PyObject *kwargs)
{
    allocfunc tp_alloc = PyType_GetSlot(type, Py_tp_alloc);
    PyObject *self_raw = tp_alloc(type, 0);
    if (self_raw == NULL) {
        return NULL;
    }
    BuilderObject *self = BuilderObject_GET(self_raw);
    self->builder = NULL;
    return self_raw;
}


// Test PyListBuilder_Create()
static int
builder_init(PyObject *self_raw, PyObject *args, PyObject *kwargs)
{
    if (kwargs && PyDict_Size(kwargs)) {
        PyErr_Format(PyExc_TypeError,
                     "PyListBuilder() takes no keyword arguments");
        return -1;
    }

    Py_ssize_t size = 0;
    if (!PyArg_ParseTuple(args, "|n", &size)) {
        return -1;
    }

    BuilderObject *self = BuilderObject_GET(self_raw);
    PyListBuilder_Discard(self->builder);

    self->builder = PyListBuilder_Create(size);
    if (self->builder == NULL) {
        return -1;
    }
    return 0;
}


// Test PyListBuilder_Discard()
static void
builder_dealloc(PyObject *self_raw)
{
    PyTypeObject *tp = Py_TYPE(self_raw);
    freefunc tp_free = PyType_GetSlot(tp, Py_tp_free);

    BuilderObject *self = BuilderObject_GET(self_raw);
    PyListBuilder_Discard(self->builder);  // self->builder can be NULL

    tp_free(self_raw);
    Py_DECREF(tp);
}


// Test PyListBuilder_Append()
static PyObject*
builder_append(PyObject *self_raw, PyObject *item)
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }
    NULLABLE(item);

    if (PyListBuilder_Append(self->builder, item) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


// Test PyListBuilder_AppendSteal()
static PyObject*
builder_append_steal(PyObject *self_raw, PyObject *item)
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }
    NULLABLE(item);

    if (PyListBuilder_AppendSteal(self->builder, Py_XNewRef(item)) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


// Test PyListBuilder_Extend()
static PyObject*
builder_extend(PyObject *self_raw, PyObject *iterable)
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }
    NULLABLE(iterable);

    if (iterable == NULL) {
        // Crash at runtime!
        if (PyListBuilder_Extend(self->builder, NULL) < 0) {
            return NULL;
        }
        Py_RETURN_NONE;
    }

    if (PyTuple_Check(iterable)) {
        // Create a new tuple to replace None with NULL
        Py_ssize_t len = PyTuple_Size(iterable);
        PyObject *tuple = PyTuple_New(len);
        if (tuple == NULL) {
            PyErr_NoMemory();
            return NULL;
        }
        for (Py_ssize_t i = 0; i < len; i++) {
            PyObject *item = PyTuple_GetItem(iterable, i);  // borrowed ref
            assert(item != NULL);
            if (item != Py_None) {
                item = Py_NewRef(item);
            }
            else {
                item = NULL;
            }
            if (PyTuple_SetItem(tuple, i, item) < 0) {
                Py_DECREF(tuple);
                return NULL;
            }
        }
        iterable = tuple;
    }
    else {
        Py_INCREF(iterable);
    }

    int res = PyListBuilder_Extend(self->builder, iterable);
    Py_DECREF(iterable);
    if (res < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


static PyObject*
builder_extend_array_impl(PyObject *self_raw, PyObject *tuple, int steal)
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }

    if (!PyTuple_Check(tuple)) {
        PyErr_Format(PyExc_TypeError,
                     "expect tuple, got %T", tuple);
        return NULL;
    }
    Py_ssize_t len = PyTuple_Size(tuple);

    // Copy the array to replace None with NULL
    PyObject **array = PyMem_Malloc(len * sizeof(PyObject*));
    if (array == NULL) {
        PyErr_NoMemory();
        return NULL;
    }
    for (Py_ssize_t i = 0; i < len; i++) {
        PyObject *item = PyTuple_GetItem(tuple, i);
        if (item != Py_None) {
            if (!steal) {
                array[i] = item;
            }
            else {
                array[i] = Py_NewRef(item);
            }
        }
        else {
            array[i] = NULL;
        }
    }

    int res;
    if (!steal) {
        res = PyListBuilder_ExtendArray(self->builder, array, len);
    }
    else {
        res = PyListBuilder_ExtendArraySteal(self->builder, array, len);
    }
    PyMem_Free(array);
    if (res < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


// Test PyListBuilder_ExtendArray()
static PyObject*
builder_extend_array(PyObject *self, PyObject *tuple)
{
    return builder_extend_array_impl(self, tuple, 0);
}


// Test PyListBuilder_ExtendArraySteal()
static PyObject*
builder_extend_array_steal(PyObject *self, PyObject *tuple)
{
    return builder_extend_array_impl(self, tuple, 1);
}


// Test PyListBuilder_Finish()
static PyObject*
builder_finish(PyObject *self_raw, PyObject *Py_UNUSED(args))
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }

    PyObject *list = PyListBuilder_Finish(self->builder);
    self->builder = NULL;
    return list;
}


// Test PyListBuilder_Discard()
static PyObject*
builder_discard(PyObject *self_raw, PyObject *Py_UNUSED(args))
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }

    PyListBuilder_Discard(self->builder);
    self->builder = NULL;
    Py_RETURN_NONE;
}


static PyObject*
get_allocated_func(void)
{
    PyObject *modname = PyUnicode_FromString("_testcapi");
    if (modname == NULL) {
        return NULL;
    }
    PyObject *mod = PyImport_Import(modname);
    Py_DECREF(modname);
    if (mod == NULL) {
        return NULL;
    }

    PyObject *attrname = PyUnicode_FromString("_list_get_allocated");
    if (attrname == NULL) {
        Py_DECREF(mod);
        return NULL;
    }
    PyObject *result = PyObject_GetAttr(mod, attrname);
    Py_DECREF(mod);
    Py_DECREF(attrname);
    return result;
}


static PyObject*
builder_get_allocated(PyObject *self_raw, PyObject *Py_UNUSED(args))
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }

    PyObject *get_allocated = get_allocated_func();
    if (get_allocated == NULL) {
        return NULL;
    }

    PyObject *list = (PyObject *)self->builder;
    PyObject *res = PyObject_CallFunctionObjArgs(get_allocated, list, NULL);
    Py_DECREF(get_allocated);
    return res;
}


// Test PyListBuilder_FromBuffer()
static PyObject*
builder_from_buffer(PyObject *self_raw, PyObject *obj)
{
    BuilderObject *self = BuilderObject_GET(self_raw);
    if (builder_check(self) < 0) {
        return NULL;
    }

    Py_buffer view;
    int flags = PyBUF_FORMAT | PyBUF_ND | PyBUF_STRIDES;
    if (PyObject_GetBuffer(obj, &view, flags) < 0) {
        return NULL;
    }

    int res = PyListBuilder_FromBuffer(self->builder, &view);
    PyBuffer_Release(&view);
    if (res < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}


static PyMethodDef builder_methods[] = {
    {"append", builder_append, METH_O},
    {"append_steal", builder_append_steal, METH_O},
    {"extend", builder_extend, METH_O},
    {"extend_array", builder_extend_array, METH_O},
    {"extend_array_steal", builder_extend_array_steal, METH_O},
    {"get_allocated", builder_get_allocated, METH_NOARGS},
    {"from_buffer", builder_from_buffer, METH_O},
    {"finish", builder_finish, METH_NOARGS},
    {"discard", builder_discard, METH_NOARGS},
    {NULL, NULL}  // sentinel
};

static PyType_Slot Builder_Type_slots[] = {
    {Py_tp_new, builder_new},
    {Py_tp_init, builder_init},
    {Py_tp_dealloc, builder_dealloc},
    {Py_tp_methods, builder_methods},
    {0, 0},  // sentinel
};

static PyType_Spec Builder_spec = {
    .name = MODULE_NAME ".PyListBuilder",
    .basicsize = -(int)sizeof(BuilderObject),
    .flags = Py_TPFLAGS_DEFAULT,
    .slots = Builder_Type_slots,
};


int
_PyTestLimitedCAPI_Init_List(PyObject *m)
{
    if (PyModule_AddFunctions(m, test_methods) < 0) {
        return -1;
    }

    PyTypeObject *builder_type = (PyTypeObject *)PyType_FromSpec(&Builder_spec);
    if (builder_type == NULL) {
        return -1;
    }
    if (PyModule_AddType(m, builder_type) < 0) {
        Py_DECREF(builder_type);
        return -1;
    }
    Py_DECREF(builder_type);

    return 0;
}
