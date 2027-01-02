import sys
import unittest
from ctypes import (Array, CFUNCTYPE, POINTER, PYFUNCTYPE, Structure, Union,
                    _SimpleCData, c_byte, c_char_p, c_double, c_int, c_int32,
                    c_long, c_longlong, c_short, c_uint32, c_float, c_void_p,
                    py_object, sizeof)
from test.support import subTests


class S(Structure):
    _fields_ = [('x', c_int), ('y', c_int)]

class SubS(S):
    pass

class BigS(S):
    _fields_ = [('z', c_int)]

class OtherS(Structure):
    _fields_ = S._fields_

class U(Union):
    _fields_ = [('x', c_int), ('y', c_int)]

class SubU(U):
    pass

class SubU2(U):
    _fields_ = [('z', c_float)]

class MyInt(c_int):
    pass

class MyInt2(_SimpleCData):
    _type_ = c_int._type_

class LikeLong(_SimpleCData):
    _type_ = 'q' if sizeof(c_long) == sizeof(c_longlong) else 'i'

class IntArray(Array):
    _type_ = c_int
    _length_ = 3

class SubArray(c_int * 3):
    pass

class LongerArray(c_int * 3):
    _length_ = 5

class SubPointer(POINTER(c_int)):
    _type_ = c_int

class AbstractPointer(POINTER(c_int)):
    pass

swapped_int = (c_int.__ctype_be__ if sys.byteorder == 'little' else
               c_int.__ctype_le__)

FUNC = CFUNCTYPE(c_int, c_int)

class SubFunc(FUNC):
    _flags_ = FUNC._flags_
    _restype_ = c_int
    _argtypes_ = (c_int,)

class SubFuncRestype(FUNC):
    _flags_ = FUNC._flags_
    _restype_ = py_object
    _argtypes_ = (c_int,)

class SubFuncArgtypes(FUNC):
    _flags_ = FUNC._flags_
    _restype_ = c_int
    _argtypes_ = (py_object,)

class SubFuncNoArgtypes(FUNC):
    _flags_ = FUNC._flags_
    _restype_ = c_int

class SubFuncFlags(FUNC):
    _flags_ = PYFUNCTYPE(c_int, c_int)._flags_
    _restype_ = c_int
    _argtypes_ = (c_int,)


class ClassAssignmentTest(unittest.TestCase):
    # gh-143005: The new type should describe the same data as the old type.

    def test_get(self):
        for tp in S, U, c_int, c_int * 3, POINTER(c_int), FUNC:
            with self.subTest(tp=tp):
                self.assertIs(tp().__class__, tp)
                self.assertIs(tp.__class__, type(tp))

    @subTests('old,new', [
        (S, SubS),
        (U, SubU),
        (c_int, MyInt),
        (c_int, MyInt2),
        (MyInt, MyInt2),
        (c_long, LikeLong),
        (c_int * 3, IntArray),
        (c_int * 3, SubArray),
        (IntArray, SubArray),
        (POINTER(c_int), SubPointer),
        (FUNC, SubFunc),
    ])
    def test_compatible(self, old, new):
        for old, new in (old, new), (new, old), (old, old):
            obj = old()
            data = bytes(obj)
            obj.__class__ = new
            self.assertIs(type(obj), new)
            self.assertIs(obj.__class__, new)
            self.assertEqual(bytes(obj), data)

    @subTests('old,new', [
        # Different size.
        (S, BigS),
        (c_int * 3, c_int * 5),
        (c_int * 3, LongerArray),
        (c_int * 0, c_int * 1),
        (c_short, c_longlong),
        # The same size, different length.
        (c_int32 * 2, c_longlong * 1),
        (c_int * 0, c_int * 3 * 0),
        # The same size and length, different item type.
        (c_int32 * 3, c_uint32 * 3),
        (c_int32 * 3, c_float * 3),
        (c_longlong * 3, c_double * 3),
        # The same size, additional fields.
        (U, SubU2),
        # The same size, different signature.
        (FUNC, SubFuncRestype),
        (FUNC, SubFuncArgtypes),
        (FUNC, SubFuncNoArgtypes),
        (FUNC, SubFuncFlags),
        # The same size, different type.
        (c_int32, c_uint32),
        (c_void_p, c_char_p),
        (c_void_p, py_object),
        (c_int, swapped_int),
        (POINTER(c_byte), POINTER(c_int)),
        (c_void_p, POINTER(c_int)),
        (POINTER(c_int), POINTER(c_int) * 1),
        (S, c_int * 2),
        (S, OtherS),
        (S, U),
        (FUNC, CFUNCTYPE(c_int)),
        (FUNC, c_void_p),
        # Abstract types.
        (S, Structure),
        (c_int, _SimpleCData),
        (c_int * 3, Array),
        (POINTER(c_int), AbstractPointer),
    ])
    def test_incompatible(self, old, new):
        obj = old()
        with self.assertRaises(TypeError):
            obj.__class__ = new
        self.assertIs(type(obj), old)
        with self.assertRaises(TypeError):
            object.__setattr__(obj, '__class__', new)
        self.assertIs(type(obj), old)
        # Opposite direction.
        try:
            obj = new()
        except TypeError:  # abstract class
            return
        with self.assertRaises(TypeError):
            obj.__class__ = old
        self.assertIs(type(obj), new)

    def test_not_ctypes_type(self):
        class C:
            pass
        for tp in S, U, c_int, c_int * 3, POINTER(c_int), FUNC:
            for value in C, int, object, 42, None:
                with self.subTest(tp=tp, value=value):
                    obj = tp()
                    with self.assertRaises(TypeError):
                        obj.__class__ = value
                    self.assertIs(type(obj), tp)

    def test_delete(self):
        for tp in S, U, c_int, c_int * 3, POINTER(c_int), FUNC:
            with self.subTest(tp=tp):
                obj = tp()
                with self.assertRaises(TypeError):
                    del obj.__class__
                self.assertIs(type(obj), tp)

    def test_set_fields_after_assignment(self):
        class Sub(S):
            pass
        obj = S()
        obj.__class__ = Sub
        with self.assertRaises(AttributeError):
            Sub._fields_ = [('z', c_int * 100)]
        self.assertEqual(sizeof(Sub), sizeof(S))


if __name__ == '__main__':
    unittest.main()
