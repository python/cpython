import array
import sys
import threading
import unittest
from collections import UserList
from test import support
from test.support import import_helper
from test.support import threading_helper
try:
    import _testbuffer
except ImportError:
    _testbuffer = None

_testcapi = import_helper.import_module('_testcapi')
_testlimitedcapi = import_helper.import_module('_testlimitedcapi')


NULL = None
PY_SSIZE_T_MIN = _testcapi.PY_SSIZE_T_MIN
PY_SSIZE_T_MAX = _testcapi.PY_SSIZE_T_MAX
LIST_SMALL_ALLOCATED = _testcapi.LIST_SMALL_ALLOCATED

class ListSubclass(list):
    pass


class DelAppend:
    def __init__(self, lst, item):
        self.lst = lst
        self.item = item

    def __del__(self):
        self.lst.append(self.item)


class CAPITest(unittest.TestCase):
    def test_check(self):
        # Test PyList_Check()
        check = _testlimitedcapi.list_check
        self.assertTrue(check([1, 2]))
        self.assertTrue(check([]))
        self.assertTrue(check(ListSubclass([1, 2])))
        self.assertFalse(check({1: 2}))
        self.assertFalse(check((1, 2)))
        self.assertFalse(check(42))
        self.assertFalse(check(object()))

        # CRASHES check(NULL)


    def test_list_check_exact(self):
        # Test PyList_CheckExact()
        check = _testlimitedcapi.list_check_exact
        self.assertTrue(check([1]))
        self.assertTrue(check([]))
        self.assertFalse(check(ListSubclass([1])))
        self.assertFalse(check(UserList([1, 2])))
        self.assertFalse(check({1: 2}))
        self.assertFalse(check(object()))

        # CRASHES check(NULL)

    def test_list_new(self):
        # Test PyList_New()
        list_new = _testlimitedcapi.list_new
        lst = list_new(0)
        self.assertEqual(lst, [])
        self.assertIs(type(lst), list)
        lst2 = list_new(0)
        self.assertIsNot(lst2, lst)
        self.assertRaises(SystemError, list_new, NULL)
        self.assertRaises(SystemError, list_new, -1)
        max_nitem = sys.maxsize // _testcapi.SIZEOF_VOID_P
        self.assertRaises(MemoryError, list_new, max_nitem + 1)
        self.assertRaises(MemoryError, list_new, sys.maxsize)

    def test_list_size(self):
        # Test PyList_Size()
        size = _testlimitedcapi.list_size
        self.assertEqual(size([]), 0)
        self.assertEqual(size([1, 2]), 2)
        self.assertEqual(size(ListSubclass([1, 2])), 2)
        self.assertRaises(SystemError, size, UserList())
        self.assertRaises(SystemError, size, {})
        self.assertRaises(SystemError, size, 23)
        self.assertRaises(SystemError, size, object())
        # CRASHES size(NULL)

    def test_list_get_size(self):
        # Test PyList_GET_SIZE()
        size = _testcapi.list_get_size
        self.assertEqual(size([]), 0)
        self.assertEqual(size([1, 2]), 2)
        self.assertEqual(size(ListSubclass([1, 2])), 2)
        # CRASHES size(object())
        # CRASHES size(23)
        # CRASHES size({})
        # CRASHES size(UserList())
        # CRASHES size(NULL)

    def check_list_get_item(self, getitem, exctype):
        # Common test cases for PyList_GetItem() and PyList_GetItemRef()
        lst = [1, 2, 3]
        self.assertEqual(getitem(lst, 0), 1)
        self.assertEqual(getitem(lst, 2), 3)
        self.assertRaises(IndexError, getitem, lst, 3)
        self.assertRaises(IndexError, getitem, lst, -1)
        self.assertRaises(IndexError, getitem, lst, PY_SSIZE_T_MIN)
        self.assertRaises(IndexError, getitem, lst, PY_SSIZE_T_MAX)
        self.assertRaises(exctype, getitem, 42, 1)
        self.assertRaises(exctype, getitem, (1, 2, 3), 1)
        self.assertRaises(exctype, getitem, {1: 2}, 1)
        # CRASHES getitem(NULL, 1)

    def test_list_getitem(self):
        # Test PyList_GetItem()
        self.check_list_get_item(_testlimitedcapi.list_getitem, SystemError)

    def test_list_get_item_ref(self):
        # Test PyList_GetItemRef()
        self.check_list_get_item(_testlimitedcapi.list_get_item_ref, TypeError)

    def test_list_get_item(self):
        # Test PyList_GET_ITEM()
        get_item = _testcapi.list_get_item
        lst = [1, 2, [1, 2, 3]]
        self.assertEqual(get_item(lst, 0), 1)
        self.assertEqual(get_item(lst, 2), [1, 2, 3])

        # CRASHES for out of index: get_item(lst, 3)
        # CRASHES for get_item(lst, PY_SSIZE_T_MIN)
        # CRASHES for get_item(lst, PY_SSIZE_T_MAX)
        # CRASHES get_item(21, 2)
        # CRASHES get_item(NULL, 1)

    def test_list_setitem(self):
        # Test PyList_SetItem()
        setitem = _testlimitedcapi.list_setitem
        lst = [1, 2, 3]
        setitem(lst, 0, 10)
        self.assertEqual(lst, [10, 2, 3])
        setitem(lst, 2, 12)
        self.assertEqual(lst, [10, 2, 12])
        self.assertRaises(IndexError, setitem, lst, 3 , 5)
        self.assertRaises(IndexError, setitem, lst, -1, 5)
        self.assertRaises(IndexError, setitem, lst, PY_SSIZE_T_MIN, 5)
        self.assertRaises(IndexError, setitem, lst, PY_SSIZE_T_MAX, 5)
        self.assertRaises(SystemError, setitem, (1, 2, 3), 1, 5)
        self.assertRaises(SystemError, setitem, {1: 2}, 1, 5)

        # CRASHES setitem(NULL, 'a', 5)

    def test_list_set_item(self):
        # Test PyList_SET_ITEM()
        set_item = _testcapi.list_set_item
        lst = [1, 2, 3]
        set_item(lst, 1, 10)
        set_item(lst, 2, [1, 2, 3])
        self.assertEqual(lst, [1, 10, [1, 2, 3]])

        # CRASHES for set_item([1], -1, 5)
        # CRASHES for set_item([1], PY_SSIZE_T_MIN, 5)
        # CRASHES for set_item([1], PY_SSIZE_T_MAX, 5)
        # CRASHES for set_item([], 0, 1)
        # CRASHES for set_item(NULL, 0, 1)


    def test_list_insert(self):
        # Test PyList_Insert()
        insert = _testlimitedcapi.list_insert
        lst = [1, 2, 3]
        insert(lst, 0, 23)
        self.assertEqual(lst, [23, 1, 2, 3])
        insert(lst, -1, 22)
        self.assertEqual(lst, [23, 1, 2, 22, 3])
        insert(lst, PY_SSIZE_T_MIN, 1)
        self.assertEqual(lst[0], 1)
        insert(lst, len(lst), 123)
        self.assertEqual(lst[-1], 123)
        insert(lst, len(lst)-1, 124)
        self.assertEqual(lst[-2], 124)
        insert(lst, PY_SSIZE_T_MAX, 223)
        self.assertEqual(lst[-1], 223)

        self.assertRaises(SystemError, insert, (1, 2, 3), 1, 5)
        self.assertRaises(SystemError, insert, {1: 2}, 1, 5)

        # CRASHES insert(NULL, 1, 5)

    def test_list_append(self):
        # Test PyList_Append()
        append = _testlimitedcapi.list_append
        lst = [1, 2, 3]
        append(lst, 10)
        self.assertEqual(lst, [1, 2, 3, 10])
        append(lst, [4, 5])
        self.assertEqual(lst, [1, 2, 3, 10, [4, 5]])
        self.assertRaises(SystemError, append, lst, NULL)
        self.assertRaises(SystemError, append, (), 0)
        self.assertRaises(SystemError, append, 42, 0)
        # CRASHES append(NULL, 0)

    def test_list_getslice(self):
        # Test PyList_GetSlice()
        getslice = _testlimitedcapi.list_getslice
        lst = [1, 2, 3]

        # empty
        self.assertEqual(getslice(lst, PY_SSIZE_T_MIN, 0), [])
        self.assertEqual(getslice(lst, -1, 0), [])
        self.assertEqual(getslice(lst, 3, PY_SSIZE_T_MAX), [])

        # slice
        self.assertEqual(getslice(lst, 1, 3), [2, 3])

        # whole
        self.assertEqual(getslice(lst, 0, len(lst)), lst)
        self.assertEqual(getslice(lst, 0, 100), lst)
        self.assertEqual(getslice(lst, -100, 100), lst)

        self.assertRaises(SystemError, getslice, (1, 2, 3), 0, 0)
        self.assertRaises(SystemError, getslice, 'abc', 0, 0)
        self.assertRaises(SystemError, getslice, 42, 0, 0)

        # CRASHES getslice(NULL, 0, 0)

    def test_list_setslice(self):
        # Test PyList_SetSlice()
        list_setslice = _testlimitedcapi.list_setslice
        def set_slice(lst, low, high, value):
            lst = lst.copy()
            self.assertEqual(list_setslice(lst, low, high, value), 0)
            return lst

        # insert items
        self.assertEqual(set_slice([], 0, 0, list("abc")), list("abc"))
        self.assertEqual(set_slice([], PY_SSIZE_T_MIN, PY_SSIZE_T_MIN, list("abc")), list("abc"))
        self.assertEqual(set_slice([], PY_SSIZE_T_MAX, PY_SSIZE_T_MAX, list("abc")), list("abc"))
        lst = list("abc")
        self.assertEqual(set_slice(lst, 0, 0, ["X"]), list("Xabc"))
        self.assertEqual(set_slice(lst, 1, 1, list("XY")), list("aXYbc"))
        self.assertEqual(set_slice(lst, len(lst), len(lst), ["X"]), list("abcX"))
        # self.assertEqual(set_slice(lst, PY_SSIZE_T_MAX, PY_SSIZE_T_MAX, ["X"]), list("abcX"))

        # replace items
        lst = list("abc")
        self.assertEqual(set_slice(lst, -100, 1, list("X")), list("Xbc"))
        self.assertEqual(set_slice(lst, 1, 2, list("X")), list("aXc"))
        self.assertEqual(set_slice(lst, 1, 3, list("XY")), list("aXY"))
        self.assertEqual(set_slice(lst, 0, 3, list("XYZ")), list("XYZ"))

        # delete items
        lst = list("abcdef")
        self.assertEqual(set_slice(lst, 0, len(lst), []), [])
        self.assertEqual(set_slice(lst, -100, 100, []), [])
        self.assertEqual(set_slice(lst, 1, 5, []), list("af"))
        self.assertEqual(set_slice(lst, 3, len(lst), []), list("abc"))

        # delete items with NULL
        lst = list("abcdef")
        self.assertEqual(set_slice(lst, 0, len(lst), NULL), [])
        self.assertEqual(set_slice(lst, 3, len(lst), NULL), list("abc"))

        self.assertRaises(SystemError, list_setslice, (), 0, 0, [])
        self.assertRaises(SystemError, list_setslice, 42, 0, 0, [])

        # Item finalizer modify the list (clear the list)
        lst = []
        lst.append(DelAppend(lst, 'zombie'))
        self.assertEqual(list_setslice(lst, 0, len(lst), NULL), 0)
        self.assertEqual(lst, ['zombie'])

        # Item finalizer modify the list (remove an list item)
        lst = []
        lst.append(DelAppend(lst, 'zombie'))
        lst.extend("abc")
        self.assertEqual(list_setslice(lst, 0, 1, NULL), 0)
        self.assertEqual(lst, ['a', 'b', 'c', 'zombie'])

        # CRASHES setslice(NULL, 0, 0, [])

    def test_list_sort(self):
        # Test PyList_Sort()
        sort = _testlimitedcapi.list_sort
        lst = [4, 6, 7, 3, 1, 5, 9, 2, 0, 8]
        sort(lst)
        self.assertEqual(lst, list(range(10)))

        lst2 = ListSubclass([4, 6, 7, 3, 1, 5, 9, 2, 0, 8])
        sort(lst2)
        self.assertEqual(lst2, list(range(10)))

        self.assertRaises(SystemError, sort, ())
        self.assertRaises(SystemError, sort, object())
        self.assertRaises(SystemError, sort, NULL)


    def test_list_reverse(self):
        # Test PyList_Reverse()
        reverse = _testlimitedcapi.list_reverse
        def list_reverse(lst):
            self.assertEqual(reverse(lst), 0)
            return lst

        self.assertEqual(list_reverse([]), [])
        self.assertEqual(list_reverse([2, 5, 10]), [10, 5, 2])
        self.assertEqual(list_reverse(list_reverse([2, 5, 10])), [2, 5, 10])

        self.assertRaises(SystemError, reverse, ())
        self.assertRaises(SystemError, reverse, object())
        self.assertRaises(SystemError, reverse, NULL)

    def test_list_astuple(self):
        # Test PyList_AsTuple()
        astuple = _testlimitedcapi.list_astuple
        self.assertEqual(astuple([]), ())
        self.assertEqual(astuple([[]]), ([],))
        self.assertEqual(astuple([2, 5, 10]), (2, 5, 10))

        self.assertRaises(SystemError, astuple, ())
        self.assertRaises(SystemError, astuple, object())
        self.assertRaises(SystemError, astuple, NULL)

    def test_list_clear(self):
        # Test PyList_Clear()
        list_clear = _testcapi.list_clear

        lst = [1, 2, 3]
        self.assertEqual(list_clear(lst), 0)
        self.assertEqual(lst, [])

        lst = []
        self.assertEqual(list_clear(lst), 0)
        self.assertEqual(lst, [])

        self.assertRaises(SystemError, list_clear, ())
        self.assertRaises(SystemError, list_clear, object())

        # Item finalizer modify the list
        lst = []
        lst.append(DelAppend(lst, 'zombie'))
        list_clear(lst)
        self.assertEqual(lst, ['zombie'])

        # CRASHES list_clear(NULL)

    def test_list_extend(self):
        # Test PyList_Extend()
        list_extend = _testcapi.list_extend

        for other_type in (list, tuple, str, iter):
            lst = list("ab")
            arg = other_type("def")
            self.assertEqual(list_extend(lst, arg), 0)
            self.assertEqual(lst, list("abdef"))

        # PyList_Extend(lst, lst)
        lst = list("abc")
        self.assertEqual(list_extend(lst, lst), 0)
        self.assertEqual(lst, list("abcabc"))

        self.assertRaises(TypeError, list_extend, [], object())
        self.assertRaises(SystemError, list_extend, (), list("abc"))

        # CRASHES list_extend(NULL, [])
        # CRASHES list_extend([], NULL)

    def test_uninitialized_list_repr(self):
        lst = _testlimitedcapi.list_new(3)
        self.assertEqual(repr(lst), '[<NULL>, <NULL>, <NULL>]')

    def test_shrink(self):
        # Check list methods shrinking the list
        get_allocated = _testcapi._list_get_allocated
        LIST_SMALL_ALLOCATED = _testcapi.LIST_SMALL_ALLOCATED

        def check_allocated(lst, expected_length):
            size = len(lst)
            self.assertEqual(size, expected_length)

            # See py_list_resize() in Objects/listobject.c
            expected = max(size + (size >> 1) + 6, LIST_SMALL_ALLOCATED)
            self.assertLessEqual(get_allocated(lst), expected)

        # del list[start:end]
        lst = list(range(1024))
        self.assertGreaterEqual(get_allocated(lst), 1024)
        del lst[128:]
        check_allocated(lst, 128)
        del lst[8:]
        check_allocated(lst, 8)

        # del list[start:end:step] with step != 1
        lst = list(range(1024))
        self.assertGreaterEqual(get_allocated(lst), 1024)
        del lst[::2]
        del lst[::2]
        check_allocated(lst, 256)
        del lst[::2]
        del lst[::2]
        del lst[::2]
        del lst[::2]
        check_allocated(lst, 16)

        # del list[index]
        lst = list(range(1024))
        self.assertGreaterEqual(get_allocated(lst), 1024)
        for _ in range(1024 - 128):
            del lst[-1]
        check_allocated(lst, 128)
        for _ in range(120):
            del lst[-1]
        check_allocated(lst, 8)

        # list.pop()
        lst = list(range(1024))
        self.assertGreaterEqual(get_allocated(lst), 1024)
        for _ in range(1024 - 128):
            lst.pop()
        check_allocated(lst, 128)
        for _ in range(120):
            lst.pop()
        check_allocated(lst, 8)

        # Iterator with a bad __length_hint__() estimation
        class Iterator:
            def __init__(self, items):
                self.data = tuple(items)
                self.pos = 0

            def __iter__(self):
                return self

            def __length_hint__(self):
                return len(self.data) * 8

            def __next__(self):
                try:
                    item = self.data[self.pos]
                except IndexError:
                    raise StopIteration
                self.pos += 1
                return item

        # list.extend(iterator) with bad __length_hint__() estimation
        lst = []
        items = list(range(8))
        lst.extend(Iterator(items))
        check_allocated(lst, len(items))


class ListBuilderTests(unittest.TestCase):
    def create_builder(self, size):
        # Test PyListBuilder_Create()
        return _testlimitedcapi.PyListBuilder(size)

    def list_equal(self, result, expected):
        if not isinstance(expected, list):
            expected = list(expected)
        self.assertEqual(result, expected)
        self.assertEqual(type(result), list)

    def create_items(self, nitem):
        # Call object() to create unique objects. Don't use small integers
        # which are immortal (and so would not detect reference leaks).
        return tuple(object() for i in range(nitem))

    def test_create_overflow(self):
        # Test PyListBuilder_Create() check for integer overflow
        max_nitem = sys.maxsize // _testcapi.SIZEOF_VOID_P
        self.assertRaises(MemoryError, self.create_builder, max_nitem + 1)
        self.assertRaises(MemoryError, self.create_builder, sys.maxsize)

    def check_append(self, method):
        items = self.create_items(3)
        for size in (0, len(items), len(items) * 10):
            with self.subTest(size=size):
                builder = self.create_builder(size)
                append = getattr(builder, method)
                for item in items:
                    append(item)
                # CRASHES append(NULL)
                self.list_equal(builder.finish(), items)

        # test MemoryError
        builder = self.create_builder(0)
        append = getattr(builder, method)
        with self.assertRaises(MemoryError):
            with support.inject_memory_error_cm():
                append("alloc failed")
        for item in items:
            append(item)
        self.list_equal(builder.finish(), items)

        # Methods only check for NULL in debug mode
        if support.Py_DEBUG:
            builder = self.create_builder(0)
            append = getattr(builder, method)
            with self.assertRaises(SystemError):
                append(NULL)
            append("after")
            self.list_equal(builder.finish(), ["after"])

    def test_append(self):
        # Test PyListBuilder_Append()
        self.check_append('append')

    def test_append_steal(self):
        # Test PyListBuilder_AppendSteal()
        self.check_append('append_steal')

    def check_extend(self, method):
        items = self.create_items(5)
        for size in (0, len(items), len(items) * 10):
            with self.subTest(size=size):
                builder = self.create_builder(size)
                extend = getattr(builder, method)
                extend(items)
                self.list_equal(builder.finish(), items)

        # test MemoryError
        builder = self.create_builder(0)
        extend = getattr(builder, method)
        items_error = ("alloc failed",)
        with self.assertRaises(MemoryError):
            with support.inject_memory_error_cm():
                extend(items_error)
        extend(items)
        self.list_equal(builder.finish(), items)

        # Methods only check for NULL items in debug mode
        if support.Py_DEBUG:
            # test tuple with a NULL item
            items = (object(), object(), NULL)
            builder = self.create_builder(0)
            extend = getattr(builder, method)
            with self.assertRaises(SystemError):
                extend(items)
            # On error, added items are discarded
            self.list_equal(builder.finish(), [])

    def test_extend(self):
        # Test PyListBuilder_Extend()
        self.check_extend('extend')

        # CRASHES builder = self.create_builder(0)
        # CRASHES builder.extend(NULL)

    def test_extend_iter_error(self):
        class IterError:
            def __init__(self):
                self.index = 1

            def __iter__(self):
                return self

            def __next__(self):
                value = self.index
                self.index += 1
                if value >= 3:
                    raise ValueError("iter error")
                return value

        # On error, restore the builder to its previous state:
        # discard added items
        iterable = IterError()
        builder = self.create_builder(0)
        builder.append("before")
        with self.assertRaisesRegex(ValueError, "iter error"):
            builder.extend(iterable)
        self.assertEqual(iterable.index, 4)
        builder.append("after")
        self.list_equal(builder.finish(), ["before", "after"])

    def test_extend_array(self):
        # Test PyListBuilder_ExtendArray()
        self.check_extend('extend_array')

    def test_extend_array_steal(self):
        # Test PyListBuilder_ExtendArraySteal()
        self.check_extend('extend_array_steal')

    def test_empty(self):
        list_get_allocated = _testcapi._list_get_allocated
        empty_tuple = ()

        for size in (0, LIST_SMALL_ALLOCATED, 1024):
            with self.subTest(size=size):
                builder = self.create_builder(size)
                builder.extend(empty_tuple)
                builder.extend_array(empty_tuple)
                builder.extend_array_steal(empty_tuple)
                result = builder.finish()
                self.list_equal(result, [])

                if size == 0 or size > LIST_SMALL_ALLOCATED:
                    expected = 0
                else:
                    expected = size
                self.assertEqual(list_get_allocated(result), expected)

    @staticmethod
    def compute_allocated(size):
        return ((size + (size >> 3) + 6) & ~3)

    def test_no_shrink(self):
        # PyListBuilder methods must not shrink the list before Finish()
        get_allocated = _testcapi._list_get_allocated

        def check_allocated():
            self.assertEqual(builder.get_allocated(), alloc)

        alloc = 2048
        builder = self.create_builder(alloc)
        check_allocated()

        builder.append('a')
        check_allocated()
        builder.append_steal('b')
        check_allocated()
        builder.extend(('c',))
        check_allocated()
        builder.extend_array(('d',))
        check_allocated()
        builder.extend_array(('e',))
        check_allocated()

        result = builder.finish()
        self.list_equal(result, 'abcde')
        self.assertEqual(get_allocated(result),
                         self.compute_allocated(len(result)))

    def test_finish_shrink(self):
        # PyListBuilder_Finish() shrinks the list if its allocated size
        # is way too big
        list_get_allocated = _testcapi._list_get_allocated

        def check_allocated(items, alloc, expected=None):
            builder = self.create_builder(alloc)
            builder.extend(items)
            result = builder.finish()
            self.list_equal(result, list(items))
            if expected is None:
                expected = self.compute_allocated(len(items))
            self.assertEqual(list_get_allocated(result), expected)

        # small list
        items = [1, 2, 3]
        check_allocated(items, 1024)

        alloc = LIST_SMALL_ALLOCATED
        check_allocated(items, alloc, alloc)

        # larger list
        items = tuple(range(100))
        check_allocated(items, (len(items) + 1) * 2)

        alloc = len(items) * 2
        check_allocated(items, alloc, alloc)

        # do not shrink on MemoryError
        alloc = 1024
        builder = self.create_builder(alloc)
        builder.append(1)
        with support.inject_memory_error_cm():
            # list_resize() never fails when shrinking
            result = builder.finish()
        self.list_equal(result, [1])
        self.assertEqual(list_get_allocated(result), alloc)

    def test_combined(self):
        # Call each method twice: it must not fail/crash.
        builder = self.create_builder(0)
        builder.append('a')
        builder.append_steal('b')
        builder.extend(('c',))
        builder.extend_array(('d',))
        builder.extend_array_steal(('e',))
        builder.append('A')
        builder.append_steal('B')
        builder.extend(('C',))
        builder.extend_array(('D',))
        builder.extend_array_steal(('E',))
        self.list_equal(builder.finish(), list('abcdeABCDE'))

    def test_discard(self):
        # Test PyListBuilder_Discard(): must not leak memory
        builder = self.create_builder(0)
        builder.extend([2, 5, 7])
        builder.discard()

    @threading_helper.requires_working_threading()
    def test_thread(self):
        # PyListBuilder can be used by multiple threads: it's up to the caller
        # to implement a lock to prevent concurrent accesses.
        builder = self.create_builder(0)

        def thread_func(builder):
            builder.append('a')
            builder.append_steal('b')
            builder.extend(('c',))
            builder.extend_array(('d',))
            builder.extend_array_steal(('e',))

        thread = threading.Thread(target=thread_func, args=(builder,))
        thread.start()
        threading_helper.join_thread(thread)

        self.list_equal(builder.finish(), list('abcde'))

    def test_from_buffer(self):
        # Test PyListBuilder_FromBuffer()
        data = b'abc'
        builder = self.create_builder(0)
        mview = memoryview(data)
        builder.from_buffer(mview)
        self.list_equal(builder.finish(), list(data))

        numbers = [1.5, 3.0, 5.0]
        builder = self.create_builder(0)
        mview = memoryview(array.array('d', numbers))
        builder.from_buffer(mview)
        self.list_equal(builder.finish(), numbers)

    def test_from_buffer_memoryerror(self):
        # Inject MemoryError in the middle of the array: reset the builder
        # to its previous state, discard added float objects
        numbers = array.array('d', [2.0] * 128)
        mview = memoryview(numbers)
        builder = self.create_builder(0)
        with self.assertRaises(MemoryError):
            with support.inject_memory_error_cm(start=len(numbers) // 2):
                builder.from_buffer(mview)
        self.list_equal(builder.finish(), [])

    @unittest.skipIf(_testbuffer is None, 'need _testbuffer')
    def test_from_buffer_ndarray(self):
        # PyListBuilder_FromBuffer() requires 1 dimension
        array_0d = _testbuffer.ndarray(ord(b"a"), format='B',
                                       shape=(), strides=())
        array_2d = _testbuffer.ndarray(list(b"abcdefgh"), format='B',
                                       shape=(4, 2), strides=(2, 1))

        for array in (array_0d, array_2d):
            with self.subTest(array=array):
                builder = self.create_builder(0)
                ndim = array.ndim
                errmsg = ('require a buffer of 1 dimension, '
                          f'got {ndim} dimentions')
                with self.assertRaisesRegex(ValueError, errmsg):
                    builder.from_buffer(array)
                self.list_equal(builder.finish(), [])


if __name__ == "__main__":
    unittest.main()
