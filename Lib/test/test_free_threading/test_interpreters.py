import textwrap
import unittest

from test import support
from test.support import import_helper, script_helper, threading_helper


# Make sure _testinternalcapi is available before running the test.
import_helper.import_module('_testinternalcapi')


class InterpreterTeardownTests(unittest.TestCase):
    def test_destroy_subinterpreter_does_not_abort(self):
        # gh-153176: destroy_interpreter(basic=True) used to call
        # PyThreadState_Clear() on a non-current thread state, which on a
        # free-threaded debug build reclaimed mimalloc pages into a heap not
        # owned by the current thread and aborted the process.  Run the
        # reproduction in a subprocess so that a regression surfaces as a
        # non-zero exit / SIGABRT instead of killing the test runner.
        script = textwrap.dedent("""
            import _testinternalcapi

            interpid = _testinternalcapi.create_interpreter()
            _testinternalcapi.destroy_interpreter(interpid, basic=True)
        """)
        script_helper.assert_python_ok('-c', script)

    @support.requires_resource('cpu')
    def test_destroy_subinterpreter_with_abandoned_pages_does_not_abort(self):
        # gh-159462: Py_EndInterpreter() clears a non-current thread state.
        script = textwrap.dedent("""
            import _testinternalcapi

            interpid = _testinternalcapi.create_interpreter()
            _testinternalcapi.exec_interpreter(
                interpid, "objs = [[i] for i in range(400_000)]; del objs")
            _testinternalcapi.destroy_interpreter(interpid, basic=True)
        """)
        script_helper.assert_python_ok('-c', script)


class CrossInterpreterDataTests(unittest.TestCase):
    @threading_helper.requires_working_threading()
    def test_racing_type_registration(self):
        # gh-149816: Looking up a type in the interpreter's registry of
        # shareable types raced with other threads updating the registry.
        script = textwrap.dedent("""
            import _interpreters
            import importlib.util
            from concurrent import interpreters
            from test.support.threading_helper import run_concurrently

            queue = interpreters.create_queue()
            spec = importlib.util.find_spec('_interpqueues')

            def register():
                # Use a separate copy of the module, so that the registry is
                # the only state shared between the threads.
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)

                class Queue:
                    pass

                class QueueEmpty(module.QueueError):
                    pass

                class QueueFull(module.QueueError):
                    pass

                for _ in range(10_000):
                    # Unregister the previous type and register the new one.
                    module._register_heap_types(Queue, QueueEmpty, QueueFull)

            def lookup():
                for _ in range(10_000):
                    assert _interpreters.is_shareable(queue)

            run_concurrently([register] * 4 + [lookup] * 4)
        """)
        script_helper.assert_python_ok('-c', script)


if __name__ == "__main__":
    unittest.main()
