import sys
import textwrap
import unittest

from test.support import import_helper
from test.support import threading_helper
from test.support.script_helper import assert_python_ok
from test.support.threading_helper import run_concurrently

# Skip the test if the extension is missing
_testlimitedcapi = import_helper.import_module('_testlimitedcapi')


@threading_helper.requires_working_threading()
class TestImportCAPI(unittest.TestCase):
    def test_pyimport_addmoduleref_thread_safe(self):
        # gh-137422: Concurrent calls to PyImport_AddModuleRef with the same
        # module name must return the same module object.

        NUM_ITERS = 10
        NTHREADS = 4

        PyImport_AddModuleRef = _testlimitedcapi.PyImport_AddModuleRef
        module_name = f"test_free_threading_addmoduleref_{id(self)}"
        module_name_bytes = module_name.encode()
        sys.modules.pop(module_name, None)
        results = []

        def worker():
            module = PyImport_AddModuleRef(module_name_bytes)
            results.append(module)

        for _ in range(NUM_ITERS):
            try:
                run_concurrently(worker_func=worker, nthreads=NTHREADS)
                self.assertEqual(len(results), NTHREADS)
                reference = results[0]
                for module in results[1:]:
                    self.assertIs(module, reference)
                self.assertIn(module_name, sys.modules)
                self.assertIs(sys.modules[module_name], reference)
            finally:
                results.clear()
                sys.modules.pop(module_name, None)


class TestQSBR(unittest.TestCase):
    def test_check_signals_reports_quiescent_state(self):
        # PyErr_CheckSignals() reports a quiescent state, so the
        # thread catches up with the write sequence advanced just before it.
        _testinternalcapi = import_helper.import_module('_testinternalcapi')
        goal, seq = _testinternalcapi.qsbr_advance_and_check_signals()
        self.assertGreaterEqual(seq, goal)


@threading_helper.requires_working_threading()
class TestInterpreterStateCAPI(unittest.TestCase):
    def test_pyinterpreterstate_getdict_thread_safe(self):
        # gh-164306: Concurrent first calls to PyInterpreterState_GetDict()
        # must return the same dict. The dict is created by the first call,
        # so run the threads in a new process.
        NTHREADS = 8
        code = textwrap.dedent(f"""
            import threading
            import _testlimitedcapi

            NTHREADS = {NTHREADS}
            get_dict = _testlimitedcapi.interpreterstate_get_dict
            barrier = threading.Barrier(NTHREADS + 1)
            go = False
            results = [None] * NTHREADS

            def worker(i):
                barrier.wait()
                # Spin so that the threads make the call at the same time
                while not go:
                    pass
                results[i] = get_dict()

            threads = [threading.Thread(target=worker, args=(i,))
                       for i in range(NTHREADS)]
            for thread in threads:
                thread.start()
            barrier.wait()
            go = True
            for thread in threads:
                thread.join()
            interp_dict = get_dict()
            print(sum(d is interp_dict for d in results))
        """)
        _, out, _ = assert_python_ok('-c', code)
        self.assertEqual(int(out), NTHREADS)


if __name__ == "__main__":
    unittest.main()
