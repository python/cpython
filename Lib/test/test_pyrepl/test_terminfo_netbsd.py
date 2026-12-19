"""Tests for reading NetBSD's terminfo database through libterminfo."""

import os
import sys
import unittest
from test.support import import_helper, os_helper

if not sys.platform.startswith("netbsd"):
    raise unittest.SkipTest("libterminfo is NetBSD's")
import_helper.import_module("ctypes")

from _pyrepl import terminfo
from _pyrepl.terminfo_netbsd import read_terminfo


def lookup(name):
    return read_terminfo(name, terminfo._STRING_NAMES)


# Written by NetBSD 11.1's tic(1) from this source:
#
#   pytest-term|pyalias|test terminal,
#       bel=^G, clear=\E[H\E[2J, cup=\E[%i%p1%d;%p2%dH, el@,
#   pytest-v3|test terminal with 32-bit numbers,
#       colors#0x1000000, clear=\E[3J,
#
# tic stores pytest-v3 twice: as "pytest-v3,v3" with 32-bit numbers, and
# as an empty "pytest-v3" for readers that know only 16-bit numbers.
NETBSD_TERMINFO_CDB = (
    b'NBCDB\n\x00\x01NetBSD terminfo\x00\xd7\x00\x00\x00\x04\x00\x00\x00'
    b'\n\x00\x00\x00\x02\x00\x00\x00\x02\x00\x00\x01\x00\x00\x00\x00\x03'
    b'\x00\x00^m\xbe\xd7\x01\x0c\x00pytest-term\x00\x08\x00pyalias\x00'
    b'\x0e\x00test terminal\x00\x00\x00\x00\x00-\x00\x04\x00\x03\x00\x02'
    b'\x00\x07\x00\x11\x00\x08\x00\x1b[H\x1b[2J\x00\x1a\x00\x11\x00\x1b[%i'
    b'%p1%d;%p2%dH\x00\x13\x00\x00\x00\x00\x00\x02\x00\x00\x00\x00\x08\x00'
    b'pyalias\x00\x03\r\x00pytest-v3,v3\x00\x00\x00"\x00test terminal with'
    b' 32-bit numbers\x00\x00\x00\x08\x00\x01\x00\x0e\x00\x00\x00\x00\x01'
    b'\x0b\x00\x01\x00\x11\x00\x05\x00\x1b[3J\x00\x00\x00\x01\n\x00pytest'
    b'-v3\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
)

PYTEST_TERM = {
    "bel": b"\x07",
    "clear": b"\x1b[H\x1b[2J",
    "cup": b"\x1b[%i%p1%d;%p2%dH",
}


class TestNetBSDTermInfo(unittest.TestCase):
    def setUp(self):
        self.tmpdir = self.enterContext(os_helper.temp_dir())
        self.env = self.enterContext(os_helper.EnvironmentVarGuard())
        for name in ("TERMINFO", "TERMINFO_DIRS"):
            self.env.unset(name)
        self.env["HOME"] = self.tmpdir

    def write_db(self, name):
        path = os.path.join(self.tmpdir, name)
        with open(path, "wb") as f:
            f.write(NETBSD_TERMINFO_CDB)
        return path

    def test_name_and_alias(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        self.assertEqual(
            lookup("pytest-term"), PYTEST_TERM
        )
        self.assertEqual(
            lookup("pyalias"), PYTEST_TERM
        )

    def test_32bit_numbers_entry(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        self.assertEqual(
            lookup("pytest-v3"),
            {"clear": b"\x1b[3J"},
        )

    def test_unknown_terminal(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        for name in ("pytest", "test terminal"):
            with self.subTest(name=name):
                with self.assertRaises(FileNotFoundError):
                    lookup(name)

    def test_database_without_suffix(self):
        self.env["TERMINFO"] = self.write_db("terminfo")
        self.assertEqual(
            lookup("pyalias"), PYTEST_TERM
        )

    def test_terminfo_dirs(self):
        path = self.write_db("terminfo.cdb")[:-4]
        self.env["TERMINFO_DIRS"] = ":".join(
            [os.path.join(self.tmpdir, "missing"), path]
        )
        self.assertEqual(
            lookup("pyalias"), PYTEST_TERM
        )

    def test_home(self):
        self.write_db(".terminfo.cdb")
        self.assertEqual(
            lookup("pyalias"), PYTEST_TERM
        )

    def test_not_a_database(self):
        path = os.path.join(self.tmpdir, "terminfo.cdb")
        with open(path, "wb") as f:
            f.write(b"\0" * 64)
        self.env["TERMINFO"] = path[:-4]
        with self.assertRaises(FileNotFoundError):
            lookup("pyalias")

    def test_system_database(self):
        # libterminfo goes on to /usr/share/misc/terminfo.cdb.
        self.assertIn("cup", lookup("xterm"))

    def test_terminfo_class(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        ti = terminfo.TermInfo("pyalias", fallback=False)
        self.assertEqual(ti.get("clear"), PYTEST_TERM["clear"])
        self.assertIsNone(ti.get("el"))

    def test_terminfo_class_rejects_bad_name(self):
        # Names the ncurses reader rejects are not passed on either:
        # a NUL would cut the C string short.
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        with self.assertRaises(ValueError):
            terminfo.TermInfo("pyalias\0x", fallback=False)


if __name__ == "__main__":
    unittest.main()
