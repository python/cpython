import unittest

from test.support import import_helper, threading_helper
from test.support.threading_helper import run_concurrently

_posixsubprocess = import_helper.import_module("_posixsubprocess")


@threading_helper.requires_working_threading()
class TestPosixSubprocess(unittest.TestCase):
    def test_fork_exec_args_race(self):
        # fork_exec() must not crash if another thread replaces the items of
        # the args list while they are being converted.
        nargs = 64
        args = [f"arg-{i}" for i in range(nargs)]

        def mutate():
            for n in range(500):
                for i in range(nargs):
                    args[i] = f"arg-{i}-{n}"

        def fork_exec():
            for _ in range(500):
                # The invalid cwd is only rejected after args has been
                # converted, so no child process is ever created.
                with self.assertRaisesRegex(TypeError, "not int"):
                    _posixsubprocess.fork_exec(
                        args, [b"unused"],
                        True, (), 0, None,
                        -1, -1, -1, -1,
                        -1, -1, -1, 3,
                        False, False, -1,
                        None, None, None, -1,
                        None)

        run_concurrently([mutate] * 2 + [fork_exec] * 4)


if __name__ == "__main__":
    unittest.main()
