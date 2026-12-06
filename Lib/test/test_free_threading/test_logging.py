import logging
import threading
import unittest

from test.support import threading_helper


@threading_helper.requires_working_threading()
class TestLoggingFreeThreading(unittest.TestCase):
    def setUp(self):
        self._old_disable = logging.root.manager.disable
        self.addCleanup(logging.disable, self._old_disable)

    @threading_helper.reap_threads
    def test_concurrent_is_enabled_for_and_level_changes(self):
        parent = logging.getLogger("ft_test_parent")
        child = logging.getLogger("ft_test_parent.child")
        parent.setLevel(logging.WARNING)
        child.setLevel(logging.NOTSET)

        num_readers = 6
        barrier = threading.Barrier(num_readers + 1)
        stop = threading.Event()
        errors = []

        def reader():
            barrier.wait()
            try:
                for _ in range(5000):
                    child.debug("ignored")
                    res = child.isEnabledFor(logging.INFO)
                    self.assertIsInstance(res, bool)
                    self.assertTrue(child.isEnabledFor(logging.CRITICAL))
            except Exception as exc:
                errors.append(exc)
            finally:
                stop.set()

        def mutator():
            barrier.wait()
            try:
                levels = (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR)
                i = 0
                while not stop.is_set():
                    lvl = levels[i % len(levels)]
                    parent.setLevel(lvl)
                    if i % 2 == 0:
                        logging.disable(logging.DEBUG if i % 3 == 0 else logging.NOTSET)
                    else:
                        logging.root.manager.disable = (
                            logging.DEBUG if i % 3 == 0 else logging.NOTSET
                        )
                    i += 1
            except Exception as exc:
                errors.append(exc)
            finally:
                logging.disable(logging.NOTSET)

        threads = [
            *(threading.Thread(target=reader) for _ in range(num_readers)),
            threading.Thread(target=mutator),
        ]
        with threading_helper.start_threads(threads):
            pass

        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
