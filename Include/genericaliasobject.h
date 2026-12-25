// Implementation of PEP 585: support list[int] etc.
#ifndef Py_GENERICALIASOBJECT_H
#define Py_GENERICALIASOBJECT_H
#ifdef __cplusplus
extern "C" {
#endif

PyAPI_FUNC(PyObject *) Py_GenericAlias(PyObject *, PyObject *);

#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 < _Py_PACK_VERSION(3, 16)
PyAPI_DATA(PyTypeObject) Py_GenericAliasType;
#else
#define Py_GenericAliasType (*(PyTypeObject*)Py_GetConstantBorrowed(Py_CONSTANT_GenericAlias_Type))
#endif

#ifdef __cplusplus
}
#endif
#endif /* !Py_GENERICALIASOBJECT_H */
