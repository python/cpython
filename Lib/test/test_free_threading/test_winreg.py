import unittest

from test.support import import_helper, threading_helper
from test.support.threading_helper import run_concurrently

winreg = import_helper.import_module("winreg")


@threading_helper.requires_working_threading()
class WinregTests(unittest.TestCase):
    def test_set_multi_sz_from_mutated_list(self):
        values = []

        def mutate():
            for i in range(20_000):
                values[:] = [f"{i}-{j}" for j in range(20)]
                values.clear()

        def set_value():
            for _ in range(20_000):
                # The null handle is rejected after the list is converted.
                with self.assertRaises(OSError):
                    winreg.SetValueEx(0, "", 0, winreg.REG_MULTI_SZ, values)

        run_concurrently([mutate, set_value, set_value])


if __name__ == "__main__":
    unittest.main()
