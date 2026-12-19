import collections
import functools
import os
import sys
import unittest
from threading import (Thread, Barrier, Lock, current_thread, get_ident,
                       main_thread)
from itertools import (chain, combinations, combinations_with_replacement,
                       permutations, product)
from test import support, test_itertools
from test.support import import_helper, threading_helper


threading_helper.requires_working_threading(module=True)

def test_concurrent_iteration(iterator, number_of_threads):
    barrier = Barrier(number_of_threads)
    def iterator_worker(it):
        barrier.wait()
        while True:
            try:
                _ = next(it)
            except StopIteration:
                return

    worker_threads = []
    for ii in range(number_of_threads):
        worker_threads.append(
            Thread(target=iterator_worker, args=[iterator]))

    with threading_helper.start_threads(worker_threads):
        pass

    barrier.reset()


# Maps the name used in the error message to a callable creating the
# iterator from a pool of 6 items.
ITERATORS = {
    'product': lambda pool: product(pool[:3], repeat=3),
    'combinations': lambda pool: combinations(pool[:6], 3),
    'combinations_with_replacement':
        lambda pool: combinations_with_replacement(pool[:4], 3),
    'permutations': lambda pool: permutations(pool[:4], 3),
}


class Item:
    # Unlike small integers, not immortal: owned by the creating thread.
    def __init__(self, value):
        self.value = value

    def __repr__(self):
        return f"Item({self.value})"


def changed(a, b):
    return {i for i, (x, y) in enumerate(zip(a, b)) if x is not y}


class ItertoolsThreading(unittest.TestCase):

    assert_already_executing = (
        test_itertools.TestAlreadyExecuting.assert_already_executing)

    @threading_helper.reap_threads
    def test_combinations(self):
        number_of_threads = 10
        number_of_iterations = 24

        for it in range(number_of_iterations):
            iterator = combinations((1, 2, 3, 4, 5), 2)
            test_concurrent_iteration(iterator, number_of_threads)

    @threading_helper.reap_threads
    def test_product(self):
        number_of_threads = 10
        number_of_iterations = 24

        for it in range(number_of_iterations):
            iterator = product((1, 2, 3, 4, 5), (10, 20, 30))
            test_concurrent_iteration(iterator, number_of_threads)

    @support.thread_unsafe("uses pending calls of the main thread")
    @unittest.skipIf(sys._is_gil_enabled(), "the GIL is enabled")
    @threading_helper.reap_threads
    def test_next_releases_result_owned_by_other_thread(self):
        # next() copies the result tuple when something else refers to it
        # and releases the old tuple.  When another thread owns the old
        # tuple, the release can run destructors queued for that thread,
        # and these can suspend the critical section of the iterator.
        self.check_next_during_release(self.check_result_owned_by_main)

    @support.thread_unsafe("uses pending calls of the main thread")
    @unittest.skipIf(sys._is_gil_enabled(), "the GIL is enabled")
    @threading_helper.reap_threads
    def test_next_releases_item_owned_by_other_thread(self):
        # next() updates its own result tuple in place and releases the
        # replaced items.  When another thread owns such an item, the
        # release can run destructors queued for that thread too.
        self.check_next_during_release(self.check_item_owned_by_main)

    def check_next_during_release(self, check):
        _testcapi = import_helper.import_module("_testcapi")
        if current_thread() is not main_thread():
            self.skipTest("needs the main thread")
        for name, factory in ITERATORS.items():
            with self.subTest(iterator=name):
                # The GIL can be enabled at run time, and the main thread
                # spins below without releasing it.
                if sys._is_gil_enabled():
                    self.skipTest("the GIL is enabled")
                check(_testcapi, factory)

    def check_result_owned_by_main(self, _testcapi, factory):
        pool = range(6)
        expected = list(factory(pool))
        # Start where the two concurrent steps change a position that the
        # following step keeps, so that a result built on a stale tuple shows.
        k = next(k for k in range(1, len(expected) - 2)
                 if changed(expected[k], expected[k + 1])
                    - changed(expected[k + 1], expected[k + 2]))
        expected = expected[k - 1:]
        it = factory(pool)
        for _ in range(k):
            item = next(it)
        # The result tuple of the iterator is now owned by this thread.
        self.assertEqual(item, expected[0])
        del item
        # The worker thread copies the result tuple and releases the old one.
        self.check_concurrent_next(_testcapi, it, expected, lambda: None)

    def check_item_owned_by_main(self, _testcapi, factory):
        # The items are owned by this thread.
        pool = [Item(i) for i in range(6)]
        expected = list(factory(pool))
        # The step of the worker thread replaces at least two items.
        m = next(m for m in range(len(expected) - 3)
                 if len(changed(expected[m], expected[m + 1])) >= 2)
        old = expected[m]
        gone = changed(old, expected[m + 1])
        # One reference for each place of a replaced item in the result.
        extra = [x for x in old if any(x is old[i] for i in gone)]
        expected = expected[m:]
        it = factory(pool)
        first = []

        def prepare():
            # Runs in the worker thread, which then owns the result tuple and
            # updates it in place.  Dropping the references in "extra"
            # leaves no reference of the worker thread on the replaced
            # items, so that releasing them goes through this thread.
            for _ in range(m + 1):
                item = next(it)
            first.append(item == old)
            del item
            extra.clear()

        self.check_concurrent_next(_testcapi, it, expected, prepare)
        self.assertEqual(first, [True])

    def check_concurrent_next(self, _testcapi, it, expected, prepare):
        # A worker thread calls next(it) while this thread is blocked in
        # write() with a destructor queued for it.  next() releases an object
        # owned by this thread, which runs the queued destructor in the
        # worker thread, inside next().  The destructor calls next(it) from
        # a third thread and waits for it.
        results = {"in_next": False}

        class Hook:
            def __del__(self):
                results["del_thread"] = get_ident()
                results["del_in_next"] = results["in_next"]
                def other():
                    try:
                        results["other"] = next(it)
                    except BaseException as exc:
                        results["other"] = exc
                thread = Thread(target=other)
                thread.start()
                thread.join()

        holder = [Hook()]  # owned by this thread
        ready = Lock()
        ready.acquire()
        spinning = [None]
        # More than a pipe holds (1 MiB on Linux with 64 KiB pages).
        payload = b"x" * (1 << 22)
        r, w = os.pipe()
        fds = {r, w}

        def close(fd):
            if fd in fds:
                fds.discard(fd)
                os.close(fd)

        def worker():
            added = 0
            try:
                prepare()
                ready.acquire()
                # The main thread now runs C code that does not handle
                # pending work.  Release the last reference to the hook
                # here, so that it is queued for the main thread, then make
                # the main thread block in write() before it handles that
                # queue.  The pending call must not run Python code.
                holder.clear()
                added = _testcapi._pending_threadfunc(
                    functools.partial(os.write, w, payload))
            except BaseException as exc:
                results["worker"] = exc
            finally:
                spinning.clear()
            if not added:
                results.setdefault("worker", "pending call not added")
                return
            try:
                # Data in the pipe: the main thread is in write().
                if os.read(r, 1):
                    results["in_next"] = True
                    try:
                        results["mine"] = next(it)
                    except BaseException as exc:
                        results["mine"] = exc
                    results["in_next"] = False
                # Read until the main thread closes the pipe.
                while os.read(r, 1 << 16):
                    pass
            except BaseException as exc:
                results["worker"] = exc
            finally:
                close(r)

        try:
            with support.disable_gc():
                thread = Thread(target=worker)
                thread.start()
                try:
                    collections.deque(chain(iter(ready.release, None),
                                            iter(spinning.__len__, 0)),
                                      maxlen=0)
                finally:
                    # The pending call has returned now, even if it wrote
                    # only part of the payload.  Closing the pipe ends the
                    # reads of the worker thread.
                    close(w)
                    thread.join()
        finally:
            close(r)
            close(w)

        self.assertNotIn("worker", results)
        if not (results.get("del_thread") == thread.ident
                and results.get("del_in_next")):
            self.skipTest("could not make the destructor run inside next() "
                          "in the worker thread")
        # The running next() returns the next value, the other one raises.
        self.assertEqual(results["mine"], expected[1])
        with self.assert_already_executing(type(it).__name__):
            if isinstance(results["other"], BaseException):
                raise results["other"]
        self.assertEqual(list(it), expected[2:])

    @threading_helper.reap_threads
    def test_shared_iterator(self):
        # Each next() returns the next value or raises ValueError.
        for factory in ITERATORS.values():
            expected = sorted(factory(range(6)))
            for _ in range(20):
                it = factory([Item(i) for i in range(6)])
                got = []
                def worker():
                    while True:
                        try:
                            got.append(next(it))
                        except ValueError:
                            pass
                        except StopIteration:
                            return
                threading_helper.run_concurrently(worker, nthreads=8)
                self.assertEqual(sorted(tuple(x.value for x in t)
                                        for t in got), expected)

    @support.thread_unsafe("uses global memory allocator hooks")
    @support.nomemtest
    def test_running_flag_released(self):
        # After an error or StopIteration, next() does not raise
        # ValueError.
        _testcapi = import_helper.import_module("_testcapi")
        # Their first result tuple is too large for the tuple free list.
        large = [product(range(2), repeat=25), combinations(range(25), 25),
                 combinations_with_replacement(range(1), 25),
                 permutations(range(25))]
        for it in large:
            self.assertRaises(MemoryError,
                              _testcapi.call_with_nomemory, 0, 0, next, it)
            self.assertRaises(StopIteration, next, it)
            self.assertRaises(StopIteration, next, it)


if __name__ == "__main__":
    unittest.main()
