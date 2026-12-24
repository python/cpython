import unittest

from threading import Thread, Barrier, Event
from unittest import TestCase

from test.support import threading_helper


NTHREAD = 10
OBJECT_COUNT = 5_000


class C:
    def __init__(self, v):
        self.v = v


@threading_helper.requires_working_threading()
class TestList(TestCase):
    def test_racing_iter_append(self):
        l = []

        barrier = Barrier(NTHREAD + 1)
        def writer_func(l):
            barrier.wait()
            for i in range(OBJECT_COUNT):
                l.append(C(i + OBJECT_COUNT))

        def reader_func(l):
            barrier.wait()
            while True:
                count = len(l)
                for i, x in enumerate(l):
                    self.assertEqual(x.v, i + OBJECT_COUNT)
                if count == OBJECT_COUNT:
                    break

        writer = Thread(target=writer_func, args=(l,))
        readers = []
        for x in range(NTHREAD):
            reader = Thread(target=reader_func, args=(l,))
            readers.append(reader)
            reader.start()

        writer.start()
        writer.join()
        for reader in readers:
            reader.join()

    def test_racing_iter_extend(self):
        l = []

        barrier = Barrier(NTHREAD + 1)
        def writer_func():
            barrier.wait()
            for i in range(OBJECT_COUNT):
                l.extend([C(i + OBJECT_COUNT)])

        def reader_func():
            barrier.wait()
            while True:
                count = len(l)
                for i, x in enumerate(l):
                    self.assertEqual(x.v, i + OBJECT_COUNT)
                if count == OBJECT_COUNT:
                    break

        writer = Thread(target=writer_func)
        readers = []
        for x in range(NTHREAD):
            reader = Thread(target=reader_func)
            readers.append(reader)
            reader.start()

        writer.start()
        writer.join()
        for reader in readers:
            reader.join()

    def test_extend_after_pop_does_not_expose_stale_items(self):
        # gh-164480: extend() used to publish the new size before
        # filling the new slots, so a lock-free reader could observe
        # the stale pointer pop() had left in a spare slot -- a value
        # that had already been removed from the list.
        lst = [0] * 1000
        removed = 0  # items 1..removed have all been popped
        done = Event()
        stale = []

        def writer():
            nonlocal removed
            for k in range(1, 2001):
                lst.extend([k] * 500)
                for _ in range(500):
                    lst.pop()
                removed = k
                lst.extend([0] * 500)
                del lst[1000:]
            done.set()

        def reader():
            while not done.is_set():
                already_removed = removed
                try:
                    value = lst[1499]
                except IndexError:
                    continue
                if 0 < value <= already_removed:
                    stale.append(value)
                    return

        threads = [Thread(target=writer),
                   Thread(target=reader),
                   Thread(target=reader)]
        with threading_helper.start_threads(threads):
            pass
        self.assertEqual(stale, [])

    def test_store_list_int(self):
        def copy_back_and_forth(b, l):
            b.wait()
            for _ in range(100):
                l[0] = l[1]
                l[1] = l[0]

        l = [0, 1]
        barrier = Barrier(NTHREAD)
        threads = [Thread(target=copy_back_and_forth, args=(barrier, l))
                   for _ in range(NTHREAD)]
        with threading_helper.start_threads(threads):
            pass

    def test_reverse(self):
        def reverse_list(b, l):
            b.wait()
            for _ in range(100):
                l.reverse()

        def reader_list(b, l):
            b.wait()
            for _ in range(100):
                for i in range(10):
                    self.assertTrue(0 <= l[i] < 10)

        l = list(range(10))
        barrier = Barrier(2)
        threads = [Thread(target=reverse_list, args=(barrier, l)),
                   Thread(target=reader_list, args=(barrier, l))]
        with threading_helper.start_threads(threads):
            pass

    def test_slice_assignment1(self):
        def assign_slice(b, l):
            b.wait()
            for _ in range(100):
                l[2:5] = [7, 8, 9]

        def reader_list(b, l):
            b.wait()
            for _ in range(100):
                self.assertIn(l[2], (2, 7))
                self.assertIn(l[3], (3, 8))
                self.assertIn(l[4], (4, 9))

        l = list(range(10))
        barrier = Barrier(2)
        threads = [Thread(target=assign_slice, args=(barrier, l)),
                   Thread(target=reader_list, args=(barrier, l))]
        with threading_helper.start_threads(threads):
            pass

    def test_slice_assignment2(self):
        def assign_slice(b, l):
            b.wait()
            for _ in range(100):
                l[::2] = [10, 11, 12, 13, 14]

        def reader_list(b, l):
            b.wait()
            for _ in range(100):
                for i in range(0, 10, 2):
                    self.assertIn(l[i], (i, 10 + i // 2))

        l = list(range(10))
        barrier = Barrier(2)
        threads = [Thread(target=assign_slice, args=(barrier, l)),
                   Thread(target=reader_list, args=(barrier, l))]
        with threading_helper.start_threads(threads):
            pass

    # gh-145036: race condition with list.__sizeof__()
    def test_list_sizeof_free_threaded_build(self):
        L = []

        def mutate_function():
            for _ in range(100):
                L.append(1)
                L.pop()

        def size_function():
            for _ in range(100):
                L.__sizeof__()

        threads = []
        for _ in range(4):
            threads.append(Thread(target=mutate_function))
            threads.append(Thread(target=size_function))

        with threading_helper.start_threads(threads):
            pass


if __name__ == "__main__":
    unittest.main()
