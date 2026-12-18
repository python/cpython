import dis
import os
import sys
import unittest

import _opcode

from test.support import (
    Py_GIL_DISABLED,
    import_helper,
    requires_jit_enabled,
    requires_specialization,
)


_testinternalcapi = import_helper.import_module("_testinternalcapi")
TIER2_THRESHOLD = _testinternalcapi.TIER2_THRESHOLD


@requires_specialization
@unittest.skipIf(Py_GIL_DISABLED, "optimizer not yet supported in free-threaded builds")
@requires_jit_enabled
@unittest.skipIf(os.getenv("PYTHON_UOPS_OPTIMIZE") == "0", "Needs uop optimizer to run.")
class TestPopTopDeallocation(unittest.TestCase):

    def test_finalizer_reenters_after_executor_invalidation(self):
        should_reenter = [False]
        observed_lasti = []

        def testfunc(n):
            for _ in range(n):
                Finalizer()

        class Finalizer:
            def __del__(self):
                if should_reenter[0]:
                    should_reenter[0] = False
                    observed_lasti.append(sys._getframe(1).f_lasti)
                    _testinternalcapi.invalidate_executors(testfunc.__code__)
                    # Re-enter the function after invalidating its executor.
                    testfunc(1)

        testfunc(TIER2_THRESHOLD)

        executor = None
        for offset in range(0, len(testfunc.__code__.co_code), 2):
            try:
                executor = _opcode.get_executor(testfunc.__code__, offset)
                break
            except ValueError:
                pass

        self.assertIsNotNone(executor)
        self.assertIn(
            "_POP_TOP_SET_IP_CHECK_INVALID",
            [opname for opname, *_ in executor],
        )

        pop_top_offset = next(
            instr.offset for instr in dis.get_instructions(testfunc)
            if instr.opname == "POP_TOP"
        )
        should_reenter[0] = True
        testfunc(1)

        self.assertEqual(observed_lasti, [pop_top_offset])
        self.assertFalse(executor.is_valid())
        # The invalidated function must remain usable on the interpreter path.
        testfunc(2)
