import logging
import threading
import unittest

from test.support import threading_helper


@threading_helper.requires_working_threading()
class TestLoggingFreeThreading(unittest.TestCase):
    @threading_helper.reap_threads
    def test_concurrent_is_enabled_for_and_level_changes(self):
        root = logging.RootLogger(logging.WARNING)
        manager = logging.Manager(root)
        root.manager = manager

        parent = manager.getLogger("ft_test_parent")
        child = manager.getLogger("ft_test_parent.child")
        parent.setLevel(logging.WARNING)
        child.setLevel(logging.NOTSET)

        num_readers = 6
        stop = threading.Event()

        def reader():
            try:
                for _ in range(5000):
                    child.debug("ignored")
                    res = child.isEnabledFor(logging.INFO)
                    self.assertIsInstance(res, bool)
                    self.assertTrue(child.isEnabledFor(logging.CRITICAL))
            finally:
                stop.set()

        def mutator():
            levels = (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR)
            i = 0
            while not stop.is_set():
                parent.setLevel(levels[i % len(levels)])
                manager.disable = logging.DEBUG if i % 3 == 0 else logging.NOTSET
                i += 1

        threading_helper.run_concurrently([*[reader] * num_readers, mutator])


if __name__ == "__main__":
    unittest.main()
