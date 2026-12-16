"""Tests for reading NetBSD's terminfo database (a cdb(5) file)."""

import os
import sys
import unittest
from test.support import os_helper

from _pyrepl import terminfo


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


@unittest.skipIf(sys.platform == "win32", "terminfo paths are POSIX paths")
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

    def test_mi_vector_hash(self):
        # From NetBSD tests/lib/libc/stdlib/t_mi_vector_hash.c
        cases = [
            (b"", (0x9b2ec03d, 0xdb2b69ae, 0xbd49d10d)),
            (b"a", (0x9454baa3, 0xb711c708, 0x29eec818)),
            (b"abcd", (0x5f128df3, 0xf5a667a6, 0x5ae61fa5)),
            (b"abcdefghi", (0xe380defc, 0xfc35a811, 0x3a7b0a5f)),
            (b"abcdefghijkl", (0x92253599, 0x7b6ff99e, 0x0b1b3ea5)),
            (b"abcdefghijklmno", (0x06ab787d, 0xc1ad17c2, 0x11dccf31)),
            (b"hello, world", (0xd38f7f21, 0xbf6be9ab, 0x37a0e989)),
        ]
        for key, expected in cases:
            with self.subTest(key=key):
                self.assertEqual(terminfo._mi_vector_hash(key, 0), expected)

    def test_name_and_alias(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        self.assertEqual(
            terminfo._read_netbsd_terminfo("pytest-term"), PYTEST_TERM
        )
        self.assertEqual(
            terminfo._read_netbsd_terminfo("pyalias"), PYTEST_TERM
        )

    def test_32bit_numbers_entry(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        self.assertEqual(
            terminfo._read_netbsd_terminfo("pytest-v3"),
            {"clear": b"\x1b[3J"},
        )

    def test_unknown_terminal(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        for name in ("pytest", "xterm", "test terminal"):
            with self.subTest(name=name):
                with self.assertRaises(FileNotFoundError):
                    terminfo._read_netbsd_terminfo(name)

    def test_database_without_suffix(self):
        self.env["TERMINFO"] = self.write_db("terminfo")
        self.assertEqual(
            terminfo._read_netbsd_terminfo("pyalias"), PYTEST_TERM
        )

    def test_terminfo_dirs(self):
        path = self.write_db("terminfo.cdb")[:-4]
        self.env["TERMINFO_DIRS"] = ":".join(
            [os.path.join(self.tmpdir, "missing"), path]
        )
        self.assertEqual(
            terminfo._read_netbsd_terminfo("pyalias"), PYTEST_TERM
        )

    def test_home(self):
        self.write_db(".terminfo.cdb")
        self.assertEqual(
            terminfo._read_netbsd_terminfo("pyalias"), PYTEST_TERM
        )

    def test_not_a_database(self):
        path = os.path.join(self.tmpdir, "terminfo.cdb")
        with open(path, "wb") as f:
            f.write(b"\0" * 64)
        self.env["TERMINFO"] = path[:-4]
        with self.assertRaises(FileNotFoundError):
            terminfo._read_netbsd_terminfo("pyalias")

    def test_terminfo_class(self):
        self.env["TERMINFO"] = self.write_db("terminfo.cdb")[:-4]
        ti = terminfo.TermInfo("pyalias", fallback=False)
        self.assertEqual(ti.get("clear"), PYTEST_TERM["clear"])
        self.assertIsNone(ti.get("el"))


if __name__ == "__main__":
    unittest.main()
