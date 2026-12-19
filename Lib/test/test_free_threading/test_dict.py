import gc
import time
import types
import unittest
import weakref

from ast import Or
from functools import partial
from threading import Barrier, Event, Thread
from unittest import TestCase

try:
    import _testcapi
except ImportError:
    _testcapi = None

from test.support import threading_helper


@threading_helper.requires_working_threading()
class TestDict(TestCase):
    def test_racing_creation_shared_keys(self):
        """Verify that creating dictionaries is thread safe when we
        have a type with shared keys"""
        class C(int):
            pass

        self.racing_creation(C)

    def test_racing_creation_no_shared_keys(self):
        """Verify that creating dictionaries is thread safe when we
        have a type with an ordinary dict"""
        self.racing_creation(Or)

    def test_racing_creation_inline_values_invalid(self):
        """Verify that re-creating a dict after we have invalid inline values
        is thread safe"""
        class C:
            pass

        def make_obj():
            a = C()
            # Make object, make inline values invalid, and then delete dict
            a.__dict__ = {}
            del a.__dict__
            return a

        self.racing_creation(make_obj)

    def test_racing_creation_nonmanaged_dict(self):
        """Verify that explicit creation of an unmanaged dict is thread safe
        outside of the normal attribute setting code path"""
        def make_obj():
            def f(): pass
            return f

        def set(func, name, val):
            # Force creation of the dict via PyObject_GenericGetDict
            func.__dict__[name] = val

        self.racing_creation(make_obj, set)

    def racing_creation(self, cls, set=setattr):
        objects = []
        processed = []

        OBJECT_COUNT = 100
        THREAD_COUNT = 10
        CUR = 0

        for i in range(OBJECT_COUNT):
            objects.append(cls())

        def writer_func(name):
            last = -1
            while True:
                if CUR == last:
                    time.sleep(0.001)
                    continue
                elif CUR == OBJECT_COUNT:
                    break

                obj = objects[CUR]
                set(obj, name, name)
                last = CUR
                processed.append(name)

        writers = []
        for x in range(THREAD_COUNT):
            writer = Thread(target=partial(writer_func, f"a{x:02}"))
            writers.append(writer)
            writer.start()

        for i in range(OBJECT_COUNT):
            CUR = i
            while len(processed) != THREAD_COUNT:
                time.sleep(0.001)
            processed.clear()

        CUR = OBJECT_COUNT

        for writer in writers:
            writer.join()

        for obj_idx, obj in enumerate(objects):
            assert (
                len(obj.__dict__) == THREAD_COUNT
            ), f"{len(obj.__dict__)} {obj.__dict__!r} {obj_idx}"
            for i in range(THREAD_COUNT):
                assert f"a{i:02}" in obj.__dict__, f"a{i:02} missing at {obj_idx}"

    def test_racing_set_dict(self):
        """Races assigning to __dict__ should be thread safe"""

        def f(): pass
        l = []
        THREAD_COUNT = 10
        class MyDict(dict): pass

        def writer_func(l):
            for i in range(1000):
                d = MyDict()
                l.append(weakref.ref(d))
                f.__dict__ = d

        lists = []
        writers = []
        for x in range(THREAD_COUNT):
            thread_list = []
            lists.append(thread_list)
            writer = Thread(target=partial(writer_func, thread_list))
            writers.append(writer)

        for writer in writers:
            writer.start()

        for writer in writers:
            writer.join()

        f.__dict__ = {}
        gc.collect()

        for thread_list in lists:
            for ref in thread_list:
                self.assertIsNone(ref())

    def test_racing_get_set_dict(self):
        """Races getting and setting a dict should be thread safe"""
        THREAD_COUNT = 10
        barrier = Barrier(THREAD_COUNT)
        def work(d):
            barrier.wait()
            for _ in range(1000):
                d[10] = 0
                d.get(10, None)
                _ = d[10]

        d = {}
        worker_threads = []
        for ii in range(THREAD_COUNT):
            worker_threads.append(Thread(target=work, args=[d]))
        for t in worker_threads:
            t.start()
        for t in worker_threads:
            t.join()


    def test_racing_set_object_dict(self):
        """Races assigning to __dict__ should be thread safe"""
        class C: pass
        class MyDict(dict): pass
        for cyclic in (False, True):
            f = C()
            f.__dict__ = {"foo": 42}
            THREAD_COUNT = 10

            def writer_func(l):
                for i in range(1000):
                    if cyclic:
                        other_d = {}
                    d = MyDict({"foo": 100})
                    if cyclic:
                        d["x"] = other_d
                        other_d["bar"] = d
                    l.append(weakref.ref(d))
                    f.__dict__ = d

            def reader_func():
                for i in range(1000):
                    f.foo

            lists = []
            readers = []
            writers = []
            for x in range(THREAD_COUNT):
                thread_list = []
                lists.append(thread_list)
                writer = Thread(target=partial(writer_func, thread_list))
                writers.append(writer)

            for x in range(THREAD_COUNT):
                reader = Thread(target=partial(reader_func))
                readers.append(reader)

            for writer in writers:
                writer.start()
            for reader in readers:
                reader.start()

            for writer in writers:
                writer.join()

            for reader in readers:
                reader.join()

            f.__dict__ = {}
            gc.collect()
            gc.collect()

            count = 0
            ids = set()
            for thread_list in lists:
                for i, ref in enumerate(thread_list):
                    if ref() is None:
                        continue
                    count += 1
                    ids.add(id(ref()))
                    count += 1

            self.assertEqual(count, 0)

    def test_racing_replace_inline_values_and_lookup(self):
        # gh-160496: replacing an unmaterialized __dict__ clears inline
        # values while attribute lookup can still read them without a lock.
        class C:
            pass

        objects = [C() for _ in range(1000)]
        for obj in objects:
            obj.x = [0]

        # Inline values are invalidated only once per object, so synchronize
        # the threads for each fresh instance without accessing its __dict__.
        barrier = Barrier(2)
        observed = []

        def writer():
            for obj in objects:
                barrier.wait()
                obj.__dict__ = {"x": [1]}
                barrier.wait()

        def reader():
            for obj in objects:
                barrier.wait()
                observed.append(getattr(obj, "x", None))
                barrier.wait()

        threading_helper.run_concurrently([writer, reader])
        for value in observed:
            self.assertIn(value, ([0], [1]))
        for obj in objects:
            self.assertEqual(obj.x, [1])

    def test_racing_object_get_set_dict(self):
        e = Exception()

        def writer():
            for i in range(10000):
                e.__dict__ = {1:2}

        def reader():
            for i in range(10000):
                e.__dict__

        t1 = Thread(target=writer)
        t2 = Thread(target=reader)

        with threading_helper.start_threads([t1, t2]):
            pass

    @unittest.skipIf(_testcapi is None, "requires _testcapi")
    def test_racing_watch_unwatch_dict(self):
        # gh-148393: race between PyDict_Watch / PyDict_Unwatch
        # and concurrent dict mutation reading _ma_watcher_tag.
        wid = _testcapi.add_dict_watcher(0)
        try:
            d = {}
            ITERS = 1000

            def writer():
                for i in range(ITERS):
                    d[i] = i
                    del d[i]

            def watcher():
                for _ in range(ITERS):
                    _testcapi.watch_dict(wid, d)
                    _testcapi.unwatch_dict(wid, d)

            threading_helper.run_concurrently([writer, watcher])
        finally:
            _testcapi.clear_dict_watcher(wid)

    def test_racing_split_dict_clear_and_lookup(self):
        class C:
            pass

        keys = [f"a{i}" for i in range(16)]

        def make_split_nonembedded():
            inst = C()
            for key in keys:
                setattr(inst, key, keys.index(key))
            # dict.copy() of a split instance dict yields a split table
            # with non-embedded values
            return inst.__dict__.copy()

        d = make_split_nonembedded()

        def clearer():
            for _ in range(1000):
                d.clear()
                d.update(make_split_nonembedded())

        def reader():
            for _ in range(1000):
                for k in keys:
                    d.get(k)

        threading_helper.run_concurrently([clearer, reader, reader])

    def test_racing_embedded_values_clear_and_lookup(self):
        class C:
            pass

        obj = C()
        def writer():
            for _ in range(1000):
                obj.x = 1
                obj.y = 2
                obj.z = 3
                obj.__dict__.clear()

        def reader():
            for _ in range(1000):
                obj.__dict__.get('x')

        threading_helper.run_concurrently([writer, reader, reader])

    def test_racing_split_dict_iteration_and_delete(self):
        # Each reader owns its iterator. Mortal values exercise reference
        # acquisition as well as the concurrent clearing of value slots.
        class C:
            pass

        names = [f"a{i}" for i in range(8)]
        obj = C()
        for i, name in enumerate(names):
            setattr(obj, name, [i])
        d = obj.__dict__

        def delattr_writer():
            for _ in range(50):
                for i, name in enumerate(names):
                    delattr(obj, name)
                    setattr(obj, name, [i])

        def delitem_writer():
            for _ in range(50):
                for i, name in enumerate(names):
                    del d[name]
                    d[name] = [i]

        def clear_writer():
            for _ in range(50):
                d.clear()
                for i, name in enumerate(names):
                    setattr(obj, name, [i])

        def reader(view):
            for _ in range(200):
                try:
                    for _ in view():
                        pass
                except RuntimeError:
                    pass

        for writer in (delattr_writer, delitem_writer, clear_writer):
            for view in (d.values, d.items, d.keys):
                with self.subTest(writer=writer.__name__, view=view.__name__):
                    threading_helper.run_concurrently(
                        [writer, partial(reader, view), partial(reader, view)])
                    self.assertEqual(d, {name: [i] for i, name in enumerate(names)})

    def test_racing_nonembedded_split_dict_iteration_and_delete(self):
        class C:
            pass

        names = [f"a{i}" for i in range(8)]
        # Populate shared keys without populating the copied dict's order
        # array, so the writer also initializes previously unused order bytes.
        template = C()
        for i, name in enumerate(names):
            setattr(template, name, [i])

        def writer():
            for _ in range(50):
                for i, name in enumerate(names):
                    d.pop(name, None)
                    d[name] = [i]

        def reader(view):
            for _ in range(200):
                try:
                    for _ in view():
                        pass
                except RuntimeError:
                    pass

        for view_name in ("values", "items", "keys"):
            with self.subTest(view=view_name):
                obj = C()
                obj.a0 = [0]
                # Copying a split dict gives it heap-backed values.
                d = obj.__dict__.copy()
                view = getattr(d, view_name)
                threading_helper.run_concurrently(
                    [writer, partial(reader, view), partial(reader, view)])
                self.assertEqual(d, {name: [i] for i, name in enumerate(names)})

    def test_racing_dict_update_and_method_lookup(self):
        # gh-144295: test race between dict modifications and method lookups.
        # Uses BytesIO because the race requires a type without Py_TPFLAGS_INLINE_VALUES
        # for the _PyDict_GetMethodStackRef code path.
        import io
        obj = io.BytesIO()

        def writer():
            for _ in range(10000):
                obj.x = 1
                del obj.x

        def reader():
            for _ in range(10000):
                obj.getvalue()

        t1 = Thread(target=writer)
        t2 = Thread(target=reader)

        with threading_helper.start_threads([t1, t2]):
            pass

    def test_getstate_race_with_shared_keys(self):
        box = [None]
        enter = Barrier(2)
        leave = Barrier(2)

        def reader():
            for _ in range(1000):
                enter.wait()
                box[0].__getstate__()
                leave.wait()

        def writer():
            for i in range(1000):
                box[0] = type(f"C{i}", (), {})()
                enter.wait()
                setattr(box[0], str(i), 1)
                leave.wait()

        threading_helper.run_concurrently([reader, writer])

    def test_racing_dealloc_and_split_dict_resize(self):
        # gh-158198: an object's inline-values __dict__ escapes to another
        # thread, which converts it to a combined table (by adding a non-str
        # key) while the owning thread drops the last reference to the object.
        NATTRS = 20

        class C:
            def __init__(self):
                for i in range(NATTRS):
                    setattr(self, f"a{i}", i)

        def make_pair():
            slot = [None]
            done = Event()

            def owner():
                try:
                    for j in range(2000):
                        o = C()
                        for i in range(NATTRS):
                            self.assertEqual(getattr(o, f"a{i}"), i)
                        slot[0] = o.__dict__
                        for _ in range(j % 16):
                            pass
                        del o
                finally:
                    done.set()

            def converter():
                while not done.is_set():
                    d = slot[0]
                    if d is not None:
                        d[0] = 0
                        slot[0] = None

            return [owner, converter]

        threading_helper.run_concurrently(make_pair() + make_pair())

    def test_racing_dict_update_and_method_lookup_with_inline_values(self):
        # gh-149816: sub-case 108
        # The race below checks that a detached dict is still valid
        # when racing setattr with __dict__ replacement
        class Target:
            pass

        def appender(obj: Target, start: Barrier, iter_times: int) -> None:
            start.wait()
            index = 0
            for _ in range(iter_times):
                setattr(obj, f"probe_{index}", index)
                index += 1
                time.sleep(0)

        def replacer(obj: Target, start: Barrier, iter_times: int, churn_size: int) -> None:
            start.wait()
            for _ in range(iter_times):
                old_dict = obj.__dict__
                obj.__dict__ = {}
                del old_dict
                time.sleep(0)
                # create a list of dicts to trigger a realloc of the dict's table
                # and ensure that the old dict is not used after it is deleted
                realloc_trigger_list = [{"k": j} for j in range(churn_size)]
                del realloc_trigger_list

        def race(iter_times: int,
                 churn_size: int,
                 appender_threads: int,
                 replacer_threads: int) -> None:
            obj = Target()
            setattr(obj, "origin", 0)
            _ = obj.__dict__  # Access __dict__ to ensure it's initialized

            start = Barrier(appender_threads + replacer_threads)
            threads = []
            for _ in range(appender_threads):
                threads.append(Thread(target=appender, args=(obj, start, iter_times),
                                      name="appender"))
            for _ in range(replacer_threads):
                threads.append(Thread(target=replacer, args=(obj, start, iter_times, churn_size),
                                      name="replacer"))

            with threading_helper.catch_threading_exception() as cm:
                with threading_helper.start_threads(threads):
                    pass
                if cm.exc_type is not None:
                    raise cm.exc_value

        ITER_TIMES = 2_000
        APPENDER_THREADS = 8
        REPLACER_THREADS = 8
        CHURN_SIZE = 512
        race(ITER_TIMES, CHURN_SIZE, APPENDER_THREADS, REPLACER_THREADS)

    def test_racing_shared_iterator_exhaustion(self):
        # gh-154130: exhausting a dict iterator shared between threads must
        # not release the iterator's reference to the dict more than once.
        makers = [
            lambda d: iter(d),
            lambda d: iter(d.values()),
            lambda d: iter(d.items()),
            lambda d: reversed(d),
            lambda d: reversed(d.items()),
        ]
        for make in makers:
            cell = [make({i: i for i in range(8)})]

            def worker():
                for _ in range(5000):
                    it = cell[0]
                    try:
                        next(it)
                    except StopIteration:
                        cell[0] = make({i: i for i in range(8)})
                    except RuntimeError:
                        # Concurrent next() calls may observe each other's
                        # updates as a modification; only crashes are bugs.
                        pass

            with self.subTest(make=make):
                threading_helper.run_concurrently(worker, nthreads=4)

    def test_exhausted_iterator_stays_exhausted(self):
        d = {1: 1}
        for it in (iter(d), iter(d.items()), reversed(d)):
            self.assertEqual(len(list(it)), 1)
            d[2] = 2
            self.assertRaises(StopIteration, next, it)
            self.assertEqual(it.__length_hint__(), 0)
            del d[2]

    def test_reversed_empty_dict_iterator_not_exhausted(self):
        # A reverse iterator over an empty dict starts at position -1 but is
        # not exhausted, so a later size change must still be detected.
        d = {}
        it = reversed(d)
        d[1] = 1
        self.assertRaises(RuntimeError, next, it)

    def test_racing_update_from_mutating_pair(self):
        # gh-159244: dict() must not read the items of a key/value pair
        # that another thread empties concurrently.
        pair = [object(), object()]
        done = Event()

        def writer():
            try:
                for _ in range(10000):
                    pair.clear()
                    pair.extend((object(), object()))
            finally:
                done.set()

        def reader():
            while not done.is_set():
                try:
                    dict([pair])
                except ValueError:
                    pass

        threading_helper.run_concurrently([writer] + [reader] * 4)

    def test_racing_popitem(self):
        # gh-163832: a writer cycles the last entry between "a": 1 and
        # "b": 2; no lock-free read path may return 2 for "a".
        class C:
            pass

        def namespace(obj):
            # Built like a module body: the race shows up far more often.
            for i in range(1000):
                setattr(obj, f"k{i}", None)
            obj.a = 1
            return obj

        def instance():
            obj = C()
            obj.__dict__ = {}
            return namespace(obj)

        def general():
            d = dict.fromkeys(range(1000))
            d["a"] = 1
            return d, lambda: [("a", d["a"])]

        def unicode():
            d = instance().__dict__
            return d, lambda: [("a", d.get("a", 1))]

        def load_attr_with_hint():
            obj = instance()
            return obj.__dict__, lambda: [("a", obj.a)]

        def load_attr_module():
            mod = namespace(types.ModuleType("mod"))
            return mod.__dict__, lambda: [("a", mod.a)]

        def load_global():
            mod = types.ModuleType("mod")
            exec("def read(): return [('a', a)]", mod.__dict__)
            return namespace(mod).__dict__, mod.read

        def load_global_builtin():
            mod = namespace(types.ModuleType("mod"))
            ns = {"__builtins__": mod.__dict__}
            exec("def read(): return [('a', a)]", ns)
            return mod.__dict__, ns["read"]

        def items():
            d = dict.fromkeys(range(4))
            d["a"] = 1
            # Not list(d.items()), which holds the lock.
            return d, lambda: [(k, v) for k, v in d.items()]

        expected = {"a": 1, "b": 2}
        for case in (general, unicode, load_attr_with_hint, load_attr_module,
                     load_global, load_global_builtin, items):
            with self.subTest(case.__name__):
                d, read = case()
                done = Event()
                wrong = []

                def writer():
                    for _ in range(30_000):
                        if done.is_set():
                            break
                        d.popitem()
                        d["b"] = 2
                        d.popitem()
                        d["a"] = 1
                    done.set()

                def reader():
                    while not done.is_set():
                        try:
                            pairs = read()
                        except (KeyError, AttributeError, NameError,
                                RuntimeError):
                            continue  # "a" is missing, or size changed
                        for key, value in pairs:
                            if value != expected.get(key, value):
                                wrong.append((key, value))
                                done.set()

                threading_helper.run_concurrently([writer] + [reader] * 8)
                self.assertEqual(wrong, [])

if __name__ == "__main__":
    unittest.main()
