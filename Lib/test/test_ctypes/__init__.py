import os
import unittest
from test import support
from test.support import import_helper, threading_helper


# skip tests if the _ctypes extension was not built
import_helper.import_module('ctypes')


class TestModule(unittest.TestCase):
    def test_deprecated__version__(self):
        import ctypes
        import _ctypes

        for mod in (ctypes, _ctypes):
            with self.subTest(mod=mod):
                with self.assertWarnsRegex(
                    DeprecationWarning,
                    "'__version__' is deprecated and slated for removal in Python 3.20",
                ) as cm:
                    getattr(mod, "__version__")
                self.assertEqual(cm.filename, __file__)

    @support.skip_if_sanitizer("too slow with ThreadSanitizer", thread=True)
    @threading_helper.requires_working_threading()
    def test_parallel_import_in_subinterpreters(self):
        interpreters = import_helper.import_module('concurrent.interpreters')
        from concurrent.futures import ThreadPoolExecutor

        for _ in range(20):
            interps = []
            try:
                for _ in range(16):
                    interps.append(interpreters.create())
                with ThreadPoolExecutor(16) as executor:
                    list(executor.map(lambda interp: interp.exec('import ctypes'),
                                      interps))
            finally:
                for interp in interps:
                    interp.close()


def load_tests(*args):
    return support.load_package_tests(os.path.dirname(__file__), *args)
