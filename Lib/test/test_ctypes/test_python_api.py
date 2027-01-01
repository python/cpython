import _ctypes
import ctypes
import sys
import unittest
from test import support
from ctypes import (pythonapi, POINTER, create_string_buffer, sizeof,
                    py_object, c_char_p, c_char, c_long, c_size_t,
                    c_bool, c_byte, c_short, c_ushort, c_float, c_double)
from ctypes.util import wrap_dll_function


class PythonAPITestCase(unittest.TestCase):
    def test_PyBytes_FromStringAndSize(self):
        PyBytes_FromStringAndSize = pythonapi.PyBytes_FromStringAndSize

        PyBytes_FromStringAndSize.restype = py_object
        PyBytes_FromStringAndSize.argtypes = c_char_p, c_size_t

        self.assertEqual(PyBytes_FromStringAndSize(b"abcdefghi", 3), b"abc")

    @support.refcount_test
    def test_PyString_FromString(self):
        pythonapi.PyBytes_FromString.restype = py_object
        pythonapi.PyBytes_FromString.argtypes = (c_char_p,)

        s = b"abc"
        refcnt = sys.getrefcount(s)
        pyob = pythonapi.PyBytes_FromString(s)
        self.assertEqual(sys.getrefcount(s), refcnt)
        self.assertEqual(s, pyob)
        del pyob
        self.assertEqual(sys.getrefcount(s), refcnt)

    @support.refcount_test
    def test_PyLong_Long(self):
        ref42 = sys.getrefcount(42)
        pythonapi.PyLong_FromLong.restype = py_object
        self.assertEqual(pythonapi.PyLong_FromLong(42), 42)

        self.assertEqual(sys.getrefcount(42), ref42)

        pythonapi.PyLong_AsLong.argtypes = (py_object,)
        pythonapi.PyLong_AsLong.restype = c_long

        res = pythonapi.PyLong_AsLong(42)
        # Small int refcnts don't change
        self.assertEqual(sys.getrefcount(res), ref42)
        del res
        self.assertEqual(sys.getrefcount(42), ref42)

    @support.refcount_test
    def test_PyObj_FromPtr(self):
        s = object()
        ref = sys.getrefcount(s)
        # id(python-object) is the address
        pyobj = _ctypes.PyObj_FromPtr(id(s))
        self.assertIs(s, pyobj)

        self.assertEqual(sys.getrefcount(s), ref + 1)
        del pyobj
        self.assertEqual(sys.getrefcount(s), ref)

    def test_PyOS_snprintf(self):
        PyOS_snprintf = pythonapi.PyOS_snprintf
        PyOS_snprintf.argtypes = POINTER(c_char), c_size_t, c_char_p

        buf = create_string_buffer(256)
        PyOS_snprintf(buf, sizeof(buf), b"Hello from %s", b"ctypes")
        self.assertEqual(buf.value, b"Hello from ctypes")

        PyOS_snprintf(buf, sizeof(buf), b"Hello from %s (%d, %d, %d)", b"ctypes", 1, 2, 3)
        self.assertEqual(buf.value, b"Hello from ctypes (1, 2, 3)")

        # Test truncated output
        small = create_string_buffer(14)
        rv = PyOS_snprintf(small, sizeof(small), b"Hello from %s", b"ctypes")
        self.assertEqual(rv, len(b"Hello from ctypes"))
        self.assertEqual(small.raw, b"Hello from ct\0")

        # not enough arguments
        self.assertRaises(TypeError, PyOS_snprintf, buf)

    @unittest.skipIf(getattr(ctypes, 'libffi_version_info', ()) < (3, 4),
                     'variadic arguments are not checked')
    def test_small_variadic_arguments(self):
        PyOS_snprintf = pythonapi.PyOS_snprintf
        PyOS_snprintf.argtypes = POINTER(c_char), c_size_t, c_char_p
        buf = create_string_buffer(256)

        with self.assertRaisesRegex(ctypes.ArgumentError,
                                    'argument 5: c_float .* use c_double'):
            PyOS_snprintf(buf, sizeof(buf), b"%d %f", 1, c_float(1.5))
        for arg in c_bool(True), c_char(b'x'), c_byte(1), c_ushort(1):
            with self.subTest(arg=arg):
                with self.assertRaisesRegex(ctypes.ArgumentError,
                                            'argument 4: .* use c_int'):
                    PyOS_snprintf(buf, sizeof(buf), b"%d", arg)

    def test_variadic(self):
        # gh-114810: "..." in argtypes declares a variadic function.
        PyOS_snprintf = pythonapi.PyOS_snprintf
        PyOS_snprintf.argtypes = POINTER(c_char), c_size_t, c_char_p, ...
        buf = create_string_buffer(256)

        for fmt, args, expected in [
            (b"abc", (), b"abc"),
            (b"%d %s", (1, b"abc"), b"1 abc"),
            (b"%.2f", (1.25,), b"1.25"),
            (b"%.2f", (c_double(-1.25),), b"-1.25"),
            (b"%d %d", (True, -5), b"1 -5"),
            (b"%d %.2f " * 8, (-5, 1.25) * 8, b"-5 1.25 " * 8),
        ]:
            with self.subTest(fmt=fmt, args=args):
                PyOS_snprintf(buf, sizeof(buf), fmt, *args)
                self.assertEqual(buf.value, expected)

        self.assertRaises(TypeError, PyOS_snprintf, buf, sizeof(buf))
        for arg, expected in [
            (c_float(1.5), 'use c_double'),
            (c_bool(True), 'use c_int'),
            (c_char(b"x"), 'use c_int'),
            (c_ushort(1), 'use c_int'),
        ]:
            with self.subTest(arg=arg):
                with self.assertRaisesRegex(ctypes.ArgumentError,
                                            f'argument 5: .*{expected}$'):
                    PyOS_snprintf(buf, sizeof(buf), b"%d %d", 1, arg)

    def test_variadic_with_types(self):
        PyOS_snprintf = pythonapi.PyOS_snprintf
        PyOS_snprintf.argtypes = (POINTER(c_char), c_size_t, c_char_p, ...,
                                  c_char_p, ctypes.c_int, c_double)
        buf = create_string_buffer(256)
        PyOS_snprintf(buf, sizeof(buf), b"%s %d %.2f", b"abc", -5, 1.25)
        self.assertEqual(buf.value, b"abc -5 1.25")
        # extra arguments
        PyOS_snprintf(buf, sizeof(buf), b"%s %d %.2f %.2f %d",
                      b"abc", -5, 1.25, 2.5, 7)
        self.assertEqual(buf.value, b"abc -5 1.25 2.50 7")

        with self.assertRaisesRegex(ctypes.ArgumentError, 'argument 5'):
            PyOS_snprintf(buf, sizeof(buf), b"%s %d %f", b"abc", 1.5, 1.5)
        with self.assertRaisesRegex(TypeError, r'at least 6 arguments \(5 given'):
            PyOS_snprintf(buf, sizeof(buf), b"%s %d", b"abc", 1)

    def test_variadic_errors(self):
        func = pythonapi.PyOS_snprintf
        with self.assertRaisesRegex(TypeError, 'more than one Ellipsis'):
            func.argtypes = POINTER(c_char), ..., c_char_p, ...
        with self.assertRaisesRegex(TypeError, 'item 3 .*use c_double'):
            func.argtypes = POINTER(c_char), ..., c_float
        with self.assertRaisesRegex(TypeError, 'item 4 .*use c_int'):
            func.argtypes = POINTER(c_char), ..., c_char_p, c_short
        func.argtypes = POINTER(c_char), ..., POINTER(c_short), c_float * 2
        proto = ctypes.CFUNCTYPE(None, c_char_p, ...)
        with self.assertRaisesRegex(TypeError, 'variadic callback'):
            proto(print)
        with self.assertRaisesRegex(TypeError, 'paramflags'):
            proto(('PyOS_snprintf', pythonapi), ((1, 'a'), (1, 'b')))
        if hasattr(ctypes, 'WINFUNCTYPE'):
            with self.assertRaisesRegex(TypeError, 'cdecl'):
                ctypes.WINFUNCTYPE(None, c_char_p, ...)

    def test_wrap_dll_function_variadic(self):
        @wrap_dll_function(pythonapi)
        def PyOS_snprintf(str: POINTER(c_char), size: c_size_t,
                          format: c_char_p, *args) -> ctypes.c_int:
            pass
        buf = create_string_buffer(256)
        PyOS_snprintf(buf, sizeof(buf), b"%d %.2f", 1, 1.25)
        self.assertEqual(buf.value, b"1 1.25")

    def test_pyobject_repr(self):
        self.assertEqual(repr(py_object()), "py_object(<NULL>)")
        self.assertEqual(repr(py_object(42)), "py_object(42)")
        self.assertEqual(repr(py_object(object)), "py_object(%r)" % object)


if __name__ == "__main__":
    unittest.main()
