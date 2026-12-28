"""Test C API thread safety annotations with the docs build dependencies."""

# ruff: noqa: PT027  (pytest is not a docs dependency)

import tempfile
import unittest
from pathlib import Path

from sphinx.errors import ExtensionError
from sphinx.testing.util import SphinxTestApp


class ThreadSafetyTests(unittest.TestCase):
    def setUp(self):
        self.src = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.src / "conf.py").touch()
        (self.src / "refcounts.dat").touch()
        (self.src / "stable_abi.dat").touch()
        (self.src / "index.rst").write_text(
            ".. c:function:: int PyFirst(void)\n"
            "                int PySecond(void)\n\n"
            ".. c:var:: int PyVariable\n",
            encoding="utf-8",
        )

    def build(self, data=None, *, parallel=1):
        if data is not None:
            (self.src / "threadsafety.dat").write_text(data, encoding="utf-8")
        app = SphinxTestApp(
            srcdir=self.src,
            buildername="dummy",
            confoverrides={
                "extensions": ["c_annotations"],
                "refcount_file": "refcounts.dat",
                "stable_abi_file": "stable_abi.dat",
                "threadsafety_file": "threadsafety.dat",
            },
            parallel=parallel,
            exception_on_warning=True,
        )
        try:
            app.build(filenames=[self.src / "index.rst"])
        finally:
            app.cleanup()

    def test_duplicate(self):
        with self.assertRaisesRegex(ExtensionError, "Duplicate.*PyFirst"):
            self.build("PyFirst:atomic\n PyFirst : shared\n")

    def test_unused(self):
        with self.assertRaisesRegex(
            ExtensionError, "PyMissing, PySecond, PyVariable"
        ):
            self.build(
                "PyVariable:atomic\nPySecond:shared\nPyMissing:atomic\n"
            )

    def test_incremental_build(self):
        macro = self.src / "macro.rst"
        macro.write_text(
            ":orphan:\n\n.. c:macro:: Py_MACRO(obj)\n", encoding="utf-8"
        )
        self.build("PyFirst:atomic\n", parallel=2)
        self.build("PyFirst:atomic\nPy_MACRO:shared\n")
        macro.unlink()
        with self.assertRaisesRegex(ExtensionError, "unused.*Py_MACRO"):
            self.build()
