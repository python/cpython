"""Tests for ctypes.Structure

Features common with Union should go in test_structunion.py instead.
"""

from platform import architecture as _architecture
import struct
import sys
from typing import Annotated, ClassVar
import unittest
from ctypes import (CDLL, Structure, Union, POINTER, sizeof, byref,
                    c_void_p, c_char, c_wchar, c_byte, c_ubyte,
                    c_uint8, c_uint16, c_uint32, c_int, c_uint,
                    c_long, c_ulong, c_longlong, c_float, c_double)
from ctypes.util import find_library, struct as struct_util
from collections import namedtuple
from test import support
from test.support import import_helper, subTests
from ._support import StructCheckMixin
_ctypes_test = import_helper.import_module("_ctypes_test")


class StructureTestCase(unittest.TestCase, StructCheckMixin):
    @subTests("use_struct_util", [False, True])
    def test_packed(self, use_struct_util):
        if use_struct_util:
            @struct_util(pack=1, layout='ms')
            class X:
                a: c_byte
                b: c_longlong
        else:
            class X(Structure):
                _fields_ = [("a", c_byte),
                            ("b", c_longlong)]
                _pack_ = 1
                _layout_ = 'ms'
        self.check_struct(X)

        self.assertEqual(sizeof(X), 9)
        self.assertEqual(X.b.offset, 1)

        if use_struct_util:
            @struct_util(pack=2, layout='ms')
            class X:
                a: c_byte
                b: c_longlong
        else:
            class X(Structure):
                _fields_ = [("a", c_byte),
                            ("b", c_longlong)]
                _pack_ = 2
                _layout_ = 'ms'
        self.check_struct(X)
        self.assertEqual(sizeof(X), 10)
        self.assertEqual(X.b.offset, 2)

        longlong_size = struct.calcsize("q")
        longlong_align = struct.calcsize("bq") - longlong_size

        if use_struct_util:
            @struct_util(pack=4, layout='ms')
            class X:
                a: c_byte
                b: c_longlong
        else:
            class X(Structure):
                _fields_ = [("a", c_byte),
                            ("b", c_longlong)]
                _pack_ = 4
                _layout_ = 'ms'
        self.check_struct(X)
        self.assertEqual(sizeof(X), min(4, longlong_align) + longlong_size)
        self.assertEqual(X.b.offset, min(4, longlong_align))

        if use_struct_util:
            @struct_util(pack=8, layout='ms')
            class X:
                a: c_byte
                b: c_longlong
        else:
            class X(Structure):
                _fields_ = [("a", c_byte),
                            ("b", c_longlong)]
                _pack_ = 8
                _layout_ = 'ms'
        self.check_struct(X)

        self.assertEqual(sizeof(X), min(8, longlong_align) + longlong_size)
        self.assertEqual(X.b.offset, min(8, longlong_align))

        if use_struct_util:
            with self.assertRaises(NameError):
                @struct_util(pack=-1, layout='ms')
                class X:
                    a: "b"
                    b: "q"
        else:
            with self.assertRaises(ValueError):
                class X(Structure):
                    _fields_ = [("a", "b"), ("b", "q")]
                    _pack_ = -1
                    _layout_ = "ms"

    @support.cpython_only
    @subTests("use_struct_util", [False, True])
    def test_packed_c_limits(self, use_struct_util):
        # Issue 15989
        import _testcapi
        with self.assertRaises(ValueError):
            if use_struct_util:
                @struct_util(pack=_testcapi.INT_MAX + 1, layout='ms')
                class X:
                    a: c_byte
            else:
                class X(Structure):
                    _fields_ = [("a", c_byte)]
                    _pack_ = _testcapi.INT_MAX + 1
                    _layout_ = "ms"

        with self.assertRaises(ValueError):
            if use_struct_util:
                @struct_util(pack=_testcapi.UINT_MAX + 2, layout='ms')
                class X:
                    a: c_byte
            else:
                class X(Structure):
                    _fields_ = [("a", c_byte)]
                    _pack_ = _testcapi.UINT_MAX + 2
                    _layout_ = "ms"

    @subTests("use_struct_util", [False, True])
    def test_initializers(self, use_struct_util):
        if use_struct_util:
            @struct_util
            class Person:
                name: c_char * 6
                age: c_int
        else:
            class Person(Structure):
                _fields_ = [("name", c_char*6),
                            ("age", c_int)]

        self.assertRaises(TypeError, Person, 42)
        self.assertRaises(ValueError, Person, b"asldkjaslkdjaslkdj")
        self.assertRaises(TypeError, Person, "Name", "HI")

        # short enough
        self.assertEqual(Person(b"12345", 5).name, b"12345")
        # exact fit
        self.assertEqual(Person(b"123456", 5).name, b"123456")
        # too long
        self.assertRaises(ValueError, Person, b"1234567", 5)

    @subTests("use_struct_util", [False, True])
    def test_conflicting_initializers(self, use_struct_util):
        if use_struct_util:
            @struct_util
            class POINT:
                phi: c_float
                rho: c_float
        else:
            class POINT(Structure):
                _fields_ = [("phi", c_float), ("rho", c_float)]
        self.check_struct(POINT)
        # conflicting positional and keyword args
        self.assertRaisesRegex(TypeError, "phi", POINT, 2, 3, phi=4)
        self.assertRaisesRegex(TypeError, "rho", POINT, 2, 3, rho=4)

        # too many initializers
        self.assertRaises(TypeError, POINT, 2, 3, 4)

    @subTests("use_struct_util", [False, True])
    def test_keyword_initializers(self, use_struct_util):
        if use_struct_util:
            @struct_util
            class POINT:
                x: c_int
                y: c_int
        else:
            class POINT(Structure):
                _fields_ = [("x", c_int), ("y", c_int)]
        self.check_struct(POINT)
        pt = POINT(1, 2)
        self.assertEqual((pt.x, pt.y), (1, 2))

        pt = POINT(y=2, x=1)
        self.assertEqual((pt.x, pt.y), (1, 2))

    @subTests("use_struct_util", [False, True])
    def test_nested_initializers(self, use_struct_util):
        # test initializing nested structures
        if use_struct_util:
            @struct_util
            class Phone:
                areacode: c_char * 6
                number: c_char * 12
        else:
            class Phone(Structure):
                _fields_ = [("areacode", c_char*6),
                            ("number", c_char*12)]
        self.check_struct(Phone)

        if use_struct_util:
            @struct_util
            class Person:
                name: c_char * 12
                phone: Phone
                age: c_int
        else:
            class Person(Structure):
                _fields_ = [("name", c_char * 12),
                            ("phone", Phone),
                            ("age", c_int)]
        self.check_struct(Person)

        p = Person(b"Someone", (b"1234", b"5678"), 5)

        self.assertEqual(p.name, b"Someone")
        self.assertEqual(p.phone.areacode, b"1234")
        self.assertEqual(p.phone.number, b"5678")
        self.assertEqual(p.age, 5)

    @subTests("use_struct_util", [False, True])
    def test_structures_with_wchar(self, use_struct_util):
        if use_struct_util:
            @struct_util
            class PersonW:
                name: c_wchar * 12
                age: c_int
        else:
            class PersonW(Structure):
                _fields_ = [("name", c_wchar * 12),
                            ("age", c_int)]
        self.check_struct(PersonW)

        p = PersonW("Someone \xe9")
        self.assertEqual(p.name, "Someone \xe9")

        self.assertEqual(PersonW("1234567890").name, "1234567890")
        self.assertEqual(PersonW("12345678901").name, "12345678901")
        # exact fit
        self.assertEqual(PersonW("123456789012").name, "123456789012")
        #too long
        self.assertRaises(ValueError, PersonW, "1234567890123")

    @subTests("use_struct_util", [False, True])
    def test_init_errors(self, use_struct_util):
        if use_struct_util:
            @struct_util
            class Phone:
                areacode: c_char * 6
                number: c_char * 12
        else:
            class Phone(Structure):
                _fields_ = [("areacode", c_char*6),
                            ("number", c_char*12)]
        self.check_struct(Phone)

        if use_struct_util:
            @struct_util
            class Person:
                name: c_char * 12
                phone: Phone
                age: c_int
        else:
            class Person(Structure):
                _fields_ = [("name", c_char * 12),
                            ("phone", Phone),
                            ("age", c_int)]
        self.check_struct(Person)

        cls, msg = self.get_except(Person, b"Someone", (1, 2))
        self.assertEqual(cls, RuntimeError)
        self.assertEqual(msg,
                             "(Phone) TypeError: "
                             "expected bytes, int found")

        cls, msg = self.get_except(Person, b"Someone", (b"a", b"b", b"c"))
        self.assertEqual(cls, RuntimeError)
        self.assertEqual(msg,
                             "(Phone) TypeError: too many initializers")

    def get_except(self, func, *args):
        try:
            func(*args)
        except Exception as detail:
            return detail.__class__, str(detail)

    @subTests("use_struct_util", [False, True])
    def test_positional_args(self, use_struct_util):
        # see also http://bugs.python.org/issue5042
        if use_struct_util:
            @struct_util
            class W:
                a: c_int
                b: c_int
        else:
            class W(Structure):
                _fields_ = [("a", c_int), ("b", c_int)]
        self.check_struct(W)

        if use_struct_util:
            @struct_util
            class X(W):
                c: c_int
        else:
            class X(W):
                _fields_ = [("c", c_int)]
        self.check_struct(X)

        if use_struct_util:
            @struct_util
            class Y(X):
                pass
        else:
            class Y(X):
                pass
        self.check_struct(Y)

        if use_struct_util:
            @struct_util
            class Z(Y):
                d: c_int
                e: c_int
                f: c_int
        else:
            class Z(Y):
                _fields_ = [("d", c_int), ("e", c_int), ("f", c_int)]
        self.check_struct(Z)

        z = Z(1, 2, 3, 4, 5, 6)
        self.assertEqual((z.a, z.b, z.c, z.d, z.e, z.f),
                         (1, 2, 3, 4, 5, 6))
        z = Z(1)
        self.assertEqual((z.a, z.b, z.c, z.d, z.e, z.f),
                         (1, 0, 0, 0, 0, 0))
        self.assertRaises(TypeError, lambda: Z(1, 2, 3, 4, 5, 6, 7))

    @subTests("use_struct_util", [False, True])
    def test_pass_by_value(self, use_struct_util):
        # This should mirror the Test structure
        # in Modules/_ctypes/_ctypes_test.c
        if use_struct_util:
            @struct_util
            class Test:
                first: c_ulong
                second: c_ulong
                third: c_ulong
        else:
            class Test(Structure):
                _fields_ = [
                    ('first', c_ulong),
                    ('second', c_ulong),
                    ('third', c_ulong),
                ]
        self.check_struct(Test)

        s = Test()
        s.first = 0xdeadbeef
        s.second = 0xcafebabe
        s.third = 0x0bad1dea
        dll = CDLL(_ctypes_test.__file__)
        func = dll._testfunc_large_struct_update_value
        func.argtypes = (Test,)
        func.restype = None
        func(s)
        self.assertEqual(s.first, 0xdeadbeef)
        self.assertEqual(s.second, 0xcafebabe)
        self.assertEqual(s.third, 0x0bad1dea)

    @subTests("use_struct_util", [False, True])
    def test_pass_by_value_finalizer(self, use_struct_util):
        # bpo-37140: Similar to test_pass_by_value(), but the Python structure
        # has a finalizer (__del__() method): the finalizer must only be called
        # once.

        finalizer_calls = []

        if use_struct_util:
            @struct_util
            class Test:
                first: c_ulong
                second: c_ulong
                third: c_ulong

                def __del__(self):
                    finalizer_calls.append("called")
        else:
            class Test(Structure):
                _fields_ = [
                    ('first', c_ulong),
                    ('second', c_ulong),
                    ('third', c_ulong),
                ]
                def __del__(self):
                    finalizer_calls.append("called")
        self.check_struct(Test)

        s = Test(1, 2, 3)
        # Test the StructUnionType_paramfunc() code path which copies the
        # structure: if the structure is larger than sizeof(void*).
        self.assertGreater(sizeof(s), sizeof(c_void_p))

        dll = CDLL(_ctypes_test.__file__)
        func = dll._testfunc_large_struct_update_value
        func.argtypes = (Test,)
        func.restype = None
        func(s)
        # bpo-37140: Passing the structure by reference must not call
        # its finalizer!
        self.assertEqual(finalizer_calls, [])
        self.assertEqual(s.first, 1)
        self.assertEqual(s.second, 2)
        self.assertEqual(s.third, 3)

        # The finalizer must be called exactly once
        s = None
        support.gc_collect()
        self.assertEqual(finalizer_calls, ["called"])

    @subTests("use_struct_util", [False, True])
    def test_pass_by_value_in_register(self, use_struct_util):
        if use_struct_util:
            @struct_util
            class X:
                first: c_uint
                second: c_uint
        else:
            class X(Structure):
                _fields_ = [
                    ('first', c_uint),
                    ('second', c_uint)
                ]
        self.check_struct(X)

        s = X()
        s.first = 0xdeadbeef
        s.second = 0xcafebabe
        dll = CDLL(_ctypes_test.__file__)
        func = dll._testfunc_reg_struct_update_value
        func.argtypes = (X,)
        func.restype = None
        func(s)
        self.assertEqual(s.first, 0xdeadbeef)
        self.assertEqual(s.second, 0xcafebabe)
        dll.get_last_tfrsuv_arg.argtypes = ()
        dll.get_last_tfrsuv_arg.restype = X
        got = dll.get_last_tfrsuv_arg()
        self.assertEqual(s.first, got.first)
        self.assertEqual(s.second, got.second)

    @unittest.skipIf(support.is_wasm32, "wasm ABI is incompatible with test expectations")
    def _test_issue18060(self, Vector):
        # Regression tests for gh-62260

        # This test passes a struct of two doubles by value to atan2(), whose C
        # signature is atan2(double, double), so it only works on platforms
        # where the abi of a function that takes a struct with two doubles
        # matches the abi of a function that takes two doubles. The wasm32 ABI
        # does not satisfy this condition and the test breaks.

        # The call to atan2() should succeed if the
        # class fields were correctly cloned in the
        # subclasses. Otherwise, it will segfault.
        if sys.platform == 'win32':
            libm = CDLL(find_library('msvcrt.dll'))
        else:
            libm = CDLL(find_library('m'))

        libm.atan2.argtypes = [Vector]
        libm.atan2.restype = c_double

        arg = Vector(y=0.0, x=-1.0)
        self.assertAlmostEqual(libm.atan2(arg), 3.141592653589793)

    @unittest.skipIf(_architecture() == ('64bit', 'WindowsPE'), "can't test Windows x64 build")
    @unittest.skipUnless(sys.byteorder == 'little', "can't test on this platform")
    @subTests("use_struct_util", [False, True])
    def test_issue18060_a(self, use_struct_util):
        # This test case calls
        # PyCStructUnionType_update_stginfo() for each
        # _fields_ assignment, and PyCStgInfo_clone()
        # for the Mid and Vector class definitions.
        if use_struct_util:
            @struct_util
            class Base:
                y: c_double
                x: c_double

            @struct_util
            class Mid(Base):
                pass

            @struct_util
            class Vector(Mid): pass
        else:
            class Base(Structure):
                _fields_ = [('y', c_double),
                            ('x', c_double)]
            class Mid(Base):
                pass
            Mid._fields_ = []
            class Vector(Mid): pass
        self._test_issue18060(Vector)

    @unittest.skipIf(_architecture() == ('64bit', 'WindowsPE'), "can't test Windows x64 build")
    @unittest.skipUnless(sys.byteorder == 'little', "can't test on this platform")
    @subTests("use_struct_util", [False, True])
    def test_issue18060_b(self, use_struct_util):
        # This test case calls
        # PyCStructUnionType_update_stginfo() for each
        # _fields_ assignment.
        if use_struct_util:
            @struct_util
            class Base:
                y: c_double
                x: c_double

            @struct_util
            class Mid(Base):
                pass

            @struct_util
            class Vector(Mid):
                pass
        else:
            class Base(Structure):
                _fields_ = [('y', c_double),
                            ('x', c_double)]
            class Mid(Base):
                _fields_ = []
            class Vector(Mid):
                _fields_ = []
        self._test_issue18060(Vector)

    @unittest.skipIf(_architecture() == ('64bit', 'WindowsPE'), "can't test Windows x64 build")
    @unittest.skipUnless(sys.byteorder == 'little', "can't test on this platform")
    @subTests("use_struct_util", [False, True])
    def test_issue18060_c(self, use_struct_util):
        # This test case calls
        # PyCStructUnionType_update_stginfo() for each
        # _fields_ assignment.
        if use_struct_util:
            @struct_util
            class Base:
                y: c_double

            @struct_util
            class Mid(Base):
                pass

            @struct_util
            class Vector(Mid):
                x: c_double
        else:
            class Base(Structure):
                _fields_ = [('y', c_double)]
            class Mid(Base):
                _fields_ = []
            class Vector(Mid):
                _fields_ = [('x', c_double)]
        self._test_issue18060(Vector)

    def test_array_in_struct(self):
        # See bpo-22273

        # Load the shared library
        dll = CDLL(_ctypes_test.__file__)

        # These should mirror the structures in Modules/_ctypes/_ctypes_test.c
        class Test2(Structure):
            _fields_ = [
                ('data', c_ubyte * 16),
            ]
        self.check_struct(Test2)

        class Test3AParent(Structure):
            _fields_ = [
                ('data', c_float * 2),
            ]
        self.check_struct(Test3AParent)

        class Test3A(Test3AParent):
            _fields_ = [
                ('more_data', c_float * 2),
            ]
        self.check_struct(Test3A)

        class Test3B(Structure):
            _fields_ = [
                ('data', c_double * 2),
            ]
        self.check_struct(Test3B)

        class Test3C(Structure):
            _fields_ = [
                ("data", c_double * 4)
            ]
        self.check_struct(Test3C)

        class Test3D(Structure):
            _fields_ = [
                ("data", c_double * 8)
            ]
        self.check_struct(Test3D)

        class Test3E(Structure):
            _fields_ = [
                ("data", c_double * 9)
            ]
        self.check_struct(Test3E)


        # Tests for struct Test2
        s = Test2()
        expected = 0
        for i in range(16):
            s.data[i] = i
            expected += i
        func = dll._testfunc_array_in_struct2
        func.restype = c_int
        func.argtypes = (Test2,)
        result = func(s)
        self.assertEqual(result, expected)
        # check the passed-in struct hasn't changed
        for i in range(16):
            self.assertEqual(s.data[i], i)

        # Tests for struct Test3A
        s = Test3A()
        s.data[0] = 3.14159
        s.data[1] = 2.71828
        s.more_data[0] = -3.0
        s.more_data[1] = -2.0
        expected = 3.14159 + 2.71828 - 3.0 - 2.0
        func = dll._testfunc_array_in_struct3A
        func.restype = c_double
        func.argtypes = (Test3A,)
        result = func(s)
        self.assertAlmostEqual(result, expected, places=6)
        # check the passed-in struct hasn't changed
        self.assertAlmostEqual(s.data[0], 3.14159, places=6)
        self.assertAlmostEqual(s.data[1], 2.71828, places=6)
        self.assertAlmostEqual(s.more_data[0], -3.0, places=6)
        self.assertAlmostEqual(s.more_data[1], -2.0, places=6)

        # Test3B, Test3C, Test3D, Test3E have the same logic with different
        # sizes hence putting them in a loop.
        StructCtype = namedtuple(
            "StructCtype",
            ["cls", "cfunc1", "cfunc2", "items"]
        )
        structs_to_test = [
            StructCtype(
                Test3B,
                dll._testfunc_array_in_struct3B,
                dll._testfunc_array_in_struct3B_set_defaults,
                2),
            StructCtype(
                Test3C,
                dll._testfunc_array_in_struct3C,
                dll._testfunc_array_in_struct3C_set_defaults,
                4),
            StructCtype(
                Test3D,
                dll._testfunc_array_in_struct3D,
                dll._testfunc_array_in_struct3D_set_defaults,
                8),
            StructCtype(
                Test3E,
                dll._testfunc_array_in_struct3E,
                dll._testfunc_array_in_struct3E_set_defaults,
                9),
        ]

        for sut in structs_to_test:
            s = sut.cls()

            # Test for cfunc1
            expected = 0
            for i in range(sut.items):
                float_i = float(i)
                s.data[i] = float_i
                expected += float_i
            func = sut.cfunc1
            func.restype = c_double
            func.argtypes = (sut.cls,)
            result = func(s)
            self.assertEqual(result, expected)
            # check the passed-in struct hasn't changed
            for i in range(sut.items):
                self.assertEqual(s.data[i], float(i))

            # Test for cfunc2
            func = sut.cfunc2
            func.restype = sut.cls
            result = func()
            # check if the default values have been set correctly
            for i in range(sut.items):
                self.assertEqual(result.data[i], float(i+1))

    def test_38368(self):
        # Regression test for gh-82549
        class U(Union):
            _fields_ = [
                ('f1', c_uint8 * 16),
                ('f2', c_uint16 * 8),
                ('f3', c_uint32 * 4),
            ]
        self.check_union(U)

        u = U()
        u.f3[0] = 0x01234567
        u.f3[1] = 0x89ABCDEF
        u.f3[2] = 0x76543210
        u.f3[3] = 0xFEDCBA98
        f1 = [u.f1[i] for i in range(16)]
        f2 = [u.f2[i] for i in range(8)]
        if sys.byteorder == 'little':
            self.assertEqual(f1, [0x67, 0x45, 0x23, 0x01,
                                  0xef, 0xcd, 0xab, 0x89,
                                  0x10, 0x32, 0x54, 0x76,
                                  0x98, 0xba, 0xdc, 0xfe])
            self.assertEqual(f2, [0x4567, 0x0123, 0xcdef, 0x89ab,
                                  0x3210, 0x7654, 0xba98, 0xfedc])

    def test_union_by_value(self):
        # See gh-60779

        # These should mirror the structures in Modules/_ctypes/_ctypes_test.c

        class Nested1(Structure):
            _fields_ = [
                ('an_int', c_int),
                ('another_int', c_int),
            ]
        self.check_struct(Nested1)

        class Test4(Union):
            _fields_ = [
                ('a_long', c_long),
                ('a_struct', Nested1),
            ]
        self.check_union(Test4)

        class Nested2(Structure):
            _fields_ = [
                ('an_int', c_int),
                ('a_union', Test4),
            ]
        self.check_struct(Nested2)

        class Test5(Structure):
            _fields_ = [
                ('an_int', c_int),
                ('nested', Nested2),
                ('another_int', c_int),
            ]
        self.check_struct(Test5)

        test4 = Test4()
        test4.a_struct.an_int = 1
        test4.a_struct.another_int = 0
        dll = CDLL(_ctypes_test.__file__)
        func = dll._testfunc_union_by_value1
        func.restype = c_long
        func.argtypes = (Test4,)
        result = func(test4)
        self.assertEqual(result, test4.a_long + 1)
        self.assertEqual(test4.a_struct.an_int, 1)

        test5 = Test5()
        test5.an_int = 1000
        test5.nested.an_int = 200
        func = dll._testfunc_union_by_value2
        func.restype = c_long
        func.argtypes = (Test5,)
        result = func(test5)
        self.assertEqual(result, 1200)
        self.assertEqual(test5.an_int, 1000)
        self.assertEqual(test5.nested.an_int, 200)

        # passing by reference should be OK
        test4.a_long = 12345;
        func = dll._testfunc_union_by_reference1
        func.restype = c_long
        func.argtypes = (POINTER(Test4),)
        result = func(byref(test4))
        self.assertEqual(result, 12345)
        self.assertEqual(test4.a_long, 0)
        self.assertEqual(test4.a_struct.an_int, 0)
        self.assertEqual(test4.a_struct.another_int, 0)
        test4.a_struct.an_int = 0x12340000
        test4.a_struct.another_int = 0x5678
        func = dll._testfunc_union_by_reference2
        func.restype = c_long
        func.argtypes = (POINTER(Test4),)
        result = func(byref(test4))
        self.assertEqual(result, 0x12345678)
        self.assertEqual(test4.a_long, 0)
        self.assertEqual(test4.a_struct.an_int, 0)
        self.assertEqual(test4.a_struct.another_int, 0)
        test5.an_int = 0x12000000
        test5.nested.an_int = 0x345600
        test5.another_int = 0x78
        func = dll._testfunc_union_by_reference3
        func.restype = c_long
        func.argtypes = (POINTER(Test5),)
        result = func(byref(test5))
        self.assertEqual(result, 0x12345678)
        self.assertEqual(test5.an_int, 0)
        self.assertEqual(test5.nested.an_int, 0)
        self.assertEqual(test5.another_int, 0)

        # a union with bitfields
        class Test8(Union):
            _fields_ = [
                ('A', c_int, 1),
                ('B', c_int, 2),
                ('C', c_int, 3),
                ('D', c_int, 2),
            ]
        self.check_union(Test8)

        test8 = Test8()
        test8.C = -3
        func = dll._testfunc_bitfield_by_value2
        func.restype = c_long
        func.argtypes = (Test8,)
        result = func(test8)
        self.assertEqual(result, test8.A + test8.B + test8.C + test8.D)
        self.assertEqual(test8.C, -3)

    def check_by_value(self, cls, name):
        # Pass cls to a C function and return it from a C function.
        dll = CDLL(_ctypes_test.__file__)
        # No padding in these types, except in DoubleInt,
        # which shares it with a member of Doubles.
        data = bytes(range(1, sizeof(cls) + 1))
        arg = cls.from_buffer_copy(data)
        out = cls()
        func = dll[f'_testfunc_{name}']
        func.restype = c_double
        func.argtypes = (cls, c_double, POINTER(cls))
        self.assertEqual(func(arg, 1.5, byref(out)), 1.5)
        self.assertEqual(bytes(out), data)

        func = dll[f'_testfunc_ret_{name}']
        func.restype = cls
        func.argtypes = (POINTER(cls),)
        self.assertEqual(bytes(func(byref(arg))), data)

    def test_union_by_value_registers(self):
        # See gh-60779.  The used registers depend on all members.

        # These should mirror the unions in Modules/_ctypes/_ctypes_test.c

        class Doubles(Structure):
            _fields_ = [('x', c_double), ('y', c_double)]

        class DoubleInt(Structure):
            _fields_ = [('x', c_double), ('y', c_int)]

        class union_double_int(Union):
            _fields_ = [('a', c_double), ('b', c_int)]

        class union_float_double(Union):
            _fields_ = [('a', c_float), ('b', c_double)]

        class union_float_floats(Union):
            _fields_ = [('a', c_float), ('b', c_float * 3)]

        class union_int_floats(Union):
            _fields_ = [('a', c_int), ('b', c_float * 2)]

        class union_doubles(Union):
            _fields_ = [('a', c_double * 2), ('b', Doubles)]

        class union_double_ints(Union):
            _fields_ = [('a', Doubles), ('b', DoubleInt)]

        class union_large(Union):
            _fields_ = [('a', c_double * 5), ('b', c_int)]

        class Base(Union):
            _fields_ = [('b', c_int)]

        class Derived(Base):
            _fields_ = [('a', c_double)]

        class Sub(union_double_int):
            pass

        for cls, name in [
            (union_double_int, 'union_double_int'),
            (Derived, 'union_double_int'),
            (Sub, 'union_double_int'),
            (union_float_double, 'union_float_double'),
            (union_float_floats, 'union_float_floats'),
            (union_int_floats, 'union_int_floats'),
            (union_doubles, 'union_doubles'),
            (union_double_ints, 'union_double_ints'),
            (union_large, 'union_large'),
        ]:
            with self.subTest(cls=cls.__name__):
                self.check_by_value(cls, name)

    # libffi 3.2 aborts if a nested structure is not aligned to 8 bytes.
    @unittest.skipIf(sys.platform == 'sunos5', 'requires newer libffi')
    def test_struct_with_union_by_value(self):
        # See gh-60779.  The union is not aligned to 8 bytes.

        # These should mirror the types in Modules/_ctypes/_ctypes_test.c

        class union_float_floats(Union):
            _fields_ = [('a', c_float), ('b', c_float * 3)]

        class union_int_floats(Union):
            _fields_ = [('a', c_int), ('b', c_float * 2)]

        class struct_with_union1(Structure):
            _fields_ = [('x', c_float), ('u', union_float_floats)]

        class struct_with_union2(Structure):
            _fields_ = [('x', c_float), ('u', union_int_floats)]

        for cls in struct_with_union1, struct_with_union2:
            with self.subTest(cls=cls.__name__):
                self.check_by_value(cls, cls.__name__)

    def test_bitfield_by_value(self):
        # See gh-60780

        # These should mirror the structures in Modules/_ctypes/_ctypes_test.c

        class Test6(Structure):
            _fields_ = [
                ('A', c_int, 1),
                ('B', c_int, 2),
                ('C', c_int, 3),
                ('D', c_int, 2),
            ]
        self.check_struct(Test6)

        test6 = Test6()
        # As these are signed int fields, all are logically -1 due to sign
        # extension.
        test6.A = 1
        test6.B = 3
        test6.C = 7
        test6.D = 3
        dll = CDLL(_ctypes_test.__file__)
        func = dll._testfunc_bitfield_by_value1
        func.restype = c_long
        func.argtypes = (Test6,)
        result = func(test6)
        self.assertEqual(result, -4)
        self.assertEqual(test6.A, -1)
        self.assertEqual(test6.B, -1)
        self.assertEqual(test6.C, -1)
        self.assertEqual(test6.D, -1)

        func = dll._testfunc_bitfield_by_reference1
        func.restype = c_long
        func.argtypes = (POINTER(Test6),)
        result = func(byref(test6))
        self.assertEqual(result, -4)
        self.assertEqual(test6.A, 0)
        self.assertEqual(test6.B, 0)
        self.assertEqual(test6.C, 0)
        self.assertEqual(test6.D, 0)

        class Test7(Structure):
            _fields_ = [
                ('A', c_uint, 1),
                ('B', c_uint, 2),
                ('C', c_uint, 3),
                ('D', c_uint, 2),
            ]
        self.check_struct(Test7)

        test7 = Test7()
        test7.A = 1
        test7.B = 3
        test7.C = 7
        test7.D = 3
        func = dll._testfunc_bitfield_by_reference2
        func.restype = c_long
        func.argtypes = (POINTER(Test7),)
        result = func(byref(test7))
        self.assertEqual(result, 14)
        self.assertEqual(test7.A, 0)
        self.assertEqual(test7.B, 0)
        self.assertEqual(test7.C, 0)
        self.assertEqual(test7.D, 0)

    def test_bitfield_by_value_mixed(self):
        # See gh-60780.  Bit fields share the storage.

        # These should mirror the structures in Modules/_ctypes/_ctypes_test.c

        class Test10(Structure):
            _fields_ = [
                ('A', c_int, 1),
                ('B', c_int, 2),
                ('C', c_int, 3),
                ('D', c_int, 2),
                ('x', c_double),
            ]
        self.check_struct(Test10)

        class Test11(Structure):
            _fields_ = [
                ('x', c_float),
                ('A', c_uint, 3),
                ('B', c_uint, 20),
                ('C', c_uint, 20),
            ]
        self.check_struct(Test11)

        class Test12(Test10):
            _fields_ = [
                ('E', c_int, 4),
                ('F', c_int, 4),
            ]

        class Sub(Test10):
            pass

        class SubSub(Test12):
            pass

        dll = CDLL(_ctypes_test.__file__)
        for name, arg, x, total in [
            ('_testfunc_bitfield_by_value3',
             Test10(-1, 1, -3, -2, 0.5), 0.5, -5),
            ('_testfunc_bitfield_by_value3',
             Sub(-1, 1, -3, -2, 0.5), 0.5, -5),
            ('_testfunc_bitfield_by_value4',
             Test11(1.5, 5, 1000, 2000), 1.5, 3005),
            ('_testfunc_bitfield_by_value5',
             Test12(-1, 1, -3, -2, 0.5, 7, -8), 0.5, -6),
            ('_testfunc_bitfield_by_value5',
             SubSub(-1, 1, -3, -2, 0.5, 7, -8), 0.5, -6),
        ]:
            with self.subTest(name=name, type=type(arg).__name__):
                func = dll[name]
                func.restype = c_double
                func.argtypes = (type(arg), POINTER(c_int))
                result = c_int()
                self.assertEqual(func(arg, byref(result)), x)
                self.assertEqual(result.value, total)

        func = dll._testfunc_bitfield_ret_struct
        func.argtypes = ()
        func.restype = Test10
        result = func()
        self.assertEqual((result.A, result.B, result.C, result.D, result.x),
                         (-1, 1, -3, -2, 0.5))

    @subTests("use_struct_util", [False, True])
    def test_do_not_share_pointer_type_cache_via_stginfo_clone(self, use_struct_util):
        # This test case calls PyCStgInfo_clone()
        # for the Mid and Vector class definitions
        # and checks that pointer_type cache not shared
        # between subclasses.
        if use_struct_util:
            @struct_util
            class Base:
                y: c_double
                x: c_double
        else:
            class Base(Structure):
                _fields_ = [('y', c_double),
                            ('x', c_double)]
        base_ptr = POINTER(Base)

        class Mid(Base):
            pass
        Mid._fields_ = []
        mid_ptr = POINTER(Mid)

        class Vector(Mid):
            pass

        vector_ptr = POINTER(Vector)

        self.assertIsNot(base_ptr, mid_ptr)
        self.assertIsNot(base_ptr, vector_ptr)
        self.assertIsNot(mid_ptr, vector_ptr)

    def test_struct_util_classvars(self):
        @struct_util
        class Foo:
            x: c_int
            not_a_field: ClassVar[int] = 42

        self.assertEqual(Foo(1).x, 1)

        with self.assertRaises(TypeError):
            Foo(2, 3)

        self.assertEqual(Foo.not_a_field, 42)

    def test_struct_util_misc(self):
        with self.assertRaises(TypeError):
            @struct_util
            class Foo:
                x: Annotated[c_int, 42]

        with self.assertRaises(ValueError):
            @struct_util(endian='notvalid')
            class Foo:
                pass

        @struct_util
        class Foo:
            pass

        self.assertEqual(Foo.__name__, "Foo")

    def test_string_annotations(self):
        from test.test_ctypes import struct_str_ann
        Point = struct_str_ann.Point
        fields = [('x', c_int), ('y', c_int)]
        self.assertEqual(Point._fields_, fields)


if __name__ == '__main__':
    unittest.main()
