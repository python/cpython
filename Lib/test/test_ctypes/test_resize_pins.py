import threading
import unittest
from ctypes import (Structure, Union, sizeof, resize, pointer,
                    c_int, c_longlong, c_char)
from test.support import disable_gc, gc_collect, threading_helper


BIG = 1 << 20


class Inner(Structure):
    _fields_ = [("x", c_longlong)]


class Middle(Structure):
    _fields_ = [("pad", c_char * 16), ("inner", Inner)]


class Outer(Structure):
    _fields_ = [("pad", c_char * 4080), ("middle", Middle), ("n", c_int)]


class ResizeWithSubObjectTest(unittest.TestCase):
    # gh-162539: a sub-object such as ``s.field`` or ``array[i]`` points
    # into the memory block of the object it came from.  resize() may move
    # or free that block, so it must refuse while a sub-object is alive.

    def check_resizable(self, owner):
        resize(owner, BIG)
        self.assertEqual(sizeof(owner), BIG)

    def test_structure_field(self):
        s = Outer()
        middle = s.middle
        self.assertRaises(BufferError, resize, s, BIG)
        self.assertEqual(sizeof(s), sizeof(Outer))
        middle.inner.x = 5          # still writes into s's memory
        self.assertEqual(s.middle.inner.x, 5)
        del middle
        self.check_resizable(s)
        self.assertEqual(s.middle.inner.x, 5)

    def test_union_field(self):
        class U(Union):
            _fields_ = [("inner", Inner), ("n", c_int)]
        u = U()
        inner = u.inner
        self.assertRaises(BufferError, resize, u, BIG)
        del inner
        self.check_resizable(u)

    def test_nested_sub_object(self):
        s = Outer()
        inner = s.middle.inner      # the temporary s.middle is freed here
        self.assertRaises(BufferError, resize, s, BIG)
        del inner
        self.check_resizable(s)

    def test_nested_sub_object_keeps_chain_pinned(self):
        s = Outer()
        middle = s.middle
        inner = middle.inner
        del middle                  # inner still references it
        self.assertRaises(BufferError, resize, s, BIG)
        del inner
        self.check_resizable(s)

    def test_array_item(self):
        a = (Inner * 600)()
        item = a[599]
        self.assertRaises(BufferError, resize, a, BIG)
        del item
        self.check_resizable(a)

    def test_array_slice_items(self):
        # Slicing an array of structures returns a list of sub-objects.
        a = (Inner * 4)()
        items = a[1:3]
        self.assertRaises(BufferError, resize, a, BIG)
        del items
        self.check_resizable(a)

    def test_array_of_arrays(self):
        a = (c_int * 4 * 300)()
        row = a[299]
        self.assertRaises(BufferError, resize, a, BIG)
        del row
        self.check_resizable(a)

    def test_many_sub_objects(self):
        s = Outer()
        subs = [s.middle for _ in range(10)]
        for _ in range(9):
            subs.pop()
            self.assertRaises(BufferError, resize, s, BIG)
        subs.pop()
        self.check_resizable(s)

    def test_simple_field_is_not_a_sub_object(self):
        # Fields of simple types return Python values, not sub-objects.
        s = Outer()
        n = s.n
        x = s.middle.inner.x
        self.check_resizable(s)
        self.assertEqual((n, x), (0, 0))

    def test_temporary_sub_objects(self):
        s = Outer()
        s.middle.inner.x = 7
        self.assertEqual(s.middle.inner.x, 7)
        self.check_resizable(s)

    def test_pointer_contents_do_not_pin_the_pointer(self):
        # The memory of p.contents and p[0] belongs to the pointed-to
        # object, not to the pointer, so the pointer itself can be resized.
        p = pointer(Inner())
        contents = p.contents
        item = p[0]
        self.check_resizable(p)
        del contents, item

    def test_sub_object_in_reference_cycle(self):
        # The garbage collector may clear the owner before the sub-object.
        # Either order must leave the objects in a consistent state.
        for _ in range(20):
            s = Outer()
            middle = s.middle
            s.ref = middle          # s -> __dict__ -> middle -> s
            del s, middle
            gc_collect()

    def test_sub_object_released_by_gc(self):
        s = Outer()
        with disable_gc():
            middle = s.middle
            holder = [middle]
            holder.append(holder)   # a cycle that only the GC frees
            del middle, holder
            self.assertRaises(BufferError, resize, s, BIG)
        gc_collect()
        self.check_resizable(s)

    @threading_helper.requires_working_threading()
    def test_concurrent_sub_objects_and_resize(self):
        # resize() must either succeed or raise BufferError, and never
        # move the block under a sub-object that is being used.
        a = (Inner * 64)()
        results = []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                item = a[63]
                item.x += 1
                del item

        def resizer():
            outcomes = set()
            for i in range(2000):
                try:
                    resize(a, sizeof(Inner * 64) + (16 if i & 1 else 4096))
                    outcomes.add("ok")
                except BufferError:
                    outcomes.add("pinned")
            results.append(outcomes)

        readers = [threading.Thread(target=reader) for _ in range(4)]
        resizers = [threading.Thread(target=resizer) for _ in range(2)]
        with threading_helper.start_threads(readers + resizers):
            for t in resizers:
                t.join()
            stop.set()
        self.assertEqual(len(results), 2)
        for outcomes in results:
            self.assertLessEqual(outcomes, {"ok", "pinned"})


if __name__ == "__main__":
    unittest.main()
