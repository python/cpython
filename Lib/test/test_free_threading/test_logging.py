import logging
import threading
import unittest

from test.support import threading_helper


@threading_helper.requires_working_threading()
class TestLoggingFreeThreading(unittest.TestCase):

    def setUp(self):
        old_disable = logging.root.manager.disable
        self.addCleanup(logging.disable, old_disable)

    def _cleanup_loggers(self, *names):
        with logging._lock:
            for name in names:
                logging.root.manager.loggerDict.pop(name, None)
            logging.root.manager._clear_cache()

    @threading_helper.reap_threads
    def test_concurrent_is_enabled_for_and_level_changes(self):
        # Verify lock-free reads of Logger._min_level in isEnabledFor() stay
        # safe and consistent while another thread invalidates caches via
        # setLevel() and Manager.disable.
        self.addCleanup(
            self._cleanup_loggers, "ft_test_parent", "ft_test_parent.child"
        )
        parent = logging.getLogger("ft_test_parent")
        parent.setLevel(logging.WARNING)
        parent.propagate = False
        parent.addHandler(logging.NullHandler())

        child = logging.getLogger("ft_test_parent.child")
        child.setLevel(logging.NOTSET)

        num_readers = 6
        done = threading.Event()

        def reader():
            while not done.is_set():
                child.debug("ignored")
                # INFO (20) toggles as parent cycles DEBUG..ERROR;
                # concurrent cache clears must still return a bool.
                res = child.isEnabledFor(logging.INFO)
                self.assertIsInstance(res, bool)
                # Parent <= ERROR (40) and disable <= DEBUG (10), so
                # CRITICAL (50) is always enabled and NOTSET (0) is not.
                self.assertTrue(child.isEnabledFor(logging.CRITICAL))
                self.assertFalse(child.isEnabledFor(logging.NOTSET))

        def writer():
            levels = (
                logging.DEBUG,
                logging.INFO,
                logging.WARNING,
                logging.ERROR,
            )
            try:
                for i in range(500):
                    parent.setLevel(levels[i % len(levels)])
                    threshold = (
                        logging.DEBUG if i % 3 == 0 else logging.NOTSET
                    )
                    if i % 2 == 0:
                        logging.disable(threshold)
                    else:
                        logging.root.manager.disable = threshold
            finally:
                done.set()

        workers = [reader] * num_readers
        workers.append(writer)
        threading_helper.run_concurrently(workers)

        # Ensure the cached threshold stays in sync after concurrent writes.
        parent.setLevel(logging.ERROR)
        logging.disable(logging.NOTSET)
        self.assertFalse(child.isEnabledFor(logging.WARNING))
        self.assertTrue(child.isEnabledFor(logging.ERROR))

        logging.root.manager.disable = logging.ERROR
        self.assertFalse(child.isEnabledFor(logging.ERROR))
        self.assertTrue(child.isEnabledFor(logging.CRITICAL))


if __name__ == "__main__":
    unittest.main()
