#ifndef Py_ENUMOBJECT_H
#define Py_ENUMOBJECT_H

/* Enumerate Object */

#ifdef __cplusplus
extern "C" {
#endif

#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 < _Py_PACK_VERSION(3, 16)
PyAPI_DATA(PyTypeObject) PyEnum_Type;
PyAPI_DATA(PyTypeObject) PyReversed_Type;
#else
#define PyEnum_Type (*(PyTypeObject*)Py_GetConstantBorrowed(Py_CONSTANT_Enum_Type))
#define PyReversed_Type (*(PyTypeObject*)Py_GetConstantBorrowed(Py_CONSTANT_Reversed_Type))
#endif

#ifdef __cplusplus
}
#endif

#endif /* !Py_ENUMOBJECT_H */
