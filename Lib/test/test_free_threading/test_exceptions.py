import threading
import unittest
import copy

from test.support import threading_helper

threading_helper.requires_working_threading(module=True)
class ExceptionTests(unittest.TestCase):
    def test_setstate_data_race(self):
        E = Exception()

        def func():
            for i in range(100):
                setattr(E, 'x', i)
                copy.copy(E)

        threading_helper.run_concurrently(func, nthreads=4)

    def test_stopiteration_value_init_attr_race(self):
        exc = StopIteration((0, object()))
        done = threading.Event()
        barrier = threading.Barrier(3)

        def reader():
            barrier.wait()
            while not done.is_set():
                val = exc.value
                self.assertTrue(
                    isinstance(val, tuple) and len(val) == 2,
                    val,
                )

        def writer():
            barrier.wait()
            try:
                for i in range(5000):
                    exc.__init__((i, object()))
            finally:
                done.set()

        threading_helper.run_concurrently([reader, reader, writer])
