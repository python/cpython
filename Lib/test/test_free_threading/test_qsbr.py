import threading
import unittest

from test.support import import_helper, threading_helper


class TestSequenceScanQuiescence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capi = import_helper.import_module('_testinternalcapi')

    def check_scan(self, operation, values, expected):
        for sequence_type in (list, tuple):
            with self.subTest(sequence_type=sequence_type.__name__):
                sequence = sequence_type(values)
                progressed, result = self.capi.qsbr_sequence_scan(
                    sequence, operation)
                self.assertEqual(result, expected)
                self.assertTrue(progressed)

    def test_contains(self):
        self.check_scan('contains', [1] * 4096 + [False], True)

    def test_index(self):
        # The native helper starts at one, requiring an in-loop report rather
        # than relying on the checkpoint at index zero.
        self.check_scan('index', [1] * 4096 + [False], 4096)

    def test_count(self):
        self.check_scan('count', [1] * 4096 + [False], 1)

    def test_count_identity(self):
        self.check_scan('count', [False] * 4097, 4097)


class Holder:
    pass


def make_shared(func, *args):
    t = threading.Thread(target=func, args=args)
    t.start()
    t.join()


@threading_helper.requires_working_threading()
class TestDelayedFreeReentrancy(unittest.TestCase):
    ROUNDS = 1000

    def queue_finalizers(self, callback, count=ROUNDS):
        class Finalizer:
            def __del__(self):
                callback()

        holders = [Holder() for _ in range(count)]
        for h in holders:
            h.__dict__ = {"f": Finalizer()}
        return holders

    def test_dict_resize(self):
        d = {}
        make_shared(d.get, 0)
        holders = self.queue_finalizers(lambda: d.__setitem__(object(), 0),
                                        count=100)
        for h in holders:
            h.__dict__ = {}
        for _ in range(self.ROUNDS):
            for k in list(d):
                del d[k]
            for i in range(6):
                d[i] = i
            self.assertEqual(len(d), sum(1 for _ in d))

    def test_list_resize(self):
        L = []
        make_shared(L.append, 0)
        holders = self.queue_finalizers(L.clear)
        for n, h in enumerate(holders):
            h.__dict__ = {}
            if n % 2:
                h.__dict__ = {}
            L.clear()
            for i in range(9):
                L.insert(len(L), i)
            self.assertEqual(len(L), len(list(L)))

    def test_type_cache_invalidation(self):
        class C:
            x = None

        holders = self.queue_finalizers(lambda: C.x)
        for h in holders:
            h.__dict__ = {}
            C.x
            new = object()
            C.x = new
            self.assertIs(C.x, new)


if __name__ == "__main__":
    unittest.main()
