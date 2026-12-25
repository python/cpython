import gc
import time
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

try:
    import _testinternalcapi
except ImportError:
    _testinternalcapi = None

try:
    import ctypes
except ImportError:
    ctypes = None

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

    def test_concurrent_read_non_immortal_keys(self):
        # Verify concurrent lock-free lookups and subsequent key deallocation
        # for non-immortal keys created on another thread (unicode, unicode-
        # generic, hash-colliding generic, and split dict keys).
        class CollidingKey:
            def __init__(self, value):
                self.value = value

            def __hash__(self):
                return 0x12345

            def __eq__(self, other):
                return (
                    isinstance(other, CollidingKey)
                    and self.value == other.value
                )

        class SplitTarget:
            pass

        def make_str(prefix, i):
            return "".join(list(prefix)) + str(i)

        n_keys = 64
        n_split_keys = 16
        d_unicode = {make_str("non_immortal_key_", i): i for i in range(n_keys)}
        d_generic = {CollidingKey(i): i for i in range(8)}
        d_mutating = {make_str("mut_key_", i): i for i in range(n_keys)}

        # Populate split dict via __dict__[...] so keys stay non-immortal
        # (setattr interns attribute names) and stay within SHARED_KEYS_MAX_SIZE.
        split_obj = SplitTarget()
        split_obj.anchor = 0
        d_split = split_obj.__dict__
        for i in range(n_split_keys):
            d_split[make_str("split_non_immortal_key_", i)] = i
        if _testinternalcapi is not None:
            self.assertTrue(_testinternalcapi.has_split_table(d_split))

        n_readers = 8
        barrier = Barrier(n_readers)

        def reader():
            local_strs = [
                make_str("non_immortal_key_", i) for i in range(n_keys)
            ]
            local_split_strs = [
                make_str("split_non_immortal_key_", i)
                for i in range(n_split_keys)
            ]
            missing_split_str = make_str("split_missing_", 999)
            local_mut = [make_str("mut_key_", i) for i in range(n_keys)]
            local_generic = [CollidingKey(i) for i in range(8)]
            missing_generic = CollidingKey(999)
            barrier.wait()
            for _ in range(200):
                for i, k in enumerate(local_strs):
                    self.assertEqual(d_unicode.get(k), i)
                # Non-str lookup against unicode-keyed dict
                self.assertIsNone(d_unicode.get(123456))
                # Split dict with non-immortal unicode keys (hit + miss)
                for i, k in enumerate(local_split_strs):
                    self.assertEqual(d_split.get(k), i)
                    self.assertEqual(getattr(split_obj, k), i)
                self.assertIsNone(d_split.get(missing_split_str))
                self.assertIsNone(getattr(split_obj, missing_split_str, None))
                # Generic dict with hash collisions (hit + miss)
                for i, k in enumerate(local_generic):
                    self.assertEqual(d_generic.get(k), i)
                self.assertIsNone(d_generic.get(missing_generic))
                # Concurrent reads against a dict whose keys are replaced/freed
                for k in local_mut:
                    d_mutating.get(k)

        def writer():
            for _ in range(50):
                for i in range(n_keys):
                    k = make_str("mut_key_", i)
                    d_mutating[k] = i
                    d_mutating.pop(k, None)

        threads = [Thread(target=reader) for _ in range(n_readers)]
        threads.append(Thread(target=writer))
        with threading_helper.start_threads(threads):
            pass

        d_unicode.clear()
        d_generic.clear()
        d_mutating.clear()
        d_split.clear()

    @unittest.skipUnless(
        ctypes is not None and hasattr(ctypes.pythonapi, "PyUnstable_TryIncRef"),
        "requires ctypes and PyUnstable_TryIncRef",
    )
    def test_lookup_promotes_key_to_shared(self):
        # Verify that a cross-thread lookup promotes probed non-immortal keys
        # to shared refcounting across unicode, unicode-generic, generic, and
        # split dict paths so subsequent lookups stay lock-free.
        try_incref = ctypes.pythonapi.PyUnstable_TryIncRef
        try_incref.argtypes = [ctypes.c_void_p]
        try_incref.restype = ctypes.c_int
        decref = ctypes.pythonapi.Py_DecRef
        decref.argtypes = [ctypes.c_void_p]
        decref.restype = None

        def make_str(prefix, i):
            return "".join(list(prefix)) + str(i)

        def run_in_thread(fn):
            exc = []
            def target():
                try:
                    fn()
                except BaseException as e:
                    exc.append(e)
            t = Thread(target=target)
            t.start()
            t.join()
            if exc:
                raise exc[0]

        def try_incref_from_other_thread(addr):
            res = []
            def check():
                r = try_incref(addr)
                if r:
                    decref(addr)
                res.append(r)
            run_in_thread(check)
            return res[0]

        # 1. Combined unicode dict
        k_uni = make_str("promote_uni_key_", 1)
        k_uni_id = id(k_uni)
        d_unicode = {k_uni: 10}
        self.assertEqual(try_incref_from_other_thread(k_uni_id), 0)
        run_in_thread(
            lambda: self.assertEqual(
                d_unicode.get(make_str("promote_uni_key_", 1)), 10
            )
        )
        self.assertEqual(try_incref_from_other_thread(k_uni_id), 1)

        # 2. Unicode-generic lookup against a unicode dict
        class ProbeHashKey:
            def __init__(self, target_hash):
                self._hash = target_hash

            def __hash__(self):
                return self._hash

            def __eq__(self, other):
                return False

        k_ug = make_str("promote_ug_key_", 2)
        k_ug_id = id(k_ug)
        k_ug_hash = hash(k_ug)
        d_unicode_gen = {k_ug: 20}
        self.assertEqual(try_incref_from_other_thread(k_ug_id), 0)
        run_in_thread(
            lambda: self.assertIsNone(
                d_unicode_gen.get(ProbeHashKey(k_ug_hash))
            )
        )
        self.assertEqual(try_incref_from_other_thread(k_ug_id), 1)

        # 3. Generic dict with hash collisions
        class CollidingKey:
            def __init__(self, value):
                self.value = value

            def __hash__(self):
                return 0x12345

            def __eq__(self, other):
                return (
                    isinstance(other, CollidingKey)
                    and self.value == other.value
                )

        k_gen1 = CollidingKey(1)
        k_gen2 = CollidingKey(2)
        k_gen1_id = id(k_gen1)
        k_gen2_id = id(k_gen2)
        d_generic = {k_gen1: 100, k_gen2: 200}
        self.assertEqual(try_incref_from_other_thread(k_gen1_id), 0)
        self.assertEqual(try_incref_from_other_thread(k_gen2_id), 0)
        run_in_thread(
            lambda: self.assertIsNone(d_generic.get(CollidingKey(999)))
        )
        self.assertEqual(try_incref_from_other_thread(k_gen1_id), 1)
        self.assertEqual(try_incref_from_other_thread(k_gen2_id), 1)

        # 4a. Split dict lookup via dict.get()
        class SplitTarget1:
            pass

        obj1 = SplitTarget1()
        obj1.anchor = 0
        d_split = obj1.__dict__
        k_split1 = make_str("promote_split_get_", 3)
        k_split1_id = id(k_split1)
        d_split[k_split1] = 30
        if _testinternalcapi is not None:
            self.assertTrue(_testinternalcapi.has_split_table(d_split))
        self.assertEqual(try_incref_from_other_thread(k_split1_id), 0)
        run_in_thread(
            lambda: self.assertEqual(
                d_split.get(make_str("promote_split_get_", 3)), 30
            )
        )
        self.assertEqual(try_incref_from_other_thread(k_split1_id), 1)

        # 4b. Fresh split dict lookup via getattr() (unicodekeys_lookup_split)
        class SplitTarget2:
            pass

        obj2 = SplitTarget2()
        obj2.anchor = 0
        d_split2 = obj2.__dict__
        k_split2 = make_str("promote_split_attr_", 4)
        k_split2_id = id(k_split2)
        d_split2[k_split2] = 40
        if _testinternalcapi is not None:
            self.assertTrue(_testinternalcapi.has_split_table(d_split2))
        self.assertEqual(try_incref_from_other_thread(k_split2_id), 0)
        run_in_thread(
            lambda: self.assertEqual(
                getattr(obj2, make_str("promote_split_attr_", 4)), 40
            )
        )
        self.assertEqual(try_incref_from_other_thread(k_split2_id), 1)

        d_unicode.clear()
        d_unicode_gen.clear()
        d_generic.clear()
        d_split.clear()
        d_split2.clear()

if __name__ == "__main__":
    unittest.main()
