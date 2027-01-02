import unittest

import threading
from threading import Thread
import time
from unittest import TestCase
import gc
import weakref

from test import support
from test.support import threading_helper
from test.support.script_helper import assert_python_ok

try:
    import _testinternalcapi
except ImportError:
    _testinternalcapi = None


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

# Every mimalloc page is a multiple of 4 KiB (16 KiB on 64-bit main, 32 KiB
# on 32-bit, 64 KiB on 3.14), so two mimalloc pages never share a 4 KiB chunk.
_ADDRESS_CHUNK_SIZE = 4096


def _address_chunks(objects):
    """Return the 4 KiB address chunks holding `objects`."""
    return {id(obj) // _ADDRESS_CHUNK_SIZE for obj in objects}


@support.cpython_only
@threading_helper.requires_working_threading()
class TestAbandonedPageQSBR(TestCase):
    """Verify empty abandoned use_qsbr pages wait for a quiescent state."""

    ABANDONED_OBJECT_SIZE = 200
    ABANDONED_OBJECT_COUNT = 160_000
    RECLAIM_OBJECT_SIZE = 500
    RECLAIM_OBJECT_COUNT = 80_000

    def _abandon_qsbr_pages(self):
        """Allocate bytes on a worker that exits while they stay alive."""
        objects = []
        chunks = set()

        def allocate():
            size = self.ABANDONED_OBJECT_SIZE
            objects.extend(
                bytes(size) for _ in range(self.ABANDONED_OBJECT_COUNT)
            )
            # Compute chunks on the worker before it exits so the test thread
            # does not allocate and reclaim its segments before freeing objects.
            chunks.update(_address_chunks(objects))

        worker = Thread(target=allocate)
        worker.start()
        worker.join()
        return objects, chunks

    def test_abandoned_qsbr_pages_wait_for_quiescent_state(self):
        if gc.isenabled():
            gc.disable()
            self.addCleanup(gc.enable)

        # Prebuild one joined buffer before freeing abandoned objects.
        # A plain [bytes(N)] * M list allocates only one bytes object.
        # A Python loop runs _CHECK_PERIODIC on backward jumps and calls.
        # Each check reports a QSBR quiescent state and can end the wait.
        # Later, split() allocates distinct bytes in one C call.
        # This thread stays out of QSBR checks until split() returns.
        reclaim_buffer = b"\n".join(
            [bytes(self.RECLAIM_OBJECT_SIZE)] * self.RECLAIM_OBJECT_COUNT
        )

        # 1. Allocate on a worker thread and exit so mimalloc abandons its
        #    use_qsbr pages with qsbr_goal == 0.
        abandoned_objects, abandoned_chunks = self._abandon_qsbr_pages()

        # 2. Free the abandoned objects without a Python call boundary so no
        #    quiescent state runs before split().
        del abandoned_objects

        # 3. Allocate a different size class in one C call. Mimalloc must not
        #    clear and reuse the abandoned use_qsbr pages before a quiescent
        #    state.
        reclaimed_objects = reclaim_buffer.split(b"\n")
        reused_chunks = abandoned_chunks & _address_chunks(reclaimed_objects)
        self.assertEqual(
            len(reused_chunks),
            0,
            f"{len(reused_chunks)} of {len(abandoned_chunks)} abandoned "
            "QSBR address chunks were reused before a quiescent state",
        )

        # 4. After returning to Python, gc.collect() reports a quiescent state
        #    and drains the parked QSBR pages.
        gc.collect()
        if _testinternalcapi is not None:
            # 50, because comparing to 0 might flake. 50 is okay, because
            # freeing `M bytes(N)` objects parks hundreds of pages.
            self.assertLess(
                _testinternalcapi.get_qsbr_page_list_length(), 50
            )


def allocate_and_free():
    # Free enough small objects to leave many mimalloc pages empty. Empty
    # pages in the object heaps wait on QSBR before they are freed.
    junk = [[] for _ in range(100_000)]
    del junk


@threading_helper.requires_working_threading()
@unittest.skipIf(_testinternalcapi is None, "requires _testinternalcapi")
class TestQSBRPageList(TestCase):
    # gh-158972: gc.collect() should free empty pages waiting on QSBR, even
    # if the thread that parked them is idle.

    def parked_pages(self):
        return _testinternalcapi.get_qsbr_page_list_length()

    def test_gc_collect_frees_parked_pages(self):
        gc.collect()
        allocate_and_free()
        parked = self.parked_pages()
        if parked < 10:
            self.skipTest(f"only {parked} pages were parked")
        gc.collect()
        self.assertLess(self.parked_pages(), parked // 4)

    def test_gc_collect_frees_pages_parked_by_idle_thread(self):
        done = threading.Lock()
        done.acquire()
        resume = threading.Lock()
        resume.acquire()

        def worker():
            allocate_and_free()
            done.release()
            # Block without allocating so the worker doesn't free its parked
            # pages itself.
            resume.acquire()

        t = Thread(target=worker)
        t.start()
        try:
            done.acquire()
            parked = self.parked_pages()
            if parked < 10:
                self.skipTest(f"only {parked} pages were parked")
            gc.collect()
            self.assertLess(self.parked_pages(), parked // 4)
        finally:
            resume.release()
            t.join()

    def test_gc_collect_while_starting_threads(self):
        # A new thread is added to the interpreter before it initializes its
        # mimalloc state, so the GC can see thread states without a usable
        # page list.
        stop = threading.Event()

        def collector():
            while not stop.is_set():
                gc.collect()

        deadline = time.monotonic() + 2.0

        def starter():
            while time.monotonic() < deadline:
                threads = [Thread(target=lambda: None) for _ in range(16)]
                with threading_helper.start_threads(threads):
                    pass

        c = Thread(target=collector)
        c.start()
        try:
            starters = [Thread(target=starter) for _ in range(4)]
            with threading_helper.start_threads(starters):
                pass
        finally:
            stop.set()
            c.join()


if __name__ == "__main__":
    unittest.main()
