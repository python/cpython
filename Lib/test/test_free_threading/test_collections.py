import unittest
from collections import Counter, OrderedDict, deque
from copy import copy
from test.support import threading_helper

threading_helper.requires_working_threading(module=True)


class TestDeque(unittest.TestCase):
    def test_copy_race(self):
        # gh-144809: Test that deque copy is thread safe. It previously
        # could raise a "deque mutated during iteration" error.
        d = deque(range(100))

        def mutate():
            for i in range(1000):
                d.append(i)
                if len(d) > 200:
                    d.popleft()

        def copy_loop():
            for _ in range(1000):
                copy(d)

        threading_helper.run_concurrently([mutate, copy_loop])

    def test_index_race_in_ac(self):
        # gh-150750: There was a c_default specified as `Py_SIZE(self)`,
        # it was used without a critical section.

        d = deque(range(100))

        def index():
            for _ in range(10000):
                try:
                    d.index(50)
                except ValueError:
                    pass

        def mutate():
            for _ in range(10000):
                d.append(0)
                d.clear()
                d.extend(range(100))
                d.appendleft(-1)

        threading_helper.run_concurrently(
            [index, *[mutate for _ in range(3)]],
        )


class TestCounter(unittest.TestCase):
    def test_update_concurrent(self):
        # gh-151633: concurrent Counter.update calls must not cause use-after-free
        NTHREADS = 4
        PER_THREAD = 5000
        c = Counter()
        data = ('x',) * PER_THREAD
        threading_helper.run_concurrently(
            c.update, nthreads=NTHREADS, args=(data,)
        )
        self.assertEqual(c['x'], NTHREADS * PER_THREAD)


class TestOrderedDict(unittest.TestCase):
    def test_iterator_update_clear_race(self):
        # gh-151627: OrderedDict iterator construction must not race with
        # concurrent clear()/update() operations that mutate the linked list.
        od = OrderedDict((i, i) for i in range(100))

        def mutate():
            for i in range(5000):
                od.clear()
                od.update(((i, i), (i + 1, i + 1), (i + 2, i + 2)))

        def iterate():
            for _ in range(5000):
                try:
                    for _ in od:
                        pass
                    list(reversed(od))
                except RuntimeError:
                    pass

        threading_helper.run_concurrently(
            [mutate, *[iterate for _ in range(8)]],
        )

    def test_shared_iterator_exhaustion_race(self):
        # gh-163208: threads exhausting a shared iterator must not crash,
        # including when there is contention on the dict's lock.
        od = OrderedDict((i, i) for i in range(50))
        iterators = [iter(od.values()) for _ in range(300)]

        def contend():
            for _ in range(1000):
                od.copy()

        def iterate():
            for it in iterators:
                for _ in it:
                    pass

        threading_helper.run_concurrently([contend] * 2 + [iterate] * 4)

    def test_shared_iterator_reduce_race(self):
        # gh-163208: __reduce__() must not hang if another thread is
        # advancing the same iterator.
        od = OrderedDict((i, i) for i in range(200))
        iterators = [iter(od.items()) for _ in range(50)]

        def iterate():
            for it in iterators:
                for _ in it:
                    pass

        def reduce():
            for it in iterators:
                for _ in range(10):
                    it.__reduce__()

        threading_helper.run_concurrently([iterate] * 2 + [reduce] * 2)


if __name__ == "__main__":
    unittest.main()
