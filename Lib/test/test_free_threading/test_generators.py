import concurrent.futures
import itertools
import threading
import unittest
from threading import Barrier
import random
import time

from test.support import threading_helper

threading_helper.requires_working_threading(module=True)


def random_sleep():
    delay_us = random.randint(50, 100)
    time.sleep(delay_us * 1e-6)

def random_string():
    return ''.join(random.choice('0123456789ABCDEF') for _ in range(10))

def set_gen_name(g, b):
    b.wait()
    random_sleep()
    g.__name__ = random_string()
    return g.__name__

def set_gen_qualname(g, b):
    b.wait()
    random_sleep()
    g.__qualname__ = random_string()
    return g.__qualname__


class TestFTGenerators(unittest.TestCase):
    NUM_THREADS = 4

    def concurrent_write_with_func(self, func):
        gen = (x for x in range(42))
        for j in range(1000):
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.NUM_THREADS) as executor:
                b = Barrier(self.NUM_THREADS)
                futures = {executor.submit(func, gen, b): i for i in range(self.NUM_THREADS)}
                for fut in concurrent.futures.as_completed(futures):
                    gen_name = fut.result()
                    self.assertEqual(len(gen_name), 10)

    def test_concurrent_write(self):
        with self.subTest(func=set_gen_name):
            self.concurrent_write_with_func(func=set_gen_name)
        with self.subTest(func=set_gen_qualname):
            self.concurrent_write_with_func(func=set_gen_qualname)

    def test_concurrent_send(self):
        def gen():
            yield 1
            yield 2
            yield 3
            yield 4
            yield 5

        def run_test(drive_generator):
            g = gen()
            values = []
            threading_helper.run_concurrently(drive_generator, self.NUM_THREADS, args=(g, values,))
            self.assertEqual(sorted(values), [1, 2, 3, 4, 5])

        def call_next(g, values):
            while True:
                try:
                    values.append(next(g))
                except ValueError:
                    continue
                except StopIteration:
                    break

        with self.subTest(method='next'):
            run_test(call_next)

        def call_send(g, values):
            while True:
                try:
                    values.append(g.send(None))
                except ValueError:
                    continue
                except StopIteration:
                    break

        with self.subTest(method='send'):
            run_test(call_send)

        def for_iter_gen(g, values):
            while True:
                try:
                    for value in g:
                        values.append(value)
                    else:
                        break
                except ValueError:
                    continue

        with self.subTest(method='for'):
            run_test(for_iter_gen)

    def test_concurrent_close(self):
        def gen():
            for i in range(10):
                yield i
                time.sleep(0.001)

        def drive_generator(g):
            while True:
                try:
                    for value in g:
                        if value == 5:
                            g.close()
                    else:
                        return
                except ValueError as e:
                    self.assertEqual(e.args[0], "generator already executing")

        g = gen()
        threading_helper.run_concurrently(drive_generator, self.NUM_THREADS, args=(g,))

    def test_concurrent_double_close_created_generator(self):
        def gen(a):
            yield a

        batches = [[gen([1, 2, 3]) for _ in range(200)] for _ in range(30)]
        barrier = Barrier(2)

        def closer():
            for batch in batches:
                barrier.wait()
                for g in batch:
                    g.close()

        threading_helper.run_concurrently([closer, closer])

    def test_concurrent_gi_yieldfrom(self):
        def gen_yield_from():
            yield from itertools.count()

        g = gen_yield_from()
        next(g)  # Put in FRAME_SUSPENDED_YIELD_FROM state

        def read_yieldfrom(gen):
            for _ in range(10000):
                self.assertIsNotNone(gen.gi_yieldfrom)

        threading_helper.run_concurrently(read_yieldfrom, self.NUM_THREADS, args=(g,))

    def test_gi_yieldfrom_close_race(self):
        def gen_yield_from():
            yield from itertools.count()

        g = gen_yield_from()
        next(g)

        done = threading.Event()

        def reader():
            while not done.is_set():
                g.gi_yieldfrom

        def closer():
            try:
                g.close()
            except ValueError:
                pass
            done.set()

        threading_helper.run_concurrently([reader, closer])

    def test_gi_frame_teardown_race(self):
        ROUNDS = 20000

        def gen():
            yield 1

        barrier = Barrier(2)
        shared = {}
        captured = []

        def reader():
            for _ in range(ROUNDS):
                barrier.wait()
                frame = shared['gen'].gi_frame
                if frame is not None:
                    captured.append(frame)
                barrier.wait()

        def driver():
            for _ in range(ROUNDS):
                g = gen()
                next(g)
                shared['gen'] = g
                barrier.wait()
                try:
                    next(g)
                except StopIteration:
                    pass
                barrier.wait()

        threading_helper.run_concurrently([reader, driver])
        shared.clear()
        for frame in captured:
            self.assertIsNotNone(frame.f_lineno)

    def test_concurrent_gi_frame(self):
        frames = set()
        def gen():
            for i in range(10000):
                yield i

        g = gen()
        done = threading.Event()

        def runner():
            for _ in g:
                pass
            done.set()

        def reader():
            while not done.is_set():
                frame = g.gi_frame
                if frame:
                    frame.f_code
                    frame.f_locals
                    frames.add(frame)
            self.assertIsNone(g.gi_frame)

        threading_helper.run_concurrently([runner, reader])
        self.assertEqual(len(frames), 1)

    def test_stopiteration_value_yield_from_race(self):
        exc = StopIteration((0, object()))

        class RaiseSharedStop:
            def __iter__(self):
                return self

            def __next__(self):
                raise exc

        def gen():
            res = yield from RaiseSharedStop()
            yield res

        def check_value(val):
            self.assertTrue(
                val is None or (isinstance(val, tuple) and len(val) == 2),
                val,
            )

        for use_init in (False, True):
            with self.subTest(use_init=use_init):
                done = threading.Event()
                # Use one writer for __init__ because BaseException_init
                # updates BaseException.args without a critical section.
                n_writers = 1 if use_init else 2
                barrier = Barrier(2 + n_writers)

                def reader():
                    barrier.wait()
                    while not done.is_set():
                        g = gen()
                        check_value(next(g))

                def writer():
                    barrier.wait()
                    try:
                        for i in range(2000):
                            if use_init:
                                exc.__init__((i, object()))
                            elif i % 3 == 0:
                                del exc.value
                            else:
                                exc.value = (i, object())
                    finally:
                        done.set()

                funcs = [reader, reader] + [writer] * n_writers
                threading_helper.run_concurrently(funcs)

    def test_stopiteration_value_throw_race(self):
        exc = StopIteration((0, object()))

        class ThrowSharedStop:
            def __iter__(self):
                return self

            def __next__(self):
                return 1

            def throw(self, *args):
                raise exc

        def gen():
            res = yield from ThrowSharedStop()
            yield res

        def check_value(val):
            self.assertTrue(
                val is None or (isinstance(val, tuple) and len(val) == 2),
                val,
            )

        for use_init in (False, True):
            with self.subTest(use_init=use_init):
                done = threading.Event()
                n_writers = 1 if use_init else 2
                barrier = Barrier(2 + n_writers)

                def reader():
                    barrier.wait()
                    while not done.is_set():
                        g = gen()
                        next(g)
                        check_value(g.throw(ValueError))

                def writer():
                    barrier.wait()
                    try:
                        for i in range(2000):
                            if use_init:
                                exc.__init__((i, object()))
                            elif i % 3 == 0:
                                del exc.value
                            else:
                                exc.value = (i, object())
                    finally:
                        done.set()

                funcs = [reader, reader] + [writer] * n_writers
                threading_helper.run_concurrently(funcs)

    def test_stopiteration_uninitialized_value(self):
        exc = StopIteration.__new__(StopIteration)

        class RaiseUninitializedStop:
            def __iter__(self):
                return self

            def __next__(self):
                raise exc

        class ThrowUninitializedStop:
            def __iter__(self):
                return self

            def __next__(self):
                return 1

            def throw(self, *args):
                raise exc

        def yf_gen():
            res = yield from RaiseUninitializedStop()
            yield res

        def throw_gen():
            res = yield from ThrowUninitializedStop()
            yield res

        self.assertIsNone(next(yf_gen()))

        g = throw_gen()
        self.assertEqual(next(g), 1)
        self.assertIsNone(g.throw(ValueError))
