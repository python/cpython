import unittest
from collections.abc import Hashable
from ctypes import (Structure, BigEndianStructure, LittleEndianStructure,
                    CFUNCTYPE, c_int, _SimpleCData, POINTER)
from ._support import (_CData, PyCSimpleType, Py_TPFLAGS_DISALLOW_INSTANTIATION,
                       Py_TPFLAGS_IMMUTABLETYPE)


class MyInt(c_int):
    def __eq__(self, other):
        if type(other) != MyInt:
            return NotImplementedError
        return self.value == other.value


class Test(unittest.TestCase):
    def test_inheritance_hierarchy(self):
        self.assertEqual(_SimpleCData.mro(), [_SimpleCData, _CData, object])

        self.assertEqual(PyCSimpleType.__name__, "PyCSimpleType")
        self.assertEqual(type(PyCSimpleType), type)

        self.assertEqual(c_int.mro(), [c_int, _SimpleCData, _CData, object])

    def test_type_flags(self):
        for cls in _SimpleCData, PyCSimpleType:
            with self.subTest(cls=cls):
                self.assertTrue(_SimpleCData.__flags__ & Py_TPFLAGS_IMMUTABLETYPE)
                self.assertFalse(_SimpleCData.__flags__ & Py_TPFLAGS_DISALLOW_INSTANTIATION)

    def test_unhashable(self):
        # gh-78327: CData objects are mutable and must not be hashable.
        class S(Structure):
            _fields_ = [("a", c_int)]

        for cls in c_int, S, c_int * 2, POINTER(c_int), CFUNCTYPE(None):
            with self.subTest(cls=cls):
                self.assertIsNone(cls.__hash__)
                obj = cls()
                self.assertNotIsInstance(obj, Hashable)
                with self.assertRaisesRegex(TypeError,
                                            f"unhashable type: '{cls.__name__}'"):
                    hash(obj)

        # Subclasses can still opt in to hashing.
        class H(S):
            def __hash__(self):
                return 42

        self.assertEqual(hash(H()), 42)
        self.assertIsInstance(H(), Hashable)

    def test_metaclass_details(self):
        # Abstract classes (whose metaclass __init__ was not called) can't be
        # instantiated directly
        NewT = PyCSimpleType.__new__(PyCSimpleType, 'NewT', (_SimpleCData,), {})
        for cls in _SimpleCData, NewT:
            with self.subTest(cls=cls):
                with self.assertRaisesRegex(TypeError, "abstract class"):
                    obj = cls()

        # Cannot call the metaclass __init__ more than once
        class T(_SimpleCData):
            _type_ = "i"
        with self.assertRaisesRegex(SystemError, "already initialized"):
            PyCSimpleType.__init__(T, 'ptr', (), {})

    def test_swapped_type_creation(self):
        cls = PyCSimpleType.__new__(PyCSimpleType, '', (), {'_type_': 'i'})
        with self.assertRaises(TypeError):
            PyCSimpleType.__init__(cls)
        PyCSimpleType.__init__(cls, '', (), {'_type_': 'i'})
        self.assertEqual(cls.__ctype_le__.__dict__.get('_type_'), 'i')
        self.assertEqual(cls.__ctype_be__.__dict__.get('_type_'), 'i')

    def test_super(self):
        # gh-73456
        class A(c_int):
            def get(self):
                return __class__, super().__repr__()
        class B(A):
            def get(self):
                return __class__, super().get()

        for base in Structure, BigEndianStructure, LittleEndianStructure:
            with self.subTest(base=base):
                class X(base):
                    _fields_ = [("a", A), ("b", B)]
                x = X(a=1, b=2)
                self.assertIsInstance(x.a, A)
                self.assertIsInstance(x.b, B)
                self.assertEqual((x.a.value, x.b.value), (1, 2))
                self.assertIs(x.a.get()[0], A)
                self.assertIs(x.b.get()[0], B)
                self.assertIs(x.b.get()[1][0], A)

    def test_super_direct_subclass(self):
        class A(_SimpleCData):
            _type_ = "i"
            def get(self):
                return __class__, super().__repr__()
        self.assertIs(A(1).get()[0], A)

    def test_swapped_type_is_incompatible(self):
        # The swapped type is a subclass, but has different representation.
        swapped, = {MyInt.__ctype_be__, MyInt.__ctype_le__} - {MyInt}
        self.assertIsSubclass(swapped, MyInt)
        value = swapped(1)
        class X(Structure):
            _fields_ = [("a", MyInt)]
        x = X()
        with self.assertRaises(TypeError):
            x.a = value
        array = (MyInt * 2)()
        with self.assertRaises(TypeError):
            array[0] = value
        for typ in c_int, MyInt, POINTER(MyInt):
            with self.subTest(typ=typ):
                with self.assertRaises(TypeError):
                    typ.from_param(value)
        with self.assertRaises(TypeError):
            POINTER(MyInt).from_param((swapped * 2)())

    def test_compare(self):
        self.assertEqual(MyInt(3), MyInt(3))
        self.assertNotEqual(MyInt(42), MyInt(43))

    def test_ignore_retval(self):
        # Test if the return value of a callback is ignored
        # if restype is None
        proto = CFUNCTYPE(None)
        def func():
            return (1, "abc", None)

        cb = proto(func)
        self.assertEqual(None, cb())


    def test_int_callback(self):
        args = []
        def func(arg):
            args.append(arg)
            return arg

        cb = CFUNCTYPE(None, MyInt)(func)

        self.assertEqual(None, cb(42))
        self.assertEqual(type(args[-1]), MyInt)

        cb = CFUNCTYPE(c_int, c_int)(func)

        self.assertEqual(42, cb(42))
        self.assertEqual(type(args[-1]), int)

    def test_int_struct(self):
        class X(Structure):
            _fields_ = [("x", MyInt)]

        self.assertEqual(X().x, MyInt())

        s = X()
        s.x = MyInt(42)

        self.assertEqual(s.x, MyInt(42))


if __name__ == "__main__":
    unittest.main()
