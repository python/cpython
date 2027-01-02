#ifndef Py_BLTINMODULE_H
#define Py_BLTINMODULE_H
#ifdef __cplusplus
extern "C" {
#endif

#if !defined(Py_LIMITED_API) || Py_LIMITED_API+0 < _Py_PACK_VERSION(3, 16)
PyAPI_DATA(PyTypeObject) PyFilter_Type;
PyAPI_DATA(PyTypeObject) PyMap_Type;
PyAPI_DATA(PyTypeObject) PyZip_Type;
#else
#define PyFilter_Type (*(PyTypeObject*)Py_GetConstantBorrowed(Py_CONSTANT_Filter_Type))
#define PyMap_Type (*(PyTypeObject*)Py_GetConstantBorrowed(Py_CONSTANT_Map_Type))
#define PyZip_Type (*(PyTypeObject*)Py_GetConstantBorrowed(Py_CONSTANT_Zip_Type))
#endif

#ifdef __cplusplus
}
#endif
#endif /* !Py_BLTINMODULE_H */
