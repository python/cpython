import unittest

import threading
from threading import Thread
import time
from unittest import TestCase
import gc
import sys
import weakref

from test import support
from test.support import import_helper, threading_helper
from test.support.script_helper import assert_python_ok


class MyObj:
    pass


@threading_helper.requires_working_threading()
class TestGC(TestCase):
    def test_get_objects(self):
        event = threading.Event()

        def gc_thread():
            for i in range(100):
                o = gc.get_objects()
            event.set()

        def mutator_thread():
            while not event.is_set():
                o1 = MyObj()
                o2 = MyObj()
                o3 = MyObj()
                o4 = MyObj()

        gcs = [Thread(target=gc_thread)]
        mutators = [Thread(target=mutator_thread) for _ in range(4)]
        with threading_helper.start_threads(gcs + mutators):
            pass

    def test_get_referrers(self):
        NUM_GC = 2
        NUM_MUTATORS = 4

        b = threading.Barrier(NUM_GC + NUM_MUTATORS)
        event = threading.Event()

        obj = MyObj()

        def gc_thread():
            b.wait()
            for i in range(100):
                o = gc.get_referrers(obj)
            event.set()

        def mutator_thread():
            b.wait()
            while not event.is_set():
                d1 = { "key": obj }
                d2 = { "key": obj }
                d3 = { "key": obj }
                d4 = { "key": obj }

        gcs = [Thread(target=gc_thread) for _ in range(NUM_GC)]
        mutators = [Thread(target=mutator_thread) for _ in range(NUM_MUTATORS)]
        with threading_helper.start_threads(gcs + mutators):
            pass

    def test_freeze_object_in_brc_queue(self):
        # GH-142975: Freezing objects in the BRC queue could result in some
        # objects having a zero refcount without being deallocated.

        class Weird:
            # We need a destructor to trigger the check for object resurrection
            def __del__(self):
                pass

        # This is owned by the main thread, so the subthread will have to increment
        # this object's reference count.
        weird = Weird()

        def evil():
            gc.freeze()

            # Decrement the reference count from this thread, which will trigger the
            # slow path during resurrection and add our weird object to the BRC queue.
            nonlocal weird
            del weird

            # Collection will merge the object's reference count and make it zero.
            gc.collect()

            # Unfreeze the object, making it visible to the GC.
            gc.unfreeze()
            gc.collect()

        thread = Thread(target=evil)
        thread.start()
        thread.join()

    def test_running_method_not_collected(self):
        class C:
            def m(self):
                wr = weakref.ref(C.__dict__["m"])
                del C.m
                gc.collect()
                return wr() is not None

            def run(self):
                return self.m()

        self.assertTrue(C().run())

    def test_debug_collectable_python_stderr(self):
        # The DEBUG_COLLECTABLE output is written with sys.stderr.write(),
        # which may run Python code or wait for another thread (e.g. for the
        # lock of a buffered stream), so it must not be written while the
        # world is stopped.  Debug builds assert that the world is not stopped
        # when Python code runs, so use a sys.stderr written in Python.
        code = """if 1:
            import gc
            import io
            import sys

            class Stderr(io.StringIO):
                def write(self, s):
                    return super().write(s)

            sys.stderr = Stderr()
            gc.set_debug(gc.DEBUG_COLLECTABLE)
            a = []
            a.append(a)
            del a
            gc.collect()
            gc.set_debug(0)
            output = sys.stderr.getvalue()
            sys.stderr = sys.__stderr__
            print(output)
            """
        _, out, _ = assert_python_ok("-c", code)
        self.assertRegex(out, b"gc: collectable <list 0x[0-9A-Fa-f]+>")

    def test_merge_brc_queue_of_detached_thread(self):
        # GH-157838: objects queued for merging by a thread that is detached
        # (blocked in a lock acquire, sleep, etc.) are merged and freed on its
        # behalf instead of staying alive until it runs Python code again.
        lock = threading.Lock()
        lock.acquire()
        ready = threading.Event()
        objs = []

        def worker():
            # Objects owned by this thread; only the list holds a reference.
            objs.extend(MyObj() for _ in range(100))
            ready.set()
            lock.acquire()  # block while detached

        thread = Thread(target=worker)
        thread.start()
        try:
            ready.wait()
            # The worker may not have detached yet when the first objects
            # are dropped; keep trying until one is freed immediately.
            for _ in support.sleeping_retry(support.SHORT_TIMEOUT, error=False):
                obj = objs.pop()
                wr = weakref.ref(obj)
                del obj
                if wr() is None:
                    break
            else:
                self.fail("object not freed while owning thread was detached")
        finally:
            lock.release()
            thread.join()

    def test_gc_callbacks_race_with_mutation(self):
        def collect():
            b.wait()
            while not stop.is_set():
                gc.collect()

        def mutate():
            b.wait()
            while not stop.is_set():
                gc.callbacks[:] = [lambda *_: _ for _ in range(16)]
                time.sleep(0)
                gc.callbacks.clear()

        threads = [threading.Thread(target=f) for f in (collect, mutate) * 4]
        b = threading.Barrier(len(threads) + 1)
        stop = threading.Event()

        with threading_helper.start_threads(threads, stop.set):
            b.wait()
            time.sleep(0.2)
    def test_set_threshold(self):
        # GH-148613: Setting the GC threshold from another thread could cause a
        # race between the `gc_should_collect` and `gc_set_threshold` functions.
        NUM_THREADS = 8
        NUM_ITERS = 100_000
        barrier = threading.Barrier(NUM_THREADS)

        class CyclicReference:
            def __init__(self):
                self.r = self

        def allocator():
            barrier.wait()
            for _ in range(NUM_ITERS):
                CyclicReference()

        def setter():
            barrier.wait()
            for i in range(NUM_ITERS):
                gc.set_threshold(100 + (i % 100), 10 + (i % 10), 10 + (i % 10))

        current_threshold = gc.get_threshold()
        try:
            threads = [Thread(target=allocator) for _ in range(NUM_THREADS - 1)]
            threads.append(Thread(target=setter))
            with threading_helper.start_threads(threads):
                pass
        finally:
            gc.set_threshold(*current_threshold)

    def test_get_count(self):
        class CyclicReference:
            def __init__(self):
                self.ref = self

        NUM_ALLOCATORS = 7
        NUM_READERS = 1
        NUM_THREADS = NUM_ALLOCATORS + NUM_READERS
        NUM_ITERS = 1000

        barrier = threading.Barrier(NUM_THREADS)

        def allocator():
            barrier.wait()
            for _ in range(NUM_ITERS):
                CyclicReference()


        def reader():
            barrier.wait()
            for _ in range(NUM_ITERS):
                gc.get_count()

        threads = [Thread(target=allocator) for _ in range(NUM_ALLOCATORS)]
        threads.extend(Thread(target=reader) for _ in range(NUM_READERS))

        with threading_helper.start_threads(threads):
            pass



# gh-163216: a module-level tuple or frozenset that only contains untracked
# objects is created untracked.  When another thread specializes a load of it,
# it must get deferred reference counting and still be freed by the GC.
READER_SRC = "def reader():\n    for _ in range(100):\n        G\n"


@support.requires_specialization
@threading_helper.requires_working_threading()
class TestDeferredUntrackedContainers(TestCase):
    def setUp(self):
        self.capi = import_helper.import_module("_testinternalcapi")

    def make_globals(self, value):
        ns = {}
        exec(READER_SRC, ns)
        ns["G"] = value
        return ns

    def test_loaded_from_other_thread(self):
        for make in (frozenset, tuple):
            with self.subTest(make=make.__name__):
                marker = "marker-" + str(id(object()))
                before = sys.getrefcount(marker)
                ns = self.make_globals(make([marker]))
                self.assertFalse(gc.is_tracked(ns["G"]))

                t = Thread(target=ns["reader"])
                t.start()
                t.join()
                self.assertTrue(self.capi.has_deferred_refcount(ns["G"]))
                self.assertTrue(gc.is_tracked(ns["G"]))
                gc.collect()
                self.assertTrue(gc.is_tracked(ns["G"]))

                del ns, t
                gc.collect()
                self.assertEqual(sys.getrefcount(marker), before)

    def test_loaded_from_owner_thread(self):
        # The owner thread uses the local reference count: nothing changes.
        ns = self.make_globals(frozenset(["a", "b"]))
        ns["reader"]()
        self.assertFalse(self.capi.has_deferred_refcount(ns["G"]))
        self.assertFalse(gc.is_tracked(ns["G"]))

    def test_immortal_untouched(self):
        ns = self.make_globals(())
        t = Thread(target=ns["reader"])
        t.start()
        t.join()
        self.assertFalse(gc.is_tracked(()))

    def test_concurrent_loads(self):
        NUM_THREADS = 8
        for _ in range(20):
            marker = "marker-" + str(id(object()))
            before = sys.getrefcount(marker)
            ns = self.make_globals(frozenset([marker]))
            barrier = threading.Barrier(NUM_THREADS)

            def worker():
                barrier.wait()
                ns["reader"]()

            threads = [Thread(target=worker) for _ in range(NUM_THREADS)]
            with threading_helper.start_threads(threads):
                pass
            self.assertTrue(self.capi.has_deferred_refcount(ns["G"]))
            self.assertTrue(gc.is_tracked(ns["G"]))
            del ns, threads, worker
            gc.collect()
            self.assertEqual(sys.getrefcount(marker), before)


if __name__ == "__main__":
    unittest.main()
