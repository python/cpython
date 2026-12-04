import unittest
from ctypes import (Structure, sizeof, resize, c_int, c_longlong, c_double,
                    c_bool, c_uint32, c_char)


class VarSizeTest(unittest.TestCase):
    def test_resize(self):
        class X(Structure):
            _fields_ = [("item", c_int),
                        ("array", c_int * 1)]

        self.assertEqual(sizeof(X), sizeof(c_int) * 2)
        x = X()
        x.item = 42
        x.array[0] = 100
        self.assertEqual(sizeof(x), sizeof(c_int) * 2)

        # make room for one additional item
        new_size = sizeof(X) + sizeof(c_int) * 1
        resize(x, new_size)
        self.assertEqual(sizeof(x), new_size)
        self.assertEqual((x.item, x.array[0]), (42, 100))

        # make room for 10 additional items
        new_size = sizeof(X) + sizeof(c_int) * 9
        resize(x, new_size)
        self.assertEqual(sizeof(x), new_size)
        self.assertEqual((x.item, x.array[0]), (42, 100))

        # make room for one additional item
        new_size = sizeof(X) + sizeof(c_int) * 1
        resize(x, new_size)
        self.assertEqual(sizeof(x), new_size)
        self.assertEqual((x.item, x.array[0]), (42, 100))

    def test_array_invalid_length(self):
        # cannot create arrays with non-positive size
        self.assertRaises(ValueError, lambda: c_int * -1)
        self.assertRaises(ValueError, lambda: c_int * -3)

    def test_zerosized_array(self):
        array = (c_int * 0)()
        # accessing elements of zero-sized arrays raise IndexError
        self.assertRaises(IndexError, array.__setitem__, 0, None)
        self.assertRaises(IndexError, array.__getitem__, 0)
        self.assertRaises(IndexError, array.__setitem__, 1, None)
        self.assertRaises(IndexError, array.__getitem__, 1)
        self.assertRaises(IndexError, array.__setitem__, -1, None)
        self.assertRaises(IndexError, array.__getitem__, -1)


class ResizeDuringStoreTest(unittest.TestCase):
    # gh-162539: converting the value being stored can run Python code.
    # If that code resized the object, the store wrote into the freed
    # memory block.  resize() must refuse while a store is running.

    BIG = 1 << 20

    def resizer(self, target, value):
        test = self
        class Resizer:
            def _resize(self):
                with test.assertRaises(BufferError):
                    resize(target, test.BIG)
            def __index__(self):
                self._resize()
                return value
            def __float__(self):
                self._resize()
                return float(value)
            def __bool__(self):
                self._resize()
                return bool(value)
        return Resizer()

    def check_released(self, owner):
        # The store is over, so the memory can be resized again.
        resize(owner, self.BIG)
        self.assertEqual(sizeof(owner), self.BIG)

    def test_structure_field(self):
        class S(Structure):
            _fields_ = [("pad", c_char * 4080), ("val", c_longlong)]
        s = S()
        s.val = self.resizer(s, 42)
        self.assertEqual(s.val, 42)
        self.check_released(s)

    def test_structure_field_float_and_bool(self):
        class S(Structure):
            _fields_ = [("d", c_double), ("b", c_bool)]
        s = S()
        s.d = self.resizer(s, 1.5)
        s.b = self.resizer(s, 1)
        self.assertEqual((s.d, s.b), (1.5, True))
        self.check_released(s)

    def test_bit_field(self):
        class S(Structure):
            _fields_ = [("pad", c_uint32), ("val", c_uint32, 5)]
        s = S()
        s.val = self.resizer(s, 3)
        self.assertEqual(s.val, 3)
        self.check_released(s)

    def test_array_item(self):
        a = (c_longlong * 600)()
        a[599] = self.resizer(a, 7)
        self.assertEqual(a[599], 7)
        self.check_released(a)

    def test_simple_value(self):
        v = c_longlong()
        resize(v, 4096)
        v.value = self.resizer(v, 9)
        self.assertEqual(v.value, 9)
        self.check_released(v)

    def test_nested_structure_field(self):
        # The store goes through a sub-object; the outer object owns the
        # memory and is the one that must not be resized.
        class P(Structure):
            _fields_ = [("x", c_longlong)]
        class S(Structure):
            _fields_ = [("pad", c_char * 4080), ("p", P)]
        s = S()
        s.p.x = self.resizer(s, 5)
        self.assertEqual(s.p.x, 5)
        self.check_released(s)

    def test_tuple_to_structure(self):
        # A tuple is converted by calling the field's type with it.
        class P(Structure):
            _fields_ = [("x", c_longlong)]
        class S(Structure):
            _fields_ = [("pad", c_char * 4080), ("p", P)]
        s = S()
        s.p = (self.resizer(s, 6),)
        self.assertEqual(s.p.x, 6)
        self.check_released(s)

    def test_failed_conversion_releases(self):
        class Bad:
            def __index__(self):
                raise ZeroDivisionError
        v = c_int()
        with self.assertRaises(ZeroDivisionError):
            v.value = Bad()
        a = (c_int * 4)()
        with self.assertRaises(ZeroDivisionError):
            a[0] = Bad()
        self.check_released(v)
        self.check_released(a)


if __name__ == "__main__":
    unittest.main()
