import os
import unittest
from test import support
from test.support import import_helper, threading_helper


# skip tests if the _ctypes extension was not built
import_helper.import_module('ctypes')


class TestModule(unittest.TestCase):
    def test_deprecated_module_attributes(self):
        import ctypes
        import _ctypes

        for mod in (ctypes, _ctypes):
            with self.subTest(mod=mod):
                support.check_deprecated_module_attributes(
                    self, mod, "__version__", remove=(3, 20),
                )

    @threading_helper.requires_working_threading()
    def test_parallel_import_in_subinterpreters(self):
        interpreters = import_helper.import_module('concurrent.interpreters')
        from concurrent.futures import ThreadPoolExecutor

        def import_ctypes(_):
            interp = interpreters.create()
            try:
                interp.exec('import ctypes')
            finally:
                interp.close()

        with ThreadPoolExecutor(16) as executor:
            list(executor.map(import_ctypes, range(1600)))


def load_tests(*args):
    return support.load_package_tests(os.path.dirname(__file__), *args)
