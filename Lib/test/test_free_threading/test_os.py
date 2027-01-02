import errno
import os
import sysconfig
import textwrap
import unittest

from test import support
from test.support import import_helper, script_helper, threading_helper
from test.support.threading_helper import run_concurrently


NTHREADS = 10


@threading_helper.requires_working_threading()
class TestOs(unittest.TestCase):
    @unittest.skipUnless(sysconfig.get_config_var('_Py_HAVE_STRERROR_R'),
                         'need _Py_HAVE_STRERROR_R macro')
    def test_strerror(self):
        # gh-158893: os.strerror() is implemented with strerror_r() which is
        # thread safe. Well, check if it's actually the case.
        last_error = max([getattr(errno, name) for name in dir(errno)
                          if name.startswith('E')])
        test_errors = tuple(range(1, last_error + 1))
        loops = 20

        def worker():
            for _ in range(loops):
                for i in test_errors:
                    os.strerror(i)

        run_concurrently(
            worker_func=worker, nthreads=NTHREADS
        )

    @support.requires_fork()
    def test_fork_with_live_thread_keeps_freelists_enabled(self):
        # PyThreadState_Clear() must clear the deleted thread state's
        # freelists, not the current thread's freelists.  After fork() with
        # a live thread, the child removes dead thread states on the surviving
        # thread; if it clears the wrong freelists, the surviving thread's
        # freelists are permanently disabled.
        import_helper.import_module("_testinternalcapi")
        script = textwrap.dedent("""
            import os
            import threading
            import warnings

            import _testinternalcapi

            stop = threading.Event()
            ready = threading.Event()

            def worker():
                # Populate the worker's per-thread float freelist so that
                # clearing its thread state on the surviving thread exercises
                # freeing objects cached in another thread's freelist.
                floats = [float(i) for i in range(100)]
                del floats
                ready.set()
                stop.wait()

            t = threading.Thread(target=worker, daemon=True)
            t.start()
            ready.wait()

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                pid = os.fork()

            if pid == 0:
                size = _testinternalcapi.get_float_freelist_size()
                if size < 0:
                    print(f"float freelist disabled after fork: {size}",
                          flush=True)
                    os._exit(1)
                os._exit(0)

            _, status = os.waitpid(pid, 0)
            stop.set()
            t.join()
            code = os.waitstatus_to_exitcode(status)
            if code != 0:
                raise SystemExit(code)
        """)
        script_helper.assert_python_ok('-c', script)


if __name__ == "__main__":
    unittest.main()
