import gc
import threading
import unittest

from test import support
from test.support import import_helper
from test.support import threading_helper

# Skip this test if the _testcapi, _testlimitedcapi or _testinternalcapi
# modules aren't available.
_testcapi = import_helper.import_module('_testcapi')
_testlimitedcapi = import_helper.import_module('_testlimitedcapi')
_testinternalcapi = import_helper.import_module('_testinternalcapi')


NULL = None
PySet_MINSIZE = _testcapi.PySet_MINSIZE


class set_subclass(set):
    pass

class frozenset_subclass(frozenset):
    pass


class BaseSetTests:
    def assertImmutable(self, action, *args):
        self.assertRaises(SystemError, action, frozenset(), *args)
        self.assertRaises(SystemError, action, frozenset({1}), *args)
        self.assertRaises(SystemError, action, frozenset_subclass(), *args)
        self.assertRaises(SystemError, action, frozenset_subclass({1}), *args)


class TestSetCAPI(BaseSetTests, unittest.TestCase):
    def test_set_check(self):
        # Test PySet_Check()
        check = _testlimitedcapi.set_check
        self.assertTrue(check(set()))
        self.assertTrue(check({1, 2}))
        self.assertFalse(check(frozenset()))
        self.assertTrue(check(set_subclass()))
        self.assertFalse(check(frozenset_subclass()))
        self.assertFalse(check(object()))
        # CRASHES: check(NULL)

    def test_set_check_exact(self):
        # Test PySet_CheckExact()
        check = _testlimitedcapi.set_checkexact
        self.assertTrue(check(set()))
        self.assertTrue(check({1, 2}))
        self.assertFalse(check(frozenset()))
        self.assertFalse(check(set_subclass()))
        self.assertFalse(check(frozenset_subclass()))
        self.assertFalse(check(object()))
        # CRASHES: check(NULL)

    def test_frozenset_check(self):
        # Test PyFrozenSet_Check()
        check = _testlimitedcapi.frozenset_check
        self.assertFalse(check(set()))
        self.assertTrue(check(frozenset()))
        self.assertTrue(check(frozenset({1, 2})))
        self.assertFalse(check(set_subclass()))
        self.assertTrue(check(frozenset_subclass()))
        self.assertFalse(check(object()))
        # CRASHES: check(NULL)

    def test_frozenset_check_exact(self):
        # Test PyFrozenSet_CheckExact()
        check = _testlimitedcapi.frozenset_checkexact
        self.assertFalse(check(set()))
        self.assertTrue(check(frozenset()))
        self.assertTrue(check(frozenset({1, 2})))
        self.assertFalse(check(set_subclass()))
        self.assertFalse(check(frozenset_subclass()))
        self.assertFalse(check(object()))
        # CRASHES: check(NULL)

    def test_anyset_check(self):
        # Test PyAnySet_Check()
        check = _testlimitedcapi.anyset_check
        self.assertTrue(check(set()))
        self.assertTrue(check({1, 2}))
        self.assertTrue(check(frozenset()))
        self.assertTrue(check(frozenset({1, 2})))
        self.assertTrue(check(set_subclass()))
        self.assertTrue(check(frozenset_subclass()))
        self.assertFalse(check(object()))
        # CRASHES: check(NULL)

    def test_anyset_check_exact(self):
        # Test PyAnySet_CheckExact()
        check = _testlimitedcapi.anyset_checkexact
        self.assertTrue(check(set()))
        self.assertTrue(check({1, 2}))
        self.assertTrue(check(frozenset()))
        self.assertTrue(check(frozenset({1, 2})))
        self.assertFalse(check(set_subclass()))
        self.assertFalse(check(frozenset_subclass()))
        self.assertFalse(check(object()))
        # CRASHES: check(NULL)

    def test_set_new(self):
        # Test PySet_New()
        set_new = _testlimitedcapi.set_new
        self.assertEqual(set_new(NULL).__class__, set)
        self.assertEqual(set_new(NULL), set())
        self.assertEqual(set_new((1, 1, 2)), {1, 2})
        self.assertEqual(set_new([1, 1, 2]), {1, 2})
        with self.assertRaisesRegex(TypeError, 'object is not iterable'):
            set_new(object())
        with self.assertRaisesRegex(TypeError, 'object is not iterable'):
            set_new(1)
        with self.assertRaisesRegex(TypeError, "unhashable type: 'dict'"):
            set_new((1, {}))

    def test_frozenset_new(self):
        # Test PyFrozenSet_New()
        frozenset_new = _testlimitedcapi.frozenset_new
        self.assertEqual(frozenset_new().__class__, frozenset)
        self.assertEqual(frozenset_new(), frozenset())
        self.assertEqual(frozenset_new((1, 1, 2)), frozenset({1, 2}))
        self.assertEqual(frozenset_new([1, 1, 2]), frozenset({1, 2}))
        with self.assertRaisesRegex(TypeError, 'object is not iterable'):
            frozenset_new(object())
        with self.assertRaisesRegex(TypeError, 'object is not iterable'):
            frozenset_new(1)
        with self.assertRaisesRegex(TypeError, "unhashable type: 'dict'"):
            frozenset_new((1, {}))

    def test_set_size(self):
        # Test PySet_Size()
        get_size = _testlimitedcapi.set_size
        self.assertEqual(get_size(set()), 0)
        self.assertEqual(get_size(frozenset()), 0)
        self.assertEqual(get_size({1, 1, 2}), 2)
        self.assertEqual(get_size(frozenset({1, 1, 2})), 2)
        self.assertEqual(get_size(set_subclass((1, 2, 3))), 3)
        self.assertEqual(get_size(frozenset_subclass((1, 2, 3))), 3)
        with self.assertRaises(SystemError):
            get_size(object())
        # CRASHES: get_size(NULL)

    def test_set_get_size(self):
        # Test PySet_GET_SIZE() macro
        get_size = _testcapi.set_get_size
        self.assertEqual(get_size(set()), 0)
        self.assertEqual(get_size(frozenset()), 0)
        self.assertEqual(get_size({1, 1, 2}), 2)
        self.assertEqual(get_size(frozenset({1, 1, 2})), 2)
        self.assertEqual(get_size(set_subclass((1, 2, 3))), 3)
        self.assertEqual(get_size(frozenset_subclass((1, 2, 3))), 3)
        # CRASHES: get_size(NULL)
        # CRASHES: get_size(object())

    def test_set_contains(self):
        # Test PySet_Contains()
        contains = _testlimitedcapi.set_contains
        for cls in (set, frozenset, set_subclass, frozenset_subclass):
            with self.subTest(cls=cls):
                instance = cls((1, 2))
                self.assertTrue(contains(instance, 1))
                self.assertFalse(contains(instance, 'missing'))
                with self.assertRaisesRegex(TypeError, "unhashable type: 'list'"):
                    contains(instance, [])
        # CRASHES: contains(instance, NULL)
        # CRASHES: contains(NULL, object())
        # CRASHES: contains(NULL, NULL)

    def test_add(self):
        # Test PySet_Add()
        add = _testlimitedcapi.set_add
        for cls in (set, set_subclass):
            with self.subTest(cls=cls):
                instance = cls((1, 2))
                self.assertEqual(add(instance, 1), 0)
                self.assertEqual(instance, {1, 2})
                self.assertEqual(add(instance, 3), 0)
                self.assertEqual(instance, {1, 2, 3})
                with self.assertRaisesRegex(TypeError, "unhashable type: 'list'"):
                    add(instance, [])
        with self.assertRaises(SystemError):
            add(object(), 1)
        self.assertImmutable(add, 1)
        # CRASHES: add(NULL, object())
        # CRASHES: add(instance, NULL)
        # CRASHES: add(NULL, NULL)

    def test_add_frozenset(self):
        # Test PySet_Add()
       add = _testlimitedcapi.set_add
       frozen_set = frozenset()
       # test adding an element to a non-uniquely referenced frozenset throws an exception
       self.assertRaises(SystemError, add, frozen_set, 1)

    def test_discard(self):
        # Test PySet_Discard()
        discard = _testlimitedcapi.set_discard
        for cls in (set, set_subclass):
            with self.subTest(cls=cls):
                instance = cls((1, 2))
                self.assertEqual(discard(instance, 3), 0)
                self.assertEqual(instance, {1, 2})
                self.assertEqual(discard(instance, 1), 1)
                self.assertEqual(instance, {2})
                self.assertEqual(discard(instance, 2), 1)
                self.assertEqual(instance, set())
                self.assertEqual(discard(instance, 2), 0)
                self.assertEqual(instance, set())
                with self.assertRaisesRegex(TypeError, "unhashable type: 'list'"):
                    discard(instance, [])
        with self.assertRaises(SystemError):
            discard(object(), 1)
        self.assertImmutable(discard, 1)
        # CRASHES: discard(NULL, object())
        # CRASHES: discard(instance, NULL)
        # CRASHES: discard(NULL, NULL)

    def test_pop(self):
        # Test PySet_Pop()
        pop = _testlimitedcapi.set_pop
        orig = (1, 2)
        for cls in (set, set_subclass):
            with self.subTest(cls=cls):
                instance = cls(orig)
                self.assertIn(pop(instance), orig)
                self.assertEqual(len(instance), 1)
                self.assertIn(pop(instance), orig)
                self.assertEqual(len(instance), 0)
                with self.assertRaises(KeyError):
                    pop(instance)
        with self.assertRaises(SystemError):
            pop(object())
        self.assertImmutable(pop)
        # CRASHES: pop(NULL)

    def test_clear(self):
        # Test PySet_Clear()
        clear = _testlimitedcapi.set_clear
        for cls in (set, set_subclass):
            with self.subTest(cls=cls):
                instance = cls((1, 2))
                self.assertEqual(clear(instance), 0)
                self.assertEqual(instance, set())
                self.assertEqual(clear(instance), 0)
                self.assertEqual(instance, set())
        with self.assertRaises(SystemError):
            clear(object())
        self.assertImmutable(clear)
        # CRASHES: clear(NULL)

    def test_table_size_empty(self):
        # Test the set table size of empty sets
        set_new = _testlimitedcapi.set_new
        get_table_size = _testcapi.set_get_table_size

        empty_table_size = PySet_MINSIZE
        self.assertEqual(get_table_size(set_new(NULL)), empty_table_size)
        self.assertEqual(get_table_size(set_new(dict())), empty_table_size)
        self.assertEqual(get_table_size(set_new(set())), empty_table_size)
        self.assertEqual(get_table_size(set_new(tuple())), empty_table_size)

    def test_table_size_add(self):
        # Test the set table size using set.add() and set.update(tuple)
        set_new = _testlimitedcapi.set_new
        get_table_size = _testcapi.set_get_table_size
        update = _testinternalcapi.set_update

        s1 = set_new(NULL)
        s2 = set_new(NULL)
        for used, table_size in (
            # used <= 50_000: table size = used * 4
            (10, 32),
            (20, 128),
            (100, 512),
            (400, 2_048),
            (1_500, 8_192),
            (5_000, 32_768),
            (20_000, 131_072),
            # used > 50_000: table size = used * 2
            (80_000, 262_144),
        ):
            items = tuple(range(len(s1), used))
            for item in items:
                s1.add(item)
            self.assertEqual(get_table_size(s1), table_size, len(s1))

            update(s2, items)
            self.assertEqual(get_table_size(s2), table_size, len(s2))

    def test_table_size_update(self):
        # Test the set table size using set.update(set) and set.update(dict)
        set_new = _testlimitedcapi.set_new
        get_table_size = _testcapi.set_get_table_size
        update = _testinternalcapi.set_update

        for used, table_size in (
            # table size = used * 2
            (5, 16),
            (8, 32),
            (16, 64),
            (32, 128),
            (64, 256),
            (128, 512),
            (256, 1024),
            (512, 2048),
        ):
            s1 = set_new(NULL)
            update(s1, set(range(used)))
            self.assertEqual(get_table_size(s1), table_size, len(s1))

            s2 = set_new(NULL)
            items = range(used)
            update(s2, dict.fromkeys(items))
            self.assertEqual(get_table_size(s2), table_size, len(s2))

    def test_table_size_difference(self):
        # Test the set table size on "set -= set".
        # set_difference_update_internal() resizes the table if more than
        # 1/4th are dummies.
        get_table_size = _testcapi.set_get_table_size

        # 1_024 => 512 items: table_size = used*4 if used <= 50_000.
        # The set table grows in this case!
        s = set(range(1024))
        self.assertEqual(get_table_size(s), 2048, len(s))
        s -= set(range(512))
        self.assertEqual(get_table_size(s), 4096, len(s))

        # 200_000 => 60_000 items: table_size = used*2 if used > 50_000
        s = set(range(200_000))
        self.assertEqual(get_table_size(s), 524_288, len(s))
        s -= set(range(140_000))
        self.assertEqual(get_table_size(s), 131_072, len(s))


class TestInternalCAPI(BaseSetTests, unittest.TestCase):
    def test_set_update(self):
        # Test _PySet_Update()
        update = _testinternalcapi.set_update
        for cls in (set, set_subclass):
            for it in ('ab', ('a', 'b'), ['a', 'b'],
                       set('ab'), set_subclass('ab'),
                       frozenset('ab'), frozenset_subclass('ab')):
                with self.subTest(cls=cls, it=it):
                    instance = cls()
                    self.assertEqual(update(instance, it), 0)
                    self.assertEqual(instance, {'a', 'b'})
                    instance = cls(it)
                    self.assertEqual(update(instance, it), 0)
                    self.assertEqual(instance, {'a', 'b'})
            with self.assertRaisesRegex(TypeError, 'object is not iterable'):
                update(cls(), 1)
            with self.assertRaisesRegex(TypeError, "unhashable type: 'dict'"):
                update(cls(), [{}])
        with self.assertRaises(SystemError):
            update(object(), 'ab')
        self.assertImmutable(update, 'ab')
        # CRASHES: update(NULL, object())
        # CRASHES: update(instance, NULL)
        # CRASHES: update(NULL, NULL)

    def test_set_next_entry(self):
        # Test _PySet_NextEntryRef()
        set_next = _testinternalcapi.set_next_entry
        for cls in (set, set_subclass, frozenset, frozenset_subclass):
            with self.subTest(cls=cls):
                instance = cls('abc')
                pos = 0
                items = []
                while True:
                    res = set_next(instance, pos)
                    if res is None:
                        break
                    rc, pos, hash_, item = res
                    items.append(item)
                    self.assertEqual(rc, 1)
                    self.assertIn(item, instance)
                    self.assertEqual(hash(item), hash_)
                self.assertEqual(items, list(instance))
        with self.assertRaises(SystemError):
            set_next(object(), 0)
        # CRASHES: set_next(NULL, 0)


class BaseSetBuilderTests:
    UNHASHABLE = [1, 2, 3]
    SET_TYPE = None

    def create_builder(self, size=0):
        # Test PySetBuilder_CreateSet() or PySetBuilder_CreateFrozenSet()
        return _testcapi.PySetBuilder(self.SET_TYPE, size)

    def set_equal(self, result, expected):
        if not isinstance(expected, self.SET_TYPE):
            expected = self.SET_TYPE(expected)
        self.assertEqual(result, expected)
        self.assertEqual(type(result), self.SET_TYPE)

    def assert_unhashable(self):
        err_msg = f"unhashable type: '{type(self.UNHASHABLE).__name__}'"
        return self.assertRaisesRegex(TypeError, err_msg)

    def test_empty(self):
        set_get_table_size = _testcapi.set_get_table_size

        for size in (0, 1024):
            with self.subTest(size=size):
                builder = self.create_builder(size)
                empty_tuple = ()
                builder.update(empty_tuple)
                builder.update_array(empty_tuple)
                builder.update_array_steal(empty_tuple)
                result = builder.finish()
                self.assertEqual(result, self.SET_TYPE())
                self.assertEqual(set_get_table_size(result),
                                 PySet_MINSIZE)

    def test_get_table_set(self):
        # Test size parameter of PySetBuilder_CreateSet()
        # or PySetBuilder_CreateFrozenSet()

        def check_table_size(size, table_size):
            builder = self.create_builder(size)
            self.assertEqual(builder.get_table_size(), table_size)

        check_table_size(0, PySet_MINSIZE)
        check_table_size(PySet_MINSIZE // 2, PySet_MINSIZE)
        check_table_size(PySet_MINSIZE - 1, PySet_MINSIZE * 2)
        check_table_size(PySet_MINSIZE, PySet_MINSIZE * 4)
        check_table_size(2 ** 15 - 1, 2 ** 16)

    def create_items(self, nitem):
        # Use mortal (and unique) objects to be able to detect reference leaks
        return tuple(object() for _ in range(nitem))

    def check_add_method(self, add_method):
        items = self.create_items(PySet_MINSIZE * 2 - 1)
        for prealloc in (0, len(items) // 2, len(items), len(items) * 10):
            with self.subTest(prealloc=prealloc):
                builder = self.create_builder()
                add = getattr(builder, add_method)
                for item in items:
                    add(item)
                self.set_equal(builder.finish(), items)

        # Test error (unhashable type)
        builder = self.create_builder(0)
        builder.update('abc')
        add = getattr(builder, add_method)
        with self.assert_unhashable():
            add(self.UNHASHABLE)
        self.set_equal(builder.finish(), 'abc')

        # Inject MemoryError
        builder = self.create_builder(0)
        add = getattr(builder, add_method)
        added = 0
        with self.assertRaises(MemoryError):
            with support.inject_memory_error_cm():
                for item in items:
                    add(item)
                    added += 1
        result = builder.finish()
        # Tolerate off-by-one error: MemoryError can be raised after add(item)
        # and before "added += 1"
        expected = (self.SET_TYPE(items[:added]),
                    self.SET_TYPE(items[:added + 1]))
        self.assertIn(result, expected)

    def test_add(self):
        # Test PySetBuilder_Add()
        self.check_add_method('add')

    def test_add_steal(self):
        # Test PySetBuilder_AddSteal()
        self.check_add_method('add_steal')

    def check_update_method(self, update_method):
        items = self.create_items(PySet_MINSIZE - 1)
        items2 = self.create_items(PySet_MINSIZE - 1)
        common = self.create_items(PySet_MINSIZE - 1)
        expected = set(items) | set(items2) | set(common)
        total = len(expected)
        self.assertEqual(total, len(items) + len(items2) + len(common))
        empty = ()

        for prealloc in (0, total // 2, total, total * 10):
            with self.subTest(prealloc=prealloc):
                builder = self.create_builder(prealloc)
                update = getattr(builder, update_method)
                update(items + common)
                update(common + items2)
                update(empty)  # test nitem=0
                self.set_equal(builder.finish(), expected)

        # Test error path: first or last item is not hashable
        for first in (True, False):
            with self.subTest(first=first):
                if first:
                    items_error = (self.UNHASHABLE, *items)
                    expected = ()
                else:
                    items_error = (*items, self.UNHASHABLE)
                    expected = items
                builder = self.create_builder(0)
                update = getattr(builder, update_method)
                with self.assert_unhashable():
                    update(items_error)
                self.set_equal(builder.finish(), expected)

        # Inject MemoryError
        many_items = self.create_items(1024)
        builder = self.create_builder(0)
        update = getattr(builder, update_method)
        with self.assertRaises(MemoryError):
            with support.inject_memory_error_cm():
                update(many_items)
        if update_method != 'update':
            self.set_equal(builder.finish(), ())
        else:
            # On error, PySetBuilder_Update() doesn't remove added items.
            # It starts by filling the smalltable before trying to allocate
            # a table on the heap memory.
            result = builder.finish()
            self.assertGreater(len(result), 0, result)
            self.assertLess(len(result), PySet_MINSIZE, result)

    def test_update(self):
        # Test PySetBuilder_Update()
        self.check_update_method('update')

    def test_update_array(self):
        # Test PySetBuilder_UpdateArray()
        self.check_update_method('update_array')

    def test_update_array_steal(self):
        # Test PySetBuilder_UpdateArraySteal()
        self.check_update_method('update_array_steal')

    def test_finish_gc_track(self):
        # Test PySetBuilder_Finish(): only track a frozenset object in the GC
        # if at least one item is tracked by the GC, but always track set
        # objects in the GC.

        # set objects are always tracked by the GC
        ALWAYS_TRACK = (self.SET_TYPE == set)

        # Empty set/frozenset
        builder = self.create_builder()
        self.assertEqual(gc.is_tracked(builder.finish()), ALWAYS_TRACK)

        # Integers are not tracked by the GC
        items = [2, 5, 7]
        self.assertTrue(all(not gc.is_tracked(item) for item in items))
        builder = self.create_builder()
        builder.update(items)
        self.assertEqual(gc.is_tracked(builder.finish()), ALWAYS_TRACK)

        # Create an object tracked by the GC
        class MyObject:
            pass
        obj = MyObject()
        self.assertTrue(gc.is_tracked(obj))

        builder = self.create_builder()
        builder.add(obj)
        self.assertTrue(gc.is_tracked(builder.finish()))

        # test again, now using PySetBuilder_Update()
        builder = self.create_builder()
        builder.update([obj])
        self.assertTrue(gc.is_tracked(builder.finish()))

    def test_finish_shrink(self):
        # Check that PySetBuilder_Finish() shrinks the table
        # if the set/frozenset table is way too big
        set_get_table_size = _testcapi.set_get_table_size

        builder = self.create_builder(1024)
        builder.update([1])
        result = builder.finish()
        self.set_equal(result, [1])
        self.assertEqual(set_get_table_size(result), PySet_MINSIZE)

        items = self.create_items(127)
        builder = self.create_builder(len(items) * 100)
        builder.update(items)
        result = builder.finish()
        self.set_equal(result, items)
        self.assertEqual(set_get_table_size(result), 256)

    def test_discard(self):
        # Test PySetBuilder_Discard(): must not leak memory

        builder = self.create_builder(0)
        builder.discard()

        for prealloc in (0, 3, 100):
            for items in (
                (),          # empty
                [2, 5, 7],   # use the small table
                range(100),  # allocate a new table
            ):
                with self.subTest(prealloc=prealloc, items=items):
                    builder = self.create_builder(prealloc)
                    builder.update(items)
                    builder.discard()

    @threading_helper.requires_working_threading()
    def test_thread(self):
        # PySetBuilder can be used by multiple threads: it's up to the caller
        # to implement a lock to prevent concurrent accesses.
        builder = self.create_builder()

        def thread_func(builder):
            builder.add('a')
            builder.add_steal('b')
            builder.update(('c',))
            builder.update_array(('d',))
            builder.update_array_steal(('e',))

        thread = threading.Thread(target=thread_func, args=(builder,))
        thread.start()
        threading_helper.join_thread(thread)

        self.set_equal(builder.finish(), 'abcde')

    def test_contains(self):
        # Test PySetBuilder_Contains()
        obj1 = object()
        obj2 = object()
        obj3 = object()
        unhashable = [1, 2, 3]

        builder = self.create_builder(0)
        for obj in (obj1, obj2, obj3):
            self.assertEqual(builder.contains(obj), 0)
        with self.assertRaisesRegex(TypeError, 'unhashable type'):
            builder.contains(unhashable)

        builder.add(obj1)
        builder.add(obj2)
        self.assertEqual(builder.contains(obj1), 1)
        self.assertEqual(builder.contains(obj2), 1)
        self.assertEqual(builder.contains(obj3), 0)
        builder.discard()


class SetBuilderTests(BaseSetBuilderTests, unittest.TestCase):
    SET_TYPE = set


class FrozenSetBuilderTests(BaseSetBuilderTests, unittest.TestCase):
    SET_TYPE = frozenset


if __name__ == "__main__":
    unittest.main()
