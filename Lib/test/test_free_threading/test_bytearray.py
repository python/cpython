import itertools
import random
import unittest

from test.support import threading_helper

threading_helper.requires_working_threading(module=True)


NTHREADS = 8
ITERATIONS = 50_000
SIZES = (1, 2, 5, 17, 64, 100, 513)


def slice_assign(ba, n):
    ba[:] = b"z" * n

def slice_assign_empty(ba, n):
    ba[:] = b""

def delete_all(ba, n):
    del ba[:]

def clear(ba, n):
    ba.clear()

def resize(ba, n):
    ba.resize(n)

def resize_to_zero(ba, n):
    ba.resize(0)

def extend(ba, n):
    ba.extend(b"z" * n)

def repeat_by_zero(ba, n):
    ba *= 0

def pop_last(ba, n):
    ba[:] = b"z"
    ba.pop()

def remove_last(ba, n):
    ba[:] = b"z"
    ba.remove(ord("z"))

def take_bytes_all(ba, n):
    ba.take_bytes()

def take_bytes_some(ba, n):
    ba.take_bytes(n)


OPERATIONS = (
    slice_assign, slice_assign_empty, delete_all, clear, resize,
    resize_to_zero, extend, repeat_by_zero, pop_last, remove_last,
    take_bytes_all, take_bytes_some,
)


class TestBytearrayResize(unittest.TestCase):
    def test_concurrent_resize(self):
        # The storage of a bytearray created by one thread is resized, or
        # emptied, by other threads while the bytearray is locked.  This must
        # not release the lock in the middle of the operation.
        shared = [bytearray(64)]
        seeds = itertools.count()

        def worker():
            rnd = random.Random(next(seeds))
            for _ in range(ITERATIONS):
                size = rnd.choice(SIZES)
                if rnd.randrange(4) == 0:
                    # Replace the bytearray: its storage is created by this
                    # thread and then resized by the other threads.
                    shared[0] = bytearray(size)
                    continue
                ba = shared[0]
                try:
                    ba[:] = b"z" * size
                    rnd.choice(OPERATIONS)(ba, size)
                except (IndexError, ValueError):
                    pass

        threading_helper.run_concurrently(worker, nthreads=NTHREADS)
        self.assertIsInstance(shared[0], bytearray)

    def test_operations(self):
        # Every operation used by the concurrent test works on its own.
        for operation in OPERATIONS:
            with self.subTest(operation=operation.__name__):
                ba = bytearray(b"abc")
                try:
                    operation(ba, 2)
                except (IndexError, ValueError):
                    self.fail("operation failed on a non-empty bytearray")
                self.assertIsInstance(ba, bytearray)


if __name__ == "__main__":
    unittest.main()
