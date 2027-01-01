import array
import contextlib
import errno
import importlib.util
import io
import itertools
import os
import posixpath
import stat
import struct
import subprocess
import sys
import time
import unittest
import unittest.mock as mock
import warnings
import zipfile


from tempfile import TemporaryFile
from random import randint, random, randbytes

from test import archiver_tests
from test.support import script_helper
from test.support import (
    findfile, requires_zlib, requires_bz2, requires_lzma,
    requires_zstd, captured_stdout, captured_stderr, requires_subprocess,
    cpython_only, gc_collect, catch_unraisable_exception
)
from test.support.os_helper import (
    TESTFN, unlink, rmtree, temp_dir, temp_cwd, fd_count, FakePath,
    with_source_date_epoch, without_source_date_epoch,
)
from test.support.import_helper import ensure_lazy_imports
from test.support.warnings_helper import (
    check_no_resource_warning, ignore_warnings,
)


TESTFN2 = TESTFN + "2"
TESTFNDIR = TESTFN + "d"
FIXEDTEST_SIZE = 1000
DATAFILES_DIR = 'zipfile_datafiles'

SMALL_TEST_DATA = [('_ziptest1', '1q2w3e4r5t'),
                   ('ziptest2dir/_ziptest2', 'qawsedrftg'),
                   ('ziptest2dir/ziptest3dir/_ziptest3', 'azsxdcfvgb'),
                   ('ziptest2dir/ziptest3dir/ziptest4dir/_ziptest3', '6y7u8i9o0p')]

def get_files(test):
    yield TESTFN2
    with TemporaryFile() as f:
        yield f
        test.assertFalse(f.closed)
    with io.BytesIO() as f:
        yield f
        test.assertFalse(f.closed)


@contextlib.contextmanager
def save_restore_sys_path():
    old_path = sys.path.copy()
    try:
        yield
    finally:
        sys.path[:] = old_path


class LazyImportTest(unittest.TestCase):
    @cpython_only
    def test_lazy_import(self):
        ensure_lazy_imports("zipfile", {"typing"})


class AbstractTestsWithSourceFile:
    @classmethod
    def setUpClass(cls):
        cls.line_gen = [bytes("Zipfile test line %d. random float: %f\n" %
                              (i, random()), "ascii")
                        for i in range(FIXEDTEST_SIZE)]
        cls.data = b''.join(cls.line_gen)

    def setUp(self):
        # Make a source file with some lines
        with open(TESTFN, "wb") as fp:
            fp.write(self.data)

    def make_test_archive(self, f, compression, compresslevel=None):
        kwargs = {'compression': compression, 'compresslevel': compresslevel}
        # Create the ZIP archive
        with zipfile.ZipFile(f, "w", **kwargs) as zipfp:
            zipfp.write(TESTFN, "another.name")
            zipfp.write(TESTFN, TESTFN)
            zipfp.writestr("strfile", self.data)
            with zipfp.open('written-open-w', mode='w') as f:
                for line in self.line_gen:
                    f.write(line)

    def zip_test(self, f, compression, compresslevel=None):
        self.make_test_archive(f, compression, compresslevel)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r", compression) as zipfp:
            self.assertEqual(zipfp.read(TESTFN), self.data)
            self.assertEqual(zipfp.read("another.name"), self.data)
            self.assertEqual(zipfp.read("strfile"), self.data)

            # Print the ZIP directory
            fp = io.StringIO()
            zipfp.printdir(file=fp)
            directory = fp.getvalue()
            lines = directory.splitlines()
            self.assertEqual(len(lines), 5) # Number of files + header

            self.assertIn('File Name', lines[0])
            self.assertIn('Modified', lines[0])
            self.assertIn('Size', lines[0])

            fn, date, time_, size = lines[1].split()
            self.assertEqual(fn, 'another.name')
            self.assertTrue(time.strptime(date, '%Y-%m-%d'))
            self.assertTrue(time.strptime(time_, '%H:%M:%S'))
            self.assertEqual(size, str(len(self.data)))

            # Check the namelist
            names = zipfp.namelist()
            self.assertEqual(len(names), 4)
            self.assertIn(TESTFN, names)
            self.assertIn("another.name", names)
            self.assertIn("strfile", names)
            self.assertIn("written-open-w", names)

            # Check infolist
            infos = zipfp.infolist()
            names = [i.filename for i in infos]
            self.assertEqual(len(names), 4)
            self.assertIn(TESTFN, names)
            self.assertIn("another.name", names)
            self.assertIn("strfile", names)
            self.assertIn("written-open-w", names)
            for i in infos:
                self.assertEqual(i.file_size, len(self.data))

            # check getinfo
            for nm in (TESTFN, "another.name", "strfile", "written-open-w"):
                info = zipfp.getinfo(nm)
                self.assertEqual(info.filename, nm)
                self.assertEqual(info.file_size, len(self.data))

            # Check that testzip thinks the archive is ok
            # (it returns None if all contents could be read properly)
            self.assertIsNone(zipfp.testzip())

    def test_basic(self):
        for f in get_files(self):
            self.zip_test(f, self.compression)

    def zip_open_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r", compression) as zipfp:
            zipdata1 = []
            with zipfp.open(TESTFN) as zipopen1:
                while True:
                    read_data = zipopen1.read(256)
                    if not read_data:
                        break
                    zipdata1.append(read_data)

            zipdata2 = []
            with zipfp.open("another.name") as zipopen2:
                while True:
                    read_data = zipopen2.read(256)
                    if not read_data:
                        break
                    zipdata2.append(read_data)

            self.assertEqual(b''.join(zipdata1), self.data)
            self.assertEqual(b''.join(zipdata2), self.data)

    def test_open(self):
        for f in get_files(self):
            self.zip_open_test(f, self.compression)

    def test_open_with_pathlike(self):
        path = FakePath(TESTFN2)
        self.zip_open_test(path, self.compression)
        with zipfile.ZipFile(path, "r", self.compression) as zipfp:
            self.assertIsInstance(zipfp.filename, str)

    def zip_random_open_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r", compression) as zipfp:
            zipdata1 = []
            with zipfp.open(TESTFN) as zipopen1:
                while True:
                    read_data = zipopen1.read(randint(1, 1024))
                    if not read_data:
                        break
                    zipdata1.append(read_data)

            self.assertEqual(b''.join(zipdata1), self.data)

    def test_random_open(self):
        for f in get_files(self):
            self.zip_random_open_test(f, self.compression)

    def zip_read1_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r") as zipfp, \
             zipfp.open(TESTFN) as zipopen:
            zipdata = []
            while True:
                read_data = zipopen.read1(-1)
                if not read_data:
                    break
                zipdata.append(read_data)

        self.assertEqual(b''.join(zipdata), self.data)

    def test_read1(self):
        for f in get_files(self):
            self.zip_read1_test(f, self.compression)

    def zip_read1_10_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r") as zipfp, \
             zipfp.open(TESTFN) as zipopen:
            zipdata = []
            while True:
                read_data = zipopen.read1(10)
                self.assertLessEqual(len(read_data), 10)
                if not read_data:
                    break
                zipdata.append(read_data)

        self.assertEqual(b''.join(zipdata), self.data)

    def test_read1_10(self):
        for f in get_files(self):
            self.zip_read1_10_test(f, self.compression)

    def zip_readline_read_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r") as zipfp, \
             zipfp.open(TESTFN) as zipopen:
            data = b''
            while True:
                read = zipopen.readline()
                if not read:
                    break
                data += read

                read = zipopen.read(100)
                if not read:
                    break
                data += read

        self.assertEqual(data, self.data)

    def test_readline_read(self):
        # Issue #7610: calls to readline() interleaved with calls to read().
        for f in get_files(self):
            self.zip_readline_read_test(f, self.compression)

    def zip_readline_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r") as zipfp:
            with zipfp.open(TESTFN) as zipopen:
                for line in self.line_gen:
                    linedata = zipopen.readline()
                    self.assertEqual(linedata, line)

    def test_readline(self):
        for f in get_files(self):
            self.zip_readline_test(f, self.compression)

    def zip_readlines_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r") as zipfp:
            with zipfp.open(TESTFN) as zipopen:
                ziplines = zipopen.readlines()
            for line, zipline in zip(self.line_gen, ziplines):
                self.assertEqual(zipline, line)

    def test_readlines(self):
        for f in get_files(self):
            self.zip_readlines_test(f, self.compression)

    def zip_iterlines_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r") as zipfp:
            with zipfp.open(TESTFN) as zipopen:
                for line, zipline in zip(self.line_gen, zipopen):
                    self.assertEqual(zipline, line)

    def test_iterlines(self):
        for f in get_files(self):
            self.zip_iterlines_test(f, self.compression)

    def test_low_compression(self):
        """Check for cases where compressed data is larger than original."""
        # Create the ZIP archive
        with zipfile.ZipFile(TESTFN2, "w", self.compression) as zipfp:
            zipfp.writestr("strfile", '12')

        # Get an open object for strfile
        with zipfile.ZipFile(TESTFN2, "r", self.compression) as zipfp:
            with zipfp.open("strfile") as openobj:
                self.assertEqual(openobj.read(1), b'1')
                self.assertEqual(openobj.read(1), b'2')

    def test_writestr_compression(self):
        with zipfile.ZipFile(TESTFN2, "w") as zipfp:
            zipfp.writestr("b.txt", "hello world", compress_type=self.compression)
            info = zipfp.getinfo('b.txt')
            self.assertEqual(info.compress_type, self.compression)

    def test_writestr_compresslevel(self):
        with zipfile.ZipFile(TESTFN2, "w", compresslevel=1) as zipfp:
            zipfp.writestr("a.txt", "hello world", compress_type=self.compression)
            zipfp.writestr("b.txt", "hello world", compress_type=self.compression,
                           compresslevel=2)

            # Compression level follows the constructor.
            a_info = zipfp.getinfo('a.txt')
            self.assertEqual(a_info.compress_type, self.compression)
            self.assertEqual(a_info.compress_level, 1)

            # Compression level is overridden.
            b_info = zipfp.getinfo('b.txt')
            self.assertEqual(b_info.compress_type, self.compression)
            self.assertEqual(b_info._compresslevel, 2)

    def test_read_return_size(self):
        # Issue #9837: ZipExtFile.read() shouldn't return more bytes
        # than requested.
        for test_size in (1, 4095, 4096, 4097, 16384):
            file_size = test_size + 1
            junk = randbytes(file_size)
            with zipfile.ZipFile(io.BytesIO(), "w", self.compression) as zipf:
                zipf.writestr('foo', junk)
                with zipf.open('foo', 'r') as fp:
                    buf = fp.read(test_size)
                    self.assertEqual(len(buf), test_size)

    def test_truncated_zipfile(self):
        fp = io.BytesIO()
        with zipfile.ZipFile(fp, mode='w') as zipf:
            zipf.writestr('strfile', self.data, compress_type=self.compression)
            end_offset = fp.tell()
        zipfiledata = fp.getvalue()

        fp = io.BytesIO(zipfiledata)
        with zipfile.ZipFile(fp) as zipf:
            with zipf.open('strfile') as zipopen:
                fp.truncate(end_offset - 20)
                with self.assertRaises(EOFError):
                    zipopen.read()

        fp = io.BytesIO(zipfiledata)
        with zipfile.ZipFile(fp) as zipf:
            with zipf.open('strfile') as zipopen:
                fp.truncate(end_offset - 20)
                with self.assertRaises(EOFError):
                    while zipopen.read(100):
                        pass

        fp = io.BytesIO(zipfiledata)
        with zipfile.ZipFile(fp) as zipf:
            with zipf.open('strfile') as zipopen:
                fp.truncate(end_offset - 20)
                with self.assertRaises(EOFError):
                    while zipopen.read1(100):
                        pass

    def test_repr(self):
        fname = 'file.name'
        for f in get_files(self):
            with zipfile.ZipFile(f, 'w', self.compression) as zipfp:
                zipfp.write(TESTFN, fname)
                r = repr(zipfp)
                self.assertIn("mode='w'", r)

            with zipfile.ZipFile(f, 'r') as zipfp:
                r = repr(zipfp)
                if isinstance(f, str):
                    self.assertIn('filename=%r' % f, r)
                else:
                    self.assertIn('file=%r' % f, r)
                self.assertIn("mode='r'", r)
                r = repr(zipfp.getinfo(fname))
                self.assertIn('filename=%r' % fname, r)
                self.assertIn('filemode=', r)
                self.assertIn('file_size=', r)
                if self.compression != zipfile.ZIP_STORED:
                    self.assertIn('compress_type=', r)
                    self.assertIn('compress_size=', r)
                with zipfp.open(fname) as zipopen:
                    r = repr(zipopen)
                    self.assertIn('name=%r' % fname, r)
                    if self.compression != zipfile.ZIP_STORED:
                        self.assertIn('compress_type=', r)
                self.assertIn('[closed]', repr(zipopen))
            self.assertIn('[closed]', repr(zipfp))

    def test_compresslevel_basic(self):
        for f in get_files(self):
            self.zip_test(f, self.compression, compresslevel=9)

    def test_per_file_compresslevel(self):
        """Check that files within a Zip archive can have different
        compression levels."""
        with zipfile.ZipFile(TESTFN2, "w", compresslevel=1) as zipfp:
            zipfp.write(TESTFN, 'compress_1')
            zipfp.write(TESTFN, 'compress_9', compresslevel=9)
            one_info = zipfp.getinfo('compress_1')
            nine_info = zipfp.getinfo('compress_9')
            self.assertEqual(one_info._compresslevel, 1)
            self.assertEqual(nine_info.compress_level, 9)

    def test_writing_errors(self):
        class BrokenFile(io.BytesIO):
            def write(self, data):
                nonlocal count
                if count is not None:
                    if count == stop:
                        raise OSError
                    count += 1
                super().write(data)

        stop = 0
        while True:
            testfile = BrokenFile()
            count = None
            with zipfile.ZipFile(testfile, 'w', self.compression) as zipfp:
                with zipfp.open('file1', 'w') as f:
                    f.write(b'data1')
                count = 0
                try:
                    with zipfp.open('file2', 'w') as f:
                        f.write(b'data2')
                except OSError:
                    stop += 1
                else:
                    break
                finally:
                    count = None
            with zipfile.ZipFile(io.BytesIO(testfile.getvalue())) as zipfp:
                self.assertEqual(zipfp.namelist(), ['file1'])
                self.assertEqual(zipfp.read('file1'), b'data1')

        with zipfile.ZipFile(io.BytesIO(testfile.getvalue())) as zipfp:
            self.assertEqual(zipfp.namelist(), ['file1', 'file2'])
            self.assertEqual(zipfp.read('file1'), b'data1')
            self.assertEqual(zipfp.read('file2'), b'data2')

    def test_zipextfile_attrs(self):
        fname = "somefile.txt"
        with zipfile.ZipFile(TESTFN2, mode="w") as zipfp:
            zipfp.writestr(fname, "bogus")

        with zipfile.ZipFile(TESTFN2, mode="r") as zipfp:
            with zipfp.open(fname) as fid:
                self.assertEqual(fid.name, fname)
                self.assertRaises(io.UnsupportedOperation, fid.fileno)
                self.assertEqual(fid.mode, 'rb')
                self.assertIs(fid.readable(), True)
                self.assertIs(fid.writable(), False)
                self.assertIs(fid.seekable(), True)
                self.assertIs(fid.closed, False)
            self.assertIs(fid.closed, True)
            self.assertEqual(fid.name, fname)
            self.assertEqual(fid.mode, 'rb')
            self.assertRaises(io.UnsupportedOperation, fid.fileno)
            self.assertRaises(ValueError, fid.readable)
            self.assertIs(fid.writable(), False)
            self.assertRaises(ValueError, fid.seekable)

    def tearDown(self):
        unlink(TESTFN)
        unlink(TESTFN2)


class StoredTestsWithSourceFile(AbstractTestsWithSourceFile,
                                unittest.TestCase):
    compression = zipfile.ZIP_STORED
    test_low_compression = None

    def zip_test_writestr_permissions(self, f, compression):
        # Make sure that writestr and open(... mode='w') create files with
        # mode 0600, when they are passed a name rather than a ZipInfo
        # instance.

        self.make_test_archive(f, compression)
        with zipfile.ZipFile(f, "r") as zipfp:
            zinfo = zipfp.getinfo('strfile')
            self.assertEqual(zinfo.external_attr, 0o100600 << 16)

            zinfo2 = zipfp.getinfo('written-open-w')
            self.assertEqual(zinfo2.external_attr, 0o600 << 16)

    def test_writestr_permissions(self):
        for f in get_files(self):
            self.zip_test_writestr_permissions(f, zipfile.ZIP_STORED)

    def test_absolute_arcnames(self):
        with zipfile.ZipFile(TESTFN2, "w", zipfile.ZIP_STORED) as zipfp:
            zipfp.write(TESTFN, "/absolute")

        with zipfile.ZipFile(TESTFN2, "r", zipfile.ZIP_STORED) as zipfp:
            self.assertEqual(zipfp.namelist(), ["absolute"])

    def test_append_to_zip_file(self):
        """Test appending to an existing zipfile."""
        with zipfile.ZipFile(TESTFN2, "w", zipfile.ZIP_STORED) as zipfp:
            zipfp.write(TESTFN, TESTFN)

        with zipfile.ZipFile(TESTFN2, "a", zipfile.ZIP_STORED) as zipfp:
            zipfp.writestr("strfile", self.data)
            self.assertEqual(zipfp.namelist(), [TESTFN, "strfile"])

    def test_append_to_non_zip_file(self):
        """Test appending to an existing file that is not a zipfile."""
        # NOTE: this test fails if len(d) < 22 because of the first
        # line "fpin.seek(-22, 2)" in _EndRecData
        data = b'I am not a ZipFile!'*10
        with open(TESTFN2, 'wb') as f:
            f.write(data)

        with zipfile.ZipFile(TESTFN2, "a", zipfile.ZIP_STORED) as zipfp:
            zipfp.write(TESTFN, TESTFN)

        with open(TESTFN2, 'rb') as f:
            f.seek(len(data))
            with zipfile.ZipFile(f, "r") as zipfp:
                self.assertEqual(zipfp.namelist(), [TESTFN])
                self.assertEqual(zipfp.read(TESTFN), self.data)
        with open(TESTFN2, 'rb') as f:
            self.assertEqual(f.read(len(data)), data)
            zipfiledata = f.read()
        with io.BytesIO(zipfiledata) as bio, zipfile.ZipFile(bio) as zipfp:
            self.assertEqual(zipfp.namelist(), [TESTFN])
            self.assertEqual(zipfp.read(TESTFN), self.data)

    def test_read_concatenated_zip_file(self):
        with io.BytesIO() as bio:
            with zipfile.ZipFile(bio, 'w', zipfile.ZIP_STORED) as zipfp:
                zipfp.write(TESTFN, TESTFN)
            zipfiledata = bio.getvalue()
        data = b'I am not a ZipFile!'*10
        with open(TESTFN2, 'wb') as f:
            f.write(data)
            f.write(zipfiledata)

        with zipfile.ZipFile(TESTFN2) as zipfp:
            self.assertEqual(zipfp.namelist(), [TESTFN])
            self.assertEqual(zipfp.read(TESTFN), self.data)

    def test_append_to_concatenated_zip_file(self):
        with io.BytesIO() as bio:
            with zipfile.ZipFile(bio, 'w', zipfile.ZIP_STORED) as zipfp:
                zipfp.write(TESTFN, TESTFN)
            zipfiledata = bio.getvalue()
        data = b'I am not a ZipFile!'*1000000
        with open(TESTFN2, 'wb') as f:
            f.write(data)
            f.write(zipfiledata)

        with zipfile.ZipFile(TESTFN2, 'a') as zipfp:
            self.assertEqual(zipfp.namelist(), [TESTFN])
            zipfp.writestr('strfile', self.data)

        with open(TESTFN2, 'rb') as f:
            self.assertEqual(f.read(len(data)), data)
            zipfiledata = f.read()
        with io.BytesIO(zipfiledata) as bio, zipfile.ZipFile(bio) as zipfp:
            self.assertEqual(zipfp.namelist(), [TESTFN, 'strfile'])
            self.assertEqual(zipfp.read(TESTFN), self.data)
            self.assertEqual(zipfp.read('strfile'), self.data)

    def test_ignores_newline_at_end(self):
        with zipfile.ZipFile(TESTFN2, "w", zipfile.ZIP_STORED) as zipfp:
            zipfp.write(TESTFN, TESTFN)
        with open(TESTFN2, 'a', encoding='utf-8') as f:
            f.write("\r\n\00\00\00")
        with zipfile.ZipFile(TESTFN2, "r") as zipfp:
            self.assertIsInstance(zipfp, zipfile.ZipFile)

    def test_ignores_stuff_appended_past_comments(self):
        with zipfile.ZipFile(TESTFN2, "w", zipfile.ZIP_STORED) as zipfp:
            zipfp.comment = b"this is a comment"
            zipfp.write(TESTFN, TESTFN)
        with open(TESTFN2, 'a', encoding='utf-8') as f:
            f.write("abcdef\r\n")
        with zipfile.ZipFile(TESTFN2, "r") as zipfp:
            self.assertIsInstance(zipfp, zipfile.ZipFile)
            self.assertEqual(zipfp.comment, b"this is a comment")

    def test_write_default_name(self):
        """Check that calling ZipFile.write without arcname specified
        produces the expected result."""
        with zipfile.ZipFile(TESTFN2, "w") as zipfp:
            zipfp.write(TESTFN)
            with open(TESTFN, "rb") as f:
                self.assertEqual(zipfp.read(TESTFN), f.read())

    def test_io_on_closed_zipextfile(self):
        fname = "somefile.txt"
        with zipfile.ZipFile(TESTFN2, mode="w", compression=self.compression) as zipfp:
            zipfp.writestr(fname, "bogus")

        with zipfile.ZipFile(TESTFN2, mode="r") as zipfp:
            with zipfp.open(fname) as fid:
                fid.close()
                self.assertIs(fid.closed, True)
                self.assertRaises(ValueError, fid.read)
                self.assertRaises(ValueError, fid.seek, 0)
                self.assertRaises(ValueError, fid.tell)

    def test_write_to_readonly(self):
        """Check that trying to call write() on a readonly ZipFile object
        raises a ValueError."""
        with zipfile.ZipFile(TESTFN2, mode="w") as zipfp:
            zipfp.writestr("somefile.txt", "bogus")

        with zipfile.ZipFile(TESTFN2, mode="r") as zipfp:
            self.assertRaises(ValueError, zipfp.write, TESTFN)

        with zipfile.ZipFile(TESTFN2, mode="r") as zipfp:
            with self.assertRaises(ValueError):
                zipfp.open(TESTFN, mode='w')

    def test_add_file_before_1980(self):
        # Set atime and mtime to 1970-01-01
        try:
            os.utime(TESTFN, (0, 0))
        except OSError:
            # For example FAT on Windows.
            self.skipTest('Host fs cannot set timestamp to required value.')
        if os.stat(TESTFN).st_mtime != 0:
            # For example FAT on Linux.
            self.skipTest('Host fs cannot set timestamp to required value.')
        with zipfile.ZipFile(TESTFN2, "w") as zipfp:
            self.assertRaises(ValueError, zipfp.write, TESTFN)

        with zipfile.ZipFile(TESTFN2, "w", strict_timestamps=False) as zipfp:
            zipfp.write(TESTFN)
            zinfo = zipfp.getinfo(TESTFN)
            self.assertEqual(zinfo.date_time, (1980, 1, 1, 0, 0, 0))

    def test_add_file_after_2107(self):
        # Set atime and mtime to 2108-12-30
        ts = 4386268800
        try:
            time.localtime(ts)
        except OverflowError:
            self.skipTest(f'time.localtime({ts}) raises OverflowError')
        try:
            os.utime(TESTFN, (ts, ts))
        except OverflowError:
            self.skipTest('Host fs cannot set timestamp to required value.')
        except OSError as exc:
            # Some file systems (e.g. UFS and ZFS on illumos) do not
            # support timestamps that do not fit in 32 bits.
            # FAT on Windows does not support timestamps after 2107.
            if exc.errno not in (errno.EOVERFLOW, errno.EINVAL):
                raise
            self.skipTest('Host fs cannot set timestamp to required value.')

        mtime_ns = os.stat(TESTFN).st_mtime_ns
        if mtime_ns != (4386268800 * 10**9):
            # XFS filesystem is limited to 32-bit timestamp, but the syscall
            # didn't fail. Moreover, there is a VFS bug which returns
            # a cached timestamp which is different than the value on disk.
            #
            # Test st_mtime_ns rather than st_mtime to avoid rounding issues.
            #
            # https://bugzilla.redhat.com/show_bug.cgi?id=1795576
            # https://bugs.python.org/issue39460#msg360952
            self.skipTest(f"Linux VFS/XFS kernel bug detected: {mtime_ns=}")

        with zipfile.ZipFile(TESTFN2, "w") as zipfp:
            self.assertRaises(struct.error, zipfp.write, TESTFN)

        with zipfile.ZipFile(TESTFN2, "w", strict_timestamps=False) as zipfp:
            zipfp.write(TESTFN)
            zinfo = zipfp.getinfo(TESTFN)
            self.assertEqual(zinfo.date_time, (2107, 12, 31, 23, 59, 59))


@requires_zlib()
class DeflateTestsWithSourceFile(AbstractTestsWithSourceFile,
                                 unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED

    def test_per_file_compression(self):
        """Check that files within a Zip archive can have different
        compression options."""
        with zipfile.ZipFile(TESTFN2, "w") as zipfp:
            zipfp.write(TESTFN, 'storeme', zipfile.ZIP_STORED)
            zipfp.write(TESTFN, 'deflateme', zipfile.ZIP_DEFLATED)
            sinfo = zipfp.getinfo('storeme')
            dinfo = zipfp.getinfo('deflateme')
            self.assertEqual(sinfo.compress_type, zipfile.ZIP_STORED)
            self.assertEqual(dinfo.compress_type, zipfile.ZIP_DEFLATED)

@requires_bz2()
class Bzip2TestsWithSourceFile(AbstractTestsWithSourceFile,
                               unittest.TestCase):
    compression = zipfile.ZIP_BZIP2

@requires_lzma()
class LzmaTestsWithSourceFile(AbstractTestsWithSourceFile,
                              unittest.TestCase):
    compression = zipfile.ZIP_LZMA

@requires_zstd()
class ZstdTestsWithSourceFile(AbstractTestsWithSourceFile,
                              unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD

class AbstractTestZip64InSmallFiles:
    # These tests test the ZIP64 functionality without using large files,
    # see test_zipfile64 for proper tests.

    @classmethod
    def setUpClass(cls):
        line_gen = (bytes("Test of zipfile line %d." % i, "ascii")
                    for i in range(0, FIXEDTEST_SIZE))
        cls.data = b'\n'.join(line_gen)

    def setUp(self):
        self._limit = zipfile.ZIP64_LIMIT
        self._filecount_limit = zipfile.ZIP_FILECOUNT_LIMIT
        zipfile.ZIP64_LIMIT = 1000
        zipfile.ZIP_FILECOUNT_LIMIT = 9

        # Make a source file with some lines
        with open(TESTFN, "wb") as fp:
            fp.write(self.data)

    def zip_test(self, f, compression):
        # Create the ZIP archive
        with zipfile.ZipFile(f, "w", compression, allowZip64=True) as zipfp:
            zipfp.write(TESTFN, "another.name")
            zipfp.write(TESTFN, TESTFN)
            zipfp.writestr("strfile", self.data)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r", compression) as zipfp:
            self.assertEqual(zipfp.read(TESTFN), self.data)
            self.assertEqual(zipfp.read("another.name"), self.data)
            self.assertEqual(zipfp.read("strfile"), self.data)

            # Print the ZIP directory
            fp = io.StringIO()
            zipfp.printdir(fp)

            directory = fp.getvalue()
            lines = directory.splitlines()
            self.assertEqual(len(lines), 4) # Number of files + header

            self.assertIn('File Name', lines[0])
            self.assertIn('Modified', lines[0])
            self.assertIn('Size', lines[0])

            fn, date, time_, size = lines[1].split()
            self.assertEqual(fn, 'another.name')
            self.assertTrue(time.strptime(date, '%Y-%m-%d'))
            self.assertTrue(time.strptime(time_, '%H:%M:%S'))
            self.assertEqual(size, str(len(self.data)))

            # Check the namelist
            names = zipfp.namelist()
            self.assertEqual(len(names), 3)
            self.assertIn(TESTFN, names)
            self.assertIn("another.name", names)
            self.assertIn("strfile", names)

            # Check infolist
            infos = zipfp.infolist()
            names = [i.filename for i in infos]
            self.assertEqual(len(names), 3)
            self.assertIn(TESTFN, names)
            self.assertIn("another.name", names)
            self.assertIn("strfile", names)
            for i in infos:
                self.assertEqual(i.file_size, len(self.data))

            # check getinfo
            for nm in (TESTFN, "another.name", "strfile"):
                info = zipfp.getinfo(nm)
                self.assertEqual(info.filename, nm)
                self.assertEqual(info.file_size, len(self.data))

            # Check that testzip thinks the archive is valid
            self.assertIsNone(zipfp.testzip())

    def test_basic(self):
        for f in get_files(self):
            self.zip_test(f, self.compression)

    def test_too_many_files(self):
        # This test checks that more than 64k files can be added to an archive,
        # and that the resulting archive can be read properly by ZipFile
        zipf = zipfile.ZipFile(TESTFN, "w", self.compression,
                               allowZip64=True)
        zipf.debug = 100
        numfiles = 15
        for i in range(numfiles):
            zipf.writestr("foo%08d" % i, "%d" % (i**3 % 57))
        self.assertEqual(len(zipf.namelist()), numfiles)
        zipf.close()

        zipf2 = zipfile.ZipFile(TESTFN, "r", self.compression)
        self.assertEqual(len(zipf2.namelist()), numfiles)
        for i in range(numfiles):
            content = zipf2.read("foo%08d" % i).decode('ascii')
            self.assertEqual(content, "%d" % (i**3 % 57))
        zipf2.close()

    def test_too_many_files_append(self):
        zipf = zipfile.ZipFile(TESTFN, "w", self.compression,
                               allowZip64=False)
        zipf.debug = 100
        numfiles = 9
        for i in range(numfiles):
            zipf.writestr("foo%08d" % i, "%d" % (i**3 % 57))
        self.assertEqual(len(zipf.namelist()), numfiles)
        with self.assertRaises(zipfile.LargeZipFile):
            zipf.writestr("foo%08d" % numfiles, b'')
        self.assertEqual(len(zipf.namelist()), numfiles)
        zipf.close()

        zipf = zipfile.ZipFile(TESTFN, "a", self.compression,
                               allowZip64=False)
        zipf.debug = 100
        self.assertEqual(len(zipf.namelist()), numfiles)
        with self.assertRaises(zipfile.LargeZipFile):
            zipf.writestr("foo%08d" % numfiles, b'')
        self.assertEqual(len(zipf.namelist()), numfiles)
        zipf.close()

        zipf = zipfile.ZipFile(TESTFN, "a", self.compression,
                               allowZip64=True)
        zipf.debug = 100
        self.assertEqual(len(zipf.namelist()), numfiles)
        numfiles2 = 15
        for i in range(numfiles, numfiles2):
            zipf.writestr("foo%08d" % i, "%d" % (i**3 % 57))
        self.assertEqual(len(zipf.namelist()), numfiles2)
        zipf.close()

        zipf2 = zipfile.ZipFile(TESTFN, "r", self.compression)
        self.assertEqual(len(zipf2.namelist()), numfiles2)
        for i in range(numfiles2):
            content = zipf2.read("foo%08d" % i).decode('ascii')
            self.assertEqual(content, "%d" % (i**3 % 57))
        zipf2.close()

    def tearDown(self):
        zipfile.ZIP64_LIMIT = self._limit
        zipfile.ZIP_FILECOUNT_LIMIT = self._filecount_limit
        unlink(TESTFN)
        unlink(TESTFN2)


class StoredTestZip64InSmallFiles(AbstractTestZip64InSmallFiles,
                                  unittest.TestCase):
    compression = zipfile.ZIP_STORED

    def large_file_exception_test(self, f, compression):
        with zipfile.ZipFile(f, "w", compression, allowZip64=False) as zipfp:
            self.assertRaises(zipfile.LargeZipFile,
                              zipfp.write, TESTFN, "another.name")

    def large_file_exception_test2(self, f, compression):
        with zipfile.ZipFile(f, "w", compression, allowZip64=False) as zipfp:
            self.assertRaises(zipfile.LargeZipFile,
                              zipfp.writestr, "another.name", self.data)

    def test_large_file_exception(self):
        for f in get_files(self):
            self.large_file_exception_test(f, zipfile.ZIP_STORED)
            self.large_file_exception_test2(f, zipfile.ZIP_STORED)

    def test_absolute_arcnames(self):
        with zipfile.ZipFile(TESTFN2, "w", zipfile.ZIP_STORED,
                             allowZip64=True) as zipfp:
            zipfp.write(TESTFN, "/absolute")

        with zipfile.ZipFile(TESTFN2, "r", zipfile.ZIP_STORED) as zipfp:
            self.assertEqual(zipfp.namelist(), ["absolute"])

    def test_append(self):
        # Test that appending to the Zip64 archive doesn't change
        # extra fields of existing entries.
        with zipfile.ZipFile(TESTFN2, "w", allowZip64=True) as zipfp:
            zipfp.writestr("strfile", self.data)
        with zipfile.ZipFile(TESTFN2, "r", allowZip64=True) as zipfp:
            zinfo = zipfp.getinfo("strfile")
            extra = zinfo.extra
        with zipfile.ZipFile(TESTFN2, "a", allowZip64=True) as zipfp:
            zipfp.writestr("strfile2", self.data)
        with zipfile.ZipFile(TESTFN2, "r", allowZip64=True) as zipfp:
            zinfo = zipfp.getinfo("strfile")
            self.assertEqual(zinfo.extra, extra)

    def make_zip64_file(
        self, file_size_64_set=False, file_size_extra=False,
        compress_size_64_set=False, compress_size_extra=False,
        header_offset_64_set=False, header_offset_extra=False,
        extensible_data=b'',
        end_of_central_dir_size=None, offset_to_end_of_central_dir=None,
    ):
        """Generate bytes sequence for a zip with (incomplete) zip64 data.

        The actual values (not the zip 64 0xffffffff values) stored in the file
        are:
        file_size: 8
        compress_size: 8
        header_offset: 0
        """
        actual_size = 8
        actual_header_offset = 0
        local_zip64_fields = []
        central_zip64_fields = []

        file_size = actual_size
        if file_size_64_set:
            file_size = 0xffffffff
            if file_size_extra:
                local_zip64_fields.append(actual_size)
                central_zip64_fields.append(actual_size)
        file_size = struct.pack("<L", file_size)

        compress_size = actual_size
        if compress_size_64_set:
            compress_size = 0xffffffff
            if compress_size_extra:
                local_zip64_fields.append(actual_size)
                central_zip64_fields.append(actual_size)
        compress_size = struct.pack("<L", compress_size)

        header_offset = actual_header_offset
        if header_offset_64_set:
            header_offset = 0xffffffff
            if header_offset_extra:
                central_zip64_fields.append(actual_header_offset)
        header_offset = struct.pack("<L", header_offset)

        local_extra = struct.pack(
            '<HH' + 'Q'*len(local_zip64_fields),
            0x0001,
            8*len(local_zip64_fields),
            *local_zip64_fields
        )

        central_extra = struct.pack(
            '<HH' + 'Q'*len(central_zip64_fields),
            0x0001,
            8*len(central_zip64_fields),
            *central_zip64_fields
        )

        central_dir_size = struct.pack('<Q', 58 + 8 * len(central_zip64_fields))
        offset_to_central_dir = struct.pack('<Q', 50 + 8 * len(local_zip64_fields))
        if end_of_central_dir_size is None:
            end_of_central_dir_size = 44 + len(extensible_data)
        if offset_to_end_of_central_dir is None:
            offset_to_end_of_central_dir = (108
                                            + 8 * len(local_zip64_fields)
                                            + 8 * len(central_zip64_fields))

        local_extra_length = struct.pack("<H", 4 + 8 * len(local_zip64_fields))
        central_extra_length = struct.pack("<H", 4 + 8 * len(central_zip64_fields))

        filename = b"test.txt"
        content = b"test1234"
        filename_length = struct.pack("<H", len(filename))
        zip64_contents = (
            # Local file header
            b"PK\x03\x04\x14\x00\x00\x00\x00\x00\x00\x00!\x00\x9e%\xf5\xaf"
            + compress_size
            + file_size
            + filename_length
            + local_extra_length
            + filename
            + local_extra
            + content
            # Central directory:
            + b"PK\x01\x02-\x03-\x00\x00\x00\x00\x00\x00\x00!\x00\x9e%\xf5\xaf"
            + compress_size
            + file_size
            + filename_length
            + central_extra_length
            + b"\x00\x00\x00\x00\x00\x00\x00\x00\x80\x01"
            + header_offset
            + filename
            + central_extra
            # Zip64 end of central directory
            + b"PK\x06\x06"
            + struct.pack('<Q', end_of_central_dir_size)
            + b"-\x00-\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00"
            + b"\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00"
            + central_dir_size
            + offset_to_central_dir
            + extensible_data
            # Zip64 end of central directory locator
            + b"PK\x06\x07\x00\x00\x00\x00"
            + struct.pack('<Q', offset_to_end_of_central_dir)
            + b"\x01\x00\x00\x00"
            # end of central directory
            + b"PK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00:\x00\x00\x002\x00"
            + b"\x00\x00\x00\x00"
        )
        return zip64_contents

    def test_bad_zip64_extra(self):
        """Missing zip64 extra records raises an exception.

        There are 4 fields that the zip64 format handles (the disk number is
        not used in this module and so is ignored here). According to the zip
        spec:
              The order of the fields in the zip64 extended
              information record is fixed, but the fields MUST
              only appear if the corresponding Local or Central
              directory record field is set to 0xFFFF or 0xFFFFFFFF.

        If the zip64 extra content doesn't contain enough entries for the
        number of fields marked with 0xFFFF or 0xFFFFFFFF, we raise an error.
        This test mismatches the length of the zip64 extra field and the number
        of fields set to indicate the presence of zip64 data.
        """
        # zip64 file size present, no fields in extra, expecting one, equals
        # missing file size.
        missing_file_size_extra = self.make_zip64_file(
            file_size_64_set=True,
        )
        with self.assertRaises(zipfile.BadZipFile) as e:
            zipfile.ZipFile(io.BytesIO(missing_file_size_extra))
        self.assertIn('file size', str(e.exception).lower())
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(missing_file_size_extra)))

        # zip64 file size present, zip64 compress size present, one field in
        # extra, expecting two, equals missing compress size.
        missing_compress_size_extra = self.make_zip64_file(
            file_size_64_set=True,
            file_size_extra=True,
            compress_size_64_set=True,
        )
        with self.assertRaises(zipfile.BadZipFile) as e:
            zipfile.ZipFile(io.BytesIO(missing_compress_size_extra))
        self.assertIn('compress size', str(e.exception).lower())
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(missing_compress_size_extra)))

        # zip64 compress size present, no fields in extra, expecting one,
        # equals missing compress size.
        missing_compress_size_extra = self.make_zip64_file(
            compress_size_64_set=True,
        )
        with self.assertRaises(zipfile.BadZipFile) as e:
            zipfile.ZipFile(io.BytesIO(missing_compress_size_extra))
        self.assertIn('compress size', str(e.exception).lower())
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(missing_compress_size_extra)))

        # zip64 file size present, zip64 compress size present, zip64 header
        # offset present, two fields in extra, expecting three, equals missing
        # header offset
        missing_header_offset_extra = self.make_zip64_file(
            file_size_64_set=True,
            file_size_extra=True,
            compress_size_64_set=True,
            compress_size_extra=True,
            header_offset_64_set=True,
        )
        with self.assertRaises(zipfile.BadZipFile) as e:
            zipfile.ZipFile(io.BytesIO(missing_header_offset_extra))
        self.assertIn('header offset', str(e.exception).lower())
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(missing_header_offset_extra)))

        # zip64 compress size present, zip64 header offset present, one field
        # in extra, expecting two, equals missing header offset
        missing_header_offset_extra = self.make_zip64_file(
            file_size_64_set=False,
            compress_size_64_set=True,
            compress_size_extra=True,
            header_offset_64_set=True,
        )
        with self.assertRaises(zipfile.BadZipFile) as e:
            zipfile.ZipFile(io.BytesIO(missing_header_offset_extra))
        self.assertIn('header offset', str(e.exception).lower())
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(missing_header_offset_extra)))

        # zip64 file size present, zip64 header offset present, one field in
        # extra, expecting two, equals missing header offset
        missing_header_offset_extra = self.make_zip64_file(
            file_size_64_set=True,
            file_size_extra=True,
            compress_size_64_set=False,
            header_offset_64_set=True,
        )
        with self.assertRaises(zipfile.BadZipFile) as e:
            zipfile.ZipFile(io.BytesIO(missing_header_offset_extra))
        self.assertIn('header offset', str(e.exception).lower())
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(missing_header_offset_extra)))

        # zip64 header offset present, no fields in extra, expecting one,
        # equals missing header offset
        missing_header_offset_extra = self.make_zip64_file(
            file_size_64_set=False,
            compress_size_64_set=False,
            header_offset_64_set=True,
        )
        with self.assertRaises(zipfile.BadZipFile) as e:
            zipfile.ZipFile(io.BytesIO(missing_header_offset_extra))
        self.assertIn('header offset', str(e.exception).lower())
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(missing_header_offset_extra)))

    def test_bad_zip64_end_of_central_dir(self):
        zipdata = self.make_zip64_file(end_of_central_dir_size=0)
        with self.assertRaisesRegex(zipfile.BadZipFile, 'Corrupt.*record'):
            zipfile.ZipFile(io.BytesIO(zipdata))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(zipdata)))

        zipdata = self.make_zip64_file(end_of_central_dir_size=100)
        with self.assertRaisesRegex(zipfile.BadZipFile, 'Corrupt.*record'):
            zipfile.ZipFile(io.BytesIO(zipdata))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(zipdata)))

        zipdata = self.make_zip64_file(offset_to_end_of_central_dir=0)
        with self.assertRaisesRegex(zipfile.BadZipFile, 'Corrupt.*record'):
            zipfile.ZipFile(io.BytesIO(zipdata))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(zipdata)))

        zipdata = self.make_zip64_file(offset_to_end_of_central_dir=1000)
        with self.assertRaisesRegex(zipfile.BadZipFile, 'Corrupt.*locator'):
            zipfile.ZipFile(io.BytesIO(zipdata))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(zipdata)))

    def test_zip64_end_of_central_dir_record_not_found(self):
        zipdata = self.make_zip64_file()
        zipdata = zipdata.replace(b"PK\x06\x06", b'\x00'*4)
        with self.assertRaisesRegex(zipfile.BadZipFile, 'record not found'):
            zipfile.ZipFile(io.BytesIO(zipdata))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(zipdata)))

        zipdata = self.make_zip64_file(
            extensible_data=b'\xca\xfe\x04\x00\x00\x00data')
        zipdata = zipdata.replace(b"PK\x06\x06", b'\x00'*4)
        with self.assertRaisesRegex(zipfile.BadZipFile, 'record not found'):
            zipfile.ZipFile(io.BytesIO(zipdata))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(zipdata)))

    def test_zip64_extensible_data(self):
        # These values are what is set in the make_zip64_file method.
        expected_file_size = 8
        expected_compress_size = 8
        expected_header_offset = 0
        expected_content = b"test1234"

        zipdata = self.make_zip64_file(
            extensible_data=b'\xca\xfe\x04\x00\x00\x00data')
        with zipfile.ZipFile(io.BytesIO(zipdata)) as zf:
            zinfo = zf.infolist()[0]
            self.assertEqual(zinfo.file_size, expected_file_size)
            self.assertEqual(zinfo.compress_size, expected_compress_size)
            self.assertEqual(zinfo.header_offset, expected_header_offset)
            self.assertEqual(zf.read(zinfo), expected_content)
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(zipdata)))

        with self.assertRaisesRegex(zipfile.BadZipFile, 'record not found'):
            zipfile.ZipFile(io.BytesIO(b'prepended' + zipdata))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(b'prepended' + zipdata)))

    def test_generated_valid_zip64_extra(self):
        # These values are what is set in the make_zip64_file method.
        expected_file_size = 8
        expected_compress_size = 8
        expected_header_offset = 0
        expected_content = b"test1234"

        # Loop through the various valid combinations of zip64 masks
        # present and extra fields present.
        params = (
            {"file_size_64_set": True, "file_size_extra": True},
            {"compress_size_64_set": True, "compress_size_extra": True},
            {"header_offset_64_set": True, "header_offset_extra": True},
        )

        for r in range(1, len(params) + 1):
            for combo in itertools.combinations(params, r):
                kwargs = {}
                for c in combo:
                    kwargs.update(c)
                with zipfile.ZipFile(io.BytesIO(self.make_zip64_file(**kwargs))) as zf:
                    zinfo = zf.infolist()[0]
                    self.assertEqual(zinfo.file_size, expected_file_size)
                    self.assertEqual(zinfo.compress_size, expected_compress_size)
                    self.assertEqual(zinfo.header_offset, expected_header_offset)
                    self.assertEqual(zf.read(zinfo), expected_content)

    def test_force_zip64(self):
        """Test that forcing zip64 extensions correctly notes this in the zip file"""

        # GH-103861 describes an issue where forcing a small file to use zip64
        # extensions would add a zip64 extra record, but not change the data
        # sizes to 0xFFFFFFFF to indicate to the extractor that the zip64
        # record should be read. Additionally, it would not set the required
        # version to indicate that zip64 extensions are required to extract it.
        # This test replicates the situation and reads the raw data to specifically ensure:
        #  - The required extract version is always >= ZIP64_VERSION
        #  - The compressed and uncompressed size in the file headers are both
        #     0xFFFFFFFF (ie. point to zip64 record)
        #  - The zip64 record is provided and has the correct sizes in it
        # Other aspects of the zip are checked as well, but verifying the above is the main goal.
        # Because this is hard to verify by parsing the data as a zip, the raw
        # bytes are checked to ensure that they line up with the zip spec.
        # The spec for this can be found at: https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT
        # The relevant sections for this test are:
        #  - 4.3.7 for local file header
        #  - 4.5.3 for zip64 extra field

        data = io.BytesIO()
        with zipfile.ZipFile(data, mode="w", allowZip64=True) as zf:
            with zf.open("text.txt", mode="w", force_zip64=True) as zi:
                zi.write(b"_")

        zipdata = data.getvalue()

        # pull out and check zip information
        (
            header, vers, os, flags, comp, csize, usize, fn_len,
            ex_total_len, filename, ex_id, ex_len, ex_usize, ex_csize, cd_sig
        ) = struct.unpack("<4sBBHH8xIIHH8shhQQx4s", zipdata[:63])

        self.assertEqual(header, b"PK\x03\x04")  # local file header
        self.assertGreaterEqual(vers, zipfile.ZIP64_VERSION)  # requires zip64 to extract
        self.assertEqual(os, 0)  # compatible with MS-DOS
        self.assertEqual(flags, 0)  # no flags
        self.assertEqual(comp, 0)  # compression method = stored
        self.assertEqual(csize, 0xFFFFFFFF)  # sizes are in zip64 extra
        self.assertEqual(usize, 0xFFFFFFFF)
        self.assertEqual(fn_len, 8)  # filename len
        self.assertEqual(ex_total_len, 20)  # size of extra records
        self.assertEqual(ex_id, 1)  # Zip64 extra record
        self.assertEqual(ex_len, 16)  # 16 bytes of data
        self.assertEqual(ex_usize, 1)  # uncompressed size
        self.assertEqual(ex_csize, 1)  # compressed size
        self.assertEqual(cd_sig, b"PK\x01\x02") # ensure the central directory header is next

        z = zipfile.ZipFile(io.BytesIO(zipdata))
        zinfos = z.infolist()
        self.assertEqual(len(zinfos), 1)
        self.assertGreaterEqual(zinfos[0].extract_version, zipfile.ZIP64_VERSION)  # requires zip64 to extract

    def test_unseekable_zip_unknown_filesize(self):
        """Test that creating a zip with/without seeking will raise a RuntimeError if zip64 was required but not used"""

        def make_zip(fp):
            with zipfile.ZipFile(fp, mode="w", allowZip64=True) as zf:
                with zf.open("text.txt", mode="w", force_zip64=False) as zi:
                    zi.write(b"_" * (zipfile.ZIP64_LIMIT + 1))

        self.assertRaises(RuntimeError, make_zip, io.BytesIO())
        self.assertRaises(RuntimeError, make_zip, Unseekable(io.BytesIO()))

    def test_zip64_required_not_allowed_fail(self):
        """Test that trying to add a large file to a zip that doesn't allow zip64 extensions fails on add"""
        def make_zip(fp):
            with zipfile.ZipFile(fp, mode="w", allowZip64=False) as zf:
                # pretend zipfile.ZipInfo.from_file was used to get the name and filesize
                info = zipfile.ZipInfo("text.txt")
                info.file_size = zipfile.ZIP64_LIMIT + 1
                zf.open(info, mode="w")

        self.assertRaises(zipfile.LargeZipFile, make_zip, io.BytesIO())
        self.assertRaises(zipfile.LargeZipFile, make_zip, Unseekable(io.BytesIO()))

    def test_unseekable_zip_known_filesize(self):
        """Test that creating a zip without seeking will use zip64 extensions if the file size is provided up-front"""

        # This test ensures that the zip will use a zip64 data descriptor (same
        # as a regular data descriptor except the sizes are 8 bytes instead of
        # 4) record to communicate the size of a file if the zip is being
        # written to an unseekable stream.
        # Because this sort of thing is hard to verify by parsing the data back
        # in as a zip, this test looks at the raw bytes created to ensure that
        # the correct data has been generated.
        # The spec for this can be found at: https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT
        # The relevant sections for this test are:
        #  - 4.3.7 for local file header
        #  - 4.3.9 for the data descriptor
        #  - 4.5.3 for zip64 extra field

        file_size = zipfile.ZIP64_LIMIT + 1

        def make_zip(fp):
            with zipfile.ZipFile(fp, mode="w", allowZip64=True) as zf:
                # pretend zipfile.ZipInfo.from_file was used to get the name and filesize
                info = zipfile.ZipInfo("text.txt")
                info.file_size = file_size
                with zf.open(info, mode="w", force_zip64=False) as zi:
                    zi.write(b"_" * file_size)
            return fp

        # check seekable file information
        seekable_data = make_zip(io.BytesIO()).getvalue()
        (
            header, vers, os, flags, comp, csize, usize, fn_len,
            ex_total_len, filename, ex_id, ex_len, ex_usize, ex_csize,
            cd_sig
        ) = struct.unpack("<4sBBHH8xIIHH8shhQQ{}x4s".format(file_size), seekable_data[:62 + file_size])

        self.assertEqual(header, b"PK\x03\x04")  # local file header
        self.assertGreaterEqual(vers, zipfile.ZIP64_VERSION)  # requires zip64 to extract
        self.assertEqual(os, 0)  # compatible with MS-DOS
        self.assertEqual(flags, 0)  # no flags set
        self.assertEqual(comp, 0)  # compression method = stored
        self.assertEqual(csize, 0xFFFFFFFF)  # sizes are in zip64 extra
        self.assertEqual(usize, 0xFFFFFFFF)
        self.assertEqual(fn_len, 8)  # filename len
        self.assertEqual(ex_total_len, 20)  # size of extra records
        self.assertEqual(ex_id, 1)  # Zip64 extra record
        self.assertEqual(ex_len, 16)  # 16 bytes of data
        self.assertEqual(ex_usize, file_size)  # uncompressed size
        self.assertEqual(ex_csize, file_size)  # compressed size
        self.assertEqual(cd_sig, b"PK\x01\x02") # ensure the central directory header is next

        # check unseekable file information
        unseekable_data = make_zip(Unseekable(io.BytesIO())).fp.getvalue()
        (
            header, vers, os, flags, comp, csize, usize, fn_len,
            ex_total_len, filename, ex_id, ex_len, ex_usize, ex_csize,
            dd_header, dd_usize, dd_csize, cd_sig
        ) = struct.unpack("<4sBBHH8xIIHH8shhQQ{}x4s4xQQ4s".format(file_size), unseekable_data[:86 + file_size])

        self.assertEqual(header, b"PK\x03\x04")  # local file header
        self.assertGreaterEqual(vers, zipfile.ZIP64_VERSION)  # requires zip64 to extract
        self.assertEqual(os, 0)  # compatible with MS-DOS
        self.assertEqual("{:b}".format(flags), "1000")  # streaming flag set
        self.assertEqual(comp, 0)  # compression method = stored
        self.assertEqual(csize, 0xFFFFFFFF)  # sizes are in zip64 extra
        self.assertEqual(usize, 0xFFFFFFFF)
        self.assertEqual(fn_len, 8)  # filename len
        self.assertEqual(ex_total_len, 20)  # size of extra records
        self.assertEqual(ex_id, 1)  # Zip64 extra record
        self.assertEqual(ex_len, 16)  # 16 bytes of data
        self.assertEqual(ex_usize, 0)  # uncompressed size - 0 to defer to data descriptor
        self.assertEqual(ex_csize, 0)  # compressed size - 0 to defer to data descriptor
        self.assertEqual(dd_header, b"PK\07\x08")  # data descriptor
        self.assertEqual(dd_usize, file_size)  # file size (8 bytes because zip64)
        self.assertEqual(dd_csize, file_size)  # compressed size (8 bytes because zip64)
        self.assertEqual(cd_sig, b"PK\x01\x02") # ensure the central directory header is next


@requires_zlib()
class DeflateTestZip64InSmallFiles(AbstractTestZip64InSmallFiles,
                                   unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED

@requires_bz2()
class Bzip2TestZip64InSmallFiles(AbstractTestZip64InSmallFiles,
                                 unittest.TestCase):
    compression = zipfile.ZIP_BZIP2

@requires_lzma()
class LzmaTestZip64InSmallFiles(AbstractTestZip64InSmallFiles,
                                unittest.TestCase):
    compression = zipfile.ZIP_LZMA

@requires_zstd()
class ZstdTestZip64InSmallFiles(AbstractTestZip64InSmallFiles,
                                unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD

class AbstractWriterTests:

    def tearDown(self):
        unlink(TESTFN2)

    def test_close_after_close(self):
        data = b'content'
        with zipfile.ZipFile(TESTFN2, "w", self.compression) as zipf:
            w = zipf.open('test', 'w')
            w.write(data)
            w.close()
            self.assertTrue(w.closed)
            w.close()
            self.assertTrue(w.closed)
            self.assertEqual(zipf.read('test'), data)

    def test_write_after_close(self):
        data = b'content'
        with zipfile.ZipFile(TESTFN2, "w", self.compression) as zipf:
            w = zipf.open('test', 'w')
            w.write(data)
            w.close()
            self.assertTrue(w.closed)
            self.assertRaises(ValueError, w.write, b'')
            self.assertEqual(zipf.read('test'), data)

    def test_issue44439(self):
        q = array.array('Q', [1, 2, 3, 4, 5])
        LENGTH = len(q) * q.itemsize
        with zipfile.ZipFile(io.BytesIO(), 'w', self.compression) as zip:
            with zip.open('data', 'w') as data:
                self.assertEqual(data.write(q), LENGTH)
            self.assertEqual(zip.getinfo('data').file_size, LENGTH)

    def test_zipwritefile_attrs(self):
        fname = "somefile.txt"
        with zipfile.ZipFile(TESTFN2, mode="w", compression=self.compression) as zipfp:
            with zipfp.open(fname, 'w') as fid:
                self.assertEqual(fid.name, fname)
                self.assertRaises(io.UnsupportedOperation, fid.fileno)
                self.assertEqual(fid.mode, 'wb')
                self.assertIs(fid.readable(), False)
                self.assertIs(fid.writable(), True)
                self.assertIs(fid.seekable(), False)
                self.assertIs(fid.closed, False)
            self.assertIs(fid.closed, True)
            self.assertEqual(fid.name, fname)
            self.assertEqual(fid.mode, 'wb')
            self.assertRaises(io.UnsupportedOperation, fid.fileno)
            self.assertIs(fid.readable(), False)
            self.assertIs(fid.writable(), True)
            self.assertIs(fid.seekable(), False)

class StoredWriterTests(AbstractWriterTests, unittest.TestCase):
    compression = zipfile.ZIP_STORED

@requires_zlib()
class DeflateWriterTests(AbstractWriterTests, unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED

@requires_bz2()
class Bzip2WriterTests(AbstractWriterTests, unittest.TestCase):
    compression = zipfile.ZIP_BZIP2

@requires_lzma()
class LzmaWriterTests(AbstractWriterTests, unittest.TestCase):
    compression = zipfile.ZIP_LZMA

@requires_zstd()
class ZstdWriterTests(AbstractWriterTests, unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD


_ZINFO_PUBLIC_KEYS = [k for k in zipfile.ZipInfo.__slots__ if not k.startswith('_')]

def comparable_zinfo(zinfo):
    """Return a dict of public ZipInfo attributes for assertEqual comparison."""
    attrs = {k: getattr(zinfo, k) for k in _ZINFO_PUBLIC_KEYS}

    # Since patch gh-84353, the _MASK_UTF_FILENAME (0x800) bit may be
    # changed when writing to the end record depending on whether filename
    # can be encoded with ascii or cp437. Skip checking this bit by
    # pretending it's always set.
    attrs['flag_bits'] |= 0x800

    return attrs

_struct_pack = struct.pack

def struct_pack_no_dd_sig(fmt, *values):
    """A mock side_effect for native `struct.pack` to not generate a
    signature for data descriptors."""
    # suppress BytesWarning etc.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if values[0] == zipfile._DD_SIGNATURE:
            return _struct_pack(fmt[:1] + fmt[2:], *values[1:])
    return _struct_pack(fmt, *values)

class RepackHelperMixin:
    """Common helpers for remove and repack."""
    maxDiff = 8192

    @classmethod
    def _prepare_test_files(cls):
        return [
            ('file0.txt', b'Lorem ipsum dolor sit amet, consectetur adipiscing elit'),
            ('file1.txt', b'Duis aute irure dolor in reprehenderit in voluptate velit esse'),
            ('file2.txt', b'Sed ut perspiciatis unde omnis iste natus error sit voluptatem'),
        ]

    @classmethod
    def _prepare_zip_from_test_files(cls, zfname, test_files, force_zip64=False):
        with zipfile.ZipFile(zfname, 'w', cls.compression) as zh:
            for file, data in test_files:
                with zh.open(file, 'w', force_zip64=force_zip64) as fh:
                    fh.write(data)
            return list(zh.infolist())

class AbstractRemoveTests(RepackHelperMixin):
    @classmethod
    def setUpClass(cls):
        cls.test_files = cls._prepare_test_files()

    def tearDown(self):
        unlink(TESTFN)

    def test_remove_by_name(self):
        for i in range(0, 3):
            with self.subTest(i=i, filename=self.test_files[i][0]):
                zinfos = self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    zh.remove(self.test_files[i][0])

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for j, zi in enumerate(zinfos) if j != i],
                    )

                    # check NameToInfo cache
                    with self.assertRaises(KeyError):
                        zh.getinfo(self.test_files[i][0])

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_remove_by_zinfo(self):
        for i in range(0, 3):
            with self.subTest(i=i, filename=self.test_files[i][0]):
                zinfos = self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    zh.remove(zh.infolist()[i])

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for j, zi in enumerate(zinfos) if j != i],
                    )

                    # check NameToInfo cache
                    with self.assertRaises(KeyError):
                        zh.getinfo(self.test_files[i][0])

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_remove_by_name_nonexist(self):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            with self.assertRaises(KeyError):
                zh.remove('nonexist.txt')

    def test_remove_by_zinfo_nonexist(self):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            with self.assertRaises(KeyError):
                zh.remove(zipfile.ZipInfo('nonexist.txt'))

    def test_remove_by_name_duplicated(self):
        test_files = [
            ('file.txt', b'Lorem ipsum dolor sit amet, consectetur adipiscing elit'),
            ('file.txt', b'Duis aute irure dolor in reprehenderit in voluptate velit esse'),
            ('file1.txt', b'Sed ut perspiciatis unde omnis iste natus error sit voluptatem'),
        ]

        # suppress duplicated name warning
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            zinfos = self._prepare_zip_from_test_files(TESTFN, test_files)

        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            zh.remove('file.txt')

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in [zinfos[0], zinfos[2]]],
            )

            # check NameToInfo cache
            self.assertEqual(
                comparable_zinfo(zh.getinfo('file.txt')),
                comparable_zinfo(zinfos[0]),
            )

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

        # suppress duplicated name warning
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            zinfos = self._prepare_zip_from_test_files(TESTFN, test_files)

        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            zh.remove('file.txt')
            zh.remove('file.txt')

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in [zinfos[2]]],
            )

            # check NameToInfo cache
            with self.assertRaises(KeyError):
                zh.getinfo('file.txt')

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

    def test_remove_by_zinfo_duplicated(self):
        test_files = [
            ('file.txt', b'Lorem ipsum dolor sit amet, consectetur adipiscing elit'),
            ('file.txt', b'Duis aute irure dolor in reprehenderit in voluptate velit esse'),
            ('file1.txt', b'Sed ut perspiciatis unde omnis iste natus error sit voluptatem'),
        ]

        # suppress duplicated name warning
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            zinfos = self._prepare_zip_from_test_files(TESTFN, test_files)

        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            zh.remove(zh.infolist()[0])

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in [zinfos[1], zinfos[2]]],
            )

            # check NameToInfo cache
            self.assertEqual(
                comparable_zinfo(zh.getinfo('file.txt')),
                comparable_zinfo(zinfos[1]),
            )

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

        # suppress duplicated name warning
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            zinfos = self._prepare_zip_from_test_files(TESTFN, test_files)

        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            zh.remove(zh.infolist()[1])

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in [zinfos[0], zinfos[2]]],
            )

            # check NameToInfo cache
            self.assertEqual(
                comparable_zinfo(zh.getinfo('file.txt')),
                comparable_zinfo(zinfos[0]),
            )

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

        # suppress duplicated name warning
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            zinfos = self._prepare_zip_from_test_files(TESTFN, test_files)

        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            infolist = zh.infolist().copy()
            zh.remove(infolist[0])
            zh.remove(infolist[1])

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in [zinfos[2]]],
            )

            # check NameToInfo cache
            with self.assertRaises(KeyError):
                zh.getinfo('file.txt')

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

    def test_remove_zip64(self):
        for i in range(0, 3):
            with self.subTest(i=i, filename=self.test_files[i][0]):
                zinfos = self._prepare_zip_from_test_files(TESTFN, self.test_files, force_zip64=True)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    zh.remove(zh.infolist()[i])

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for j, zi in enumerate(zinfos) if j != i],
                    )

                    # check NameToInfo cache
                    with self.assertRaises(KeyError):
                        zh.getinfo(self.test_files[i][0])

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_remove_closed(self):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'a') as zh:
            zh.close()
            with self.assertRaises(ValueError):
                zh.remove(self.test_files[0][0])

    def test_remove_writing(self):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'a') as zh:
            with zh.open('newfile.txt', 'w'):
                with self.assertRaises(ValueError):
                    zh.remove(self.test_files[0][0])

    def test_remove_mode_r(self):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'r') as zh:
            with self.assertRaises(ValueError):
                zh.remove(self.test_files[0][0])

    def test_remove_mode_w(self):
        with zipfile.ZipFile(TESTFN, 'w') as zh:
            for file, data in self.test_files:
                zh.writestr(file, data)
            zinfos = list(zh.infolist())

            zh.remove(self.test_files[0][0])

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in [zinfos[1], zinfos[2]]],
            )

            # check NameToInfo cache
            with self.assertRaises(KeyError):
                zh.getinfo(self.test_files[0][0])

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

    def test_remove_mode_x(self):
        with zipfile.ZipFile(TESTFN, 'x') as zh:
            for file, data in self.test_files:
                zh.writestr(file, data)
            zinfos = list(zh.infolist())

            zh.remove(self.test_files[0][0])

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in [zinfos[1], zinfos[2]]],
            )

            # check NameToInfo cache
            with self.assertRaises(KeyError):
                zh.getinfo(self.test_files[0][0])

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

class StoredRemoveTests(AbstractRemoveTests, unittest.TestCase):
    compression = zipfile.ZIP_STORED

@requires_zlib()
class DeflateRemoveTests(AbstractRemoveTests, unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED

@requires_bz2()
class Bzip2RemoveTests(AbstractRemoveTests, unittest.TestCase):
    compression = zipfile.ZIP_BZIP2

@requires_lzma()
class LzmaRemoveTests(AbstractRemoveTests, unittest.TestCase):
    compression = zipfile.ZIP_LZMA

@requires_zstd()
class ZstdRemoveTests(AbstractRemoveTests, unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD

class AbstractRepackTests(RepackHelperMixin):
    @classmethod
    def setUpClass(cls):
        cls.test_files = cls._prepare_test_files()

    def tearDown(self):
        unlink(TESTFN)

    def test_repack_basic(self):
        """Should remove local file entries for deleted files."""
        ln = len(self.test_files)
        iii = (ii for n in range(1, ln + 1) for ii in itertools.combinations(range(ln), n))
        for ii in iii:
            with self.subTest(remove=ii):
                # calculate the expected results
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                expected_zinfos = self._prepare_zip_from_test_files(TESTFN, test_files)
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for i in ii:
                        zh.remove(self.test_files[i][0])
                    zh.repack()

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_repack_propagation(self):
        """Should call internal API with adequate parameters."""
        self._prepare_zip_from_test_files(TESTFN, self.test_files)

        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            with mock.patch.object(zipfile._ZipRepacker, 'repack') as m_rp, \
                 mock.patch.object(zipfile, '_ZipRepacker', wraps=zipfile._ZipRepacker) as m_zr:
                zh.repack()
        m_zr.assert_called_once_with(strict_descriptor=True,
                                     chunk_size=zipfile._REPACK_CHUNK_SIZE)
        m_rp.assert_called_once_with(zh, None)

        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            zi = zh.remove(zh.infolist()[0])
            with mock.patch.object(zipfile._ZipRepacker, 'repack') as m_rp, \
                 mock.patch.object(zipfile, '_ZipRepacker', wraps=zipfile._ZipRepacker) as m_zr:
                zh.repack([zi], strict_descriptor=False, chunk_size=1024)
        m_zr.assert_called_once_with(strict_descriptor=False, chunk_size=1024)
        m_rp.assert_called_once_with(zh, [zi])

    def test_repack_bytes_before_first_file(self):
        """Should preserve random bytes before the first recorded local file entry."""
        for ii in ([], [0], [0, 1], [0, 1, 2]):
            with self.subTest(remove=ii):
                # calculate the expected results
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'dummy ')
                    expected_zinfos = self._prepare_zip_from_test_files(fh, test_files)
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'dummy ')
                    self._prepare_zip_from_test_files(fh, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for i in ii:
                        zh.remove(self.test_files[i][0])
                    zh.repack()

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_repack_magic_before_first_file(self):
        """Should preserve random signature bytes not forming a valid file entry
        before the first recorded local file entry."""
        for ii in ([], [0], [0, 1], [0, 1, 2]):
            with self.subTest(remove=ii):
                # calculate the expected results
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'PK\003\004 ')
                    expected_zinfos = self._prepare_zip_from_test_files(fh, test_files)
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'PK\003\004 ')
                    self._prepare_zip_from_test_files(fh, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for i in ii:
                        zh.remove(self.test_files[i][0])
                    zh.repack()

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_repack_file_entry_before_first_file(self):
        """Should preserve seemingly valid file entries not forming consecutive
        valid file entries until the first recorded local file entry.

        This may happen when a self-extractor contains an uncompressed ZIP
        library. (simulated by writing a ZIP file in this test)
        """
        for ii in ([], [0], [0, 1], [0, 1, 2]):
            with self.subTest(remove=ii):
                # calculate the expected results
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w') as zh:
                        zh.writestr('file.txt', b'dummy')
                        zh.writestr('file2.txt', b'dummy')
                        zh.writestr('file3.txt', b'dummy')
                    fh.write(b' ')
                    expected_zinfos = self._prepare_zip_from_test_files(fh, test_files)
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w') as zh:
                        zh.writestr('file.txt', b'dummy')
                        zh.writestr('file2.txt', b'dummy')
                        zh.writestr('file3.txt', b'dummy')
                    fh.write(b' ')
                    self._prepare_zip_from_test_files(fh, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for i in ii:
                        zh.remove(self.test_files[i][0])
                    zh.repack()

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    @without_source_date_epoch  # SOURCE_DATE_EPOCH would bypass the time mock below
    @mock.patch.object(time, 'time', new=lambda: 315590400)  # fix time for ZipFile.writestr()
    def test_repack_bytes_before_removed_files(self):
        """Should preserve if there are bytes before stale local file entries."""
        for ii in ([1], [1, 2], [2]):
            with self.subTest(remove=ii):
                # calculate the expected results
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                        for i, (file, data) in enumerate(self.test_files):
                            if i == ii[0]:
                                fh.write(b' dummy bytes ')
                                zh.start_dir = fh.tell()
                            zh.writestr(file, data)
                        for i in ii:
                            zh.remove(self.test_files[i][0])
                        expected_zinfos = list(zh.infolist())
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                        for i, (file, data) in enumerate(self.test_files):
                            if i == ii[0]:
                                fh.write(b' dummy bytes ')
                                zh.start_dir = fh.tell()
                            zh.writestr(file, data)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for i in ii:
                        zh.remove(self.test_files[i][0])
                    zh.repack()

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    @without_source_date_epoch  # SOURCE_DATE_EPOCH would bypass the time mock below
    @mock.patch.object(time, 'time', new=lambda: 315590400)  # fix time for ZipFile.writestr()
    def test_repack_bytes_after_removed_files(self):
        """Should keep extra bytes if there are bytes after stale local file entries."""
        for ii in ([1], [1, 2], [2]):
            with self.subTest(remove=ii):
                # calculate the expected results
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                        for i, (file, data) in enumerate(self.test_files):
                            if i not in ii:
                                zh.writestr(file, data)
                            if i == ii[-1]:
                                fh.write(b' dummy bytes ')
                                zh.start_dir = fh.tell()
                        expected_zinfos = list(zh.infolist())
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                        for i, (file, data) in enumerate(self.test_files):
                            zh.writestr(file, data)
                            if i == ii[-1]:
                                fh.write(b' dummy bytes ')
                                zh.start_dir = fh.tell()
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for i in ii:
                        zh.remove(self.test_files[i][0])
                    zh.repack()

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    @without_source_date_epoch  # SOURCE_DATE_EPOCH would bypass the time mock below
    @mock.patch.object(time, 'time', new=lambda: 315590400)  # fix time for ZipFile.writestr()
    def test_repack_bytes_between_removed_files(self):
        """Should strip only local file entries before random bytes."""
        # calculate the expected results
        with open(TESTFN, 'wb') as fh:
            with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                zh.writestr(*self.test_files[0])
                fh.write(b' dummy bytes ')
                zh.start_dir = fh.tell()
                zh.writestr(*self.test_files[2])
                zh.remove(self.test_files[2][0])
                expected_zinfos = list(zh.infolist())
        expected_size = os.path.getsize(TESTFN)

        # do the removal and check the result
        with open(TESTFN, 'wb') as fh:
            with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                zh.writestr(*self.test_files[0])
                zh.writestr(*self.test_files[1])
                fh.write(b' dummy bytes ')
                zh.start_dir = fh.tell()
                zh.writestr(*self.test_files[2])
        with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
            zh.remove(self.test_files[1][0])
            zh.remove(self.test_files[2][0])
            zh.repack()

            # check infolist
            self.assertEqual(
                [comparable_zinfo(zi) for zi in zh.infolist()],
                [comparable_zinfo(zi) for zi in expected_zinfos],
            )

        # check file size
        self.assertEqual(os.path.getsize(TESTFN), expected_size)

        # make sure the zip file is still valid
        with zipfile.ZipFile(TESTFN) as zh:
            self.assertIsNone(zh.testzip())

    def test_repack_prepended_bytes(self):
        for ii in ([], [0], [0, 1], [1], [2]):
            with self.subTest(remove=ii):
                # calculate the expected results
                fz = io.BytesIO()
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                self._prepare_zip_from_test_files(fz, test_files)
                fz.seek(0)
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'dummy ')
                    fh.write(fz.read())
                with zipfile.ZipFile(TESTFN) as zh:
                    expected_zinfos = list(zh.infolist())
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                fz = io.BytesIO()
                self._prepare_zip_from_test_files(fz, self.test_files)
                fz.seek(0)
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'dummy ')
                    fh.write(fz.read())
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for i in ii:
                        zh.remove(self.test_files[i][0])
                    zh.repack()

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_repack_overlapping_blocks(self):
        for ii in ([0], [1], [2]):
            with self.subTest(remove=ii):
                self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a') as zh:
                    zh._didModify = True
                    for i in ii:
                        zi = zh.infolist()[i]
                        zi.compress_size += 1
                        zi.file_size += 1

                with zipfile.ZipFile(TESTFN, 'a') as zh:
                    with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                        zh.repack()

    def test_repack_scan_unsigned_data_descriptor(self):
        """By default (strict_descriptor=True) the scan does not reclaim an
        unreferenced entry written with an unsigned data descriptor, but keeps
        the archive valid; strict_descriptor=False reclaims it."""
        removed_name, removed_data = self.test_files[1]
        remaining = [n for n, _ in self.test_files if n != removed_name]

        # Build an archive whose entries use *unsigned* data descriptors by
        # writing to an unseekable stream with the descriptor signature stripped.
        buf = io.BytesIO()
        with mock.patch.object(struct, 'pack', side_effect=struct_pack_no_dd_sig):
            with zipfile.ZipFile(Unseekable(buf), 'w', self.compression) as zh:
                for file, data in self.test_files:
                    with zh.open(file, 'w') as fh:
                        fh.write(data)
        archive = buf.getvalue()

        # sanity: the removed entry really uses a data descriptor (flag bit 3);
        # it is unsigned by construction above
        with zipfile.ZipFile(io.BytesIO(archive)) as zh:
            self.assertTrue(zh.getinfo(removed_name).flag_bits & 0x08)

        # default repack(): strict_descriptor=True does not locate the unsigned
        # data descriptor, so the local data is preserved (not reclaimed).
        fz = io.BytesIO(archive)
        with zipfile.ZipFile(fz, 'a', self.compression) as zh:
            zh.remove(removed_name)
            zh.repack()
        default_size = len(fz.getvalue())
        with zipfile.ZipFile(fz) as zh:
            self.assertEqual(zh.namelist(), remaining)
            self.assertIsNone(zh.testzip())

        # strict_descriptor=False: the unsigned data descriptor is detected, so
        # the local data is reclaimed and the archive shrinks.
        fz = io.BytesIO(archive)
        with zipfile.ZipFile(fz, 'a', self.compression) as zh:
            zh.remove(removed_name)
            zh.repack(strict_descriptor=False)
        strict_false_size = len(fz.getvalue())
        with zipfile.ZipFile(fz) as zh:
            self.assertEqual(zh.namelist(), remaining)
            self.assertIsNone(zh.testzip())

        self.assertLess(strict_false_size, default_size)

    def test_repack_removed_basic(self):
        """Should remove local file entries for provided deleted files."""
        ln = len(self.test_files)
        iii = (ii for n in range(1, ln + 1) for ii in itertools.combinations(range(ln), n))
        for ii in iii:
            with self.subTest(remove=ii):
                # calculate the expected results
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                expected_zinfos = self._prepare_zip_from_test_files(TESTFN, test_files)
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                zinfos = self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    zinfos = [zh.remove(self.test_files[i][0]) for i in ii]
                    zh.repack(zinfos)

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_repack_removed_partial(self):
        """Should remove local file entries only for provided deleted files."""
        ln = len(self.test_files)
        iii = (ii for n in range(1, ln + 1) for ii in itertools.combinations(range(ln), n))
        for ii in iii:
            with self.subTest(removed=ii):
                # calculate the expected results
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                self._prepare_zip_from_test_files(TESTFN, test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    for zi in zh.infolist().copy():
                        zh.remove(zi)
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                zinfos = self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    zinfos = [zh.remove(self.test_files[i][0]) for i, _ in enumerate(self.test_files)]
                    zh.repack([zinfos[i] for i in ii])

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    @without_source_date_epoch  # SOURCE_DATE_EPOCH would bypass the time mock below
    @mock.patch.object(time, 'time', new=lambda: 315590400)  # fix time for ZipFile.writestr()
    def test_repack_removed_bytes_between_files(self):
        """Should not remove bytes between local file entries."""
        for ii in ([0], [1], [2]):
            with self.subTest(removed=ii):
                # calculate the expected results
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                        for j, (file, data) in enumerate(self.test_files):
                            if j not in ii:
                                zh.writestr(file, data)
                            fh.write(b' dummy bytes ')
                            zh.start_dir = fh.tell()
                        expected_zinfos = list(zh.infolist())
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                with open(TESTFN, 'wb') as fh:
                    with zipfile.ZipFile(fh, 'w', self.compression) as zh:
                        for file, data in self.test_files:
                            zh.writestr(file, data)
                            fh.write(b' dummy bytes ')
                            zh.start_dir = fh.tell()
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    zinfos = [zh.remove(self.test_files[i][0]) for i in ii]
                    zh.repack(zinfos)

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    def test_repack_removed_bad_header_offset(self):
        """Should raise when provided ZipInfo objects has differing header offset."""
        for ii in ([0], [1], [2]):
            with self.subTest(removed=ii):
                self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a') as zh:
                    zinfos = [zh.remove(self.test_files[i][0]) for i in ii]
                    for zi in zinfos:
                        zi.header_offset += 1
                    with self.assertRaisesRegex(zipfile.BadZipFile, 'Bad magic number for file header'):
                        zh.repack(zinfos)

    def test_repack_removed_bad_header_offset2(self):
        """Should raise when provided ZipInfo objects has differing header offset."""
        for ii in ([1], [2]):
            with self.subTest(removed=ii):
                self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a') as zh:
                    zinfos = [zh.remove(self.test_files[i][0]) for i in ii]
                    for zi in zinfos:
                        zi.header_offset -= 1
                    with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                        zh.repack(zinfos)

    def test_repack_removed_bad_non_removed(self):
        """Should raise when provided ZipInfo objects are not removed."""
        for ii in ([0], [1], [2]):
            with self.subTest(removed=ii):
                self._prepare_zip_from_test_files(TESTFN, self.test_files)
                with zipfile.ZipFile(TESTFN, 'a') as zh:
                    zinfos = [zh.getinfo(self.test_files[i][0]) for i in ii]
                    with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                        zh.repack(zinfos)

    def test_repack_removed_prepended_bytes(self):
        for ii in ([], [0], [0, 1], [1], [2]):
            with self.subTest(remove=ii):
                # calculate the expected results
                test_files = [data for j, data in enumerate(self.test_files) if j not in ii]
                fz = io.BytesIO()
                self._prepare_zip_from_test_files(fz, test_files)
                fz.seek(0)
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'dummy ')
                    fh.write(fz.read())
                with zipfile.ZipFile(TESTFN) as zh:
                    expected_zinfos = list(zh.infolist())
                expected_size = os.path.getsize(TESTFN)

                # do the removal and check the result
                fz = io.BytesIO()
                self._prepare_zip_from_test_files(fz, self.test_files)
                fz.seek(0)
                with open(TESTFN, 'wb') as fh:
                    fh.write(b'dummy ')
                    fh.write(fz.read())
                with zipfile.ZipFile(TESTFN, 'a', self.compression) as zh:
                    zinfos = [zh.remove(self.test_files[i][0]) for i in ii]
                    zh.repack(zinfos)

                    # check infolist
                    self.assertEqual(
                        [comparable_zinfo(zi) for zi in zh.infolist()],
                        [comparable_zinfo(zi) for zi in expected_zinfos],
                    )

                # check file size
                self.assertEqual(os.path.getsize(TESTFN), expected_size)

                # make sure the zip file is still valid
                with zipfile.ZipFile(TESTFN) as zh:
                    self.assertIsNone(zh.testzip())

    @mock.patch.object(zipfile, '_ZipRepacker')
    def test_repack_closed(self, m_repack):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'a') as zh:
            zh.close()
            with self.assertRaises(ValueError):
                zh.repack()
        m_repack.assert_not_called()

    @mock.patch.object(zipfile, '_ZipRepacker')
    def test_repack_writing(self, m_repack):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'a') as zh:
            with zh.open('newfile.txt', 'w'):
                with self.assertRaises(ValueError):
                    zh.repack()
        m_repack.assert_not_called()

    @mock.patch.object(zipfile, '_ZipRepacker')
    def test_repack_reading(self, m_repack):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'a') as zh:
            with zh.open(self.test_files[0][0]):
                with self.assertRaises(ValueError):
                    zh.repack()
            m_repack.assert_not_called()
            # Allowed once the reading handle is closed.
            zh.repack()
        m_repack.assert_called_once()

    @mock.patch.object(zipfile, '_ZipRepacker')
    def test_repack_mode_r(self, m_repack):
        self._prepare_zip_from_test_files(TESTFN, self.test_files)
        with zipfile.ZipFile(TESTFN, 'r') as zh:
            with self.assertRaises(ValueError):
                zh.repack()
        m_repack.assert_not_called()

    @mock.patch.object(zipfile, '_ZipRepacker')
    def test_repack_mode_w(self, m_repack):
        with zipfile.ZipFile(TESTFN, 'w') as zh:
            with self.assertRaises(ValueError):
                zh.repack()
        m_repack.assert_not_called()

    @mock.patch.object(zipfile, '_ZipRepacker')
    def test_repack_mode_x(self, m_repack):
        with zipfile.ZipFile(TESTFN, 'x') as zh:
            with self.assertRaises(ValueError):
                zh.repack()
        m_repack.assert_not_called()

class StoredRepackTests(AbstractRepackTests, unittest.TestCase):
    compression = zipfile.ZIP_STORED

@requires_zlib()
class DeflateRepackTests(AbstractRepackTests, unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED

@requires_bz2()
class Bzip2RepackTests(AbstractRepackTests, unittest.TestCase):
    compression = zipfile.ZIP_BZIP2

@requires_lzma()
class LzmaRepackTests(AbstractRepackTests, unittest.TestCase):
    compression = zipfile.ZIP_LZMA

@requires_zstd()
class ZstdRepackTests(AbstractRepackTests, unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD

class OtherRepackTests(unittest.TestCase):
    def test_full_overlap_different_names(self):
        # see `test_full_overlap_different_names` in built-in test.test_zipfile
        data = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00b\xed'
            b'\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\d\x0b`P'
            b'K\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2'
            b'\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00aPK'
            b'\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00bPK\x05'
            b'\x06\x00\x00\x00\x00\x02\x00\x02\x00^\x00\x00\x00/\x00\x00'
            b'\x00\x00\x00'
        )

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack()

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            zi = zh.remove('a')
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack([zi])

        # local entry of 'a' should not be stripped (not found)
        fz = io.BytesIO(data)
        with zipfile.ZipFile(fz, 'a') as zh:
            zh.remove('a')
            zh.repack()

        expected = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00b\xed'
            b'\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\d\x0b`P'
            b'K\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2'
            b'\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00b'
            b'PK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00\x00/\x00'
            b'\x00\x00\x00\x00'
        )
        fz.seek(0)
        self.assertEqual(fz.read(), expected)

    def test_quoted_overlap(self):
        # see `test_quoted_overlap` in built-in test.test_zipfile
        data = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05Y\xfc'
            b'8\x044\x00\x00\x00(\x04\x00\x00\x01\x00\x00\x00a\x00'
            b'\x1f\x00\xe0\xffPK\x03\x04\x14\x00\x00\x00\x08\x00\xa0l'
            b'H\x05\xe2\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00'
            b'\x00\x00b\xed\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\'
            b'd\x0b`PK\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0'
            b'lH\x05Y\xfc8\x044\x00\x00\x00(\x04\x00\x00\x01'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
            b'\x00aPK\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0l'
            b'H\x05\xe2\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00$\x00\x00\x00'
            b'bPK\x05\x06\x00\x00\x00\x00\x02\x00\x02\x00^\x00\x00'
            b'\x00S\x00\x00\x00\x00\x00'
        )

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack()

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            zi = zh.remove('a')
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack([zi])

        # local entry of 'a' should not be stripped (no valid entry)
        fz = io.BytesIO(data)
        with zipfile.ZipFile(fz, 'a') as zh:
            zh.remove('a')
            zh.repack()

        expected = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05Y\xfc'
            b'8\x044\x00\x00\x00(\x04\x00\x00\x01\x00\x00\x00a\x00'
            b'\x1f\x00\xe0\xffPK\x03\x04\x14\x00\x00\x00\x08\x00\xa0l'
            b'H\x05\xe2\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00'
            b'\x00\x00b\xed\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\'
            b'd\x0b`PK\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0l'
            b'H\x05\xe2\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00$\x00\x00\x00'
            b'bPK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00'
            b'\x00S\x00\x00\x00\x00\x00'
        )
        fz.seek(0)
        self.assertEqual(fz.read(), expected)

    def test_partial_overlap_at_dd(self):
        # file 'a' has an unsigned data descriptor (whose information isn't
        # consistent with in central directory) that starts at the starting
        # position of file 'b'
        data = (
            b'PK\x03\x04\x14\x00\x08\x00\x00\x00\x00\x00!\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00acontent'
            b'PK\x03\x04\x14\x00\x00\x00\x00\x00\x00\x00!\x00\xa90\xc5\xfe'
            b'\x07\x00\x00\x00\x07\x00\x00\x00\x01\x00\x00\x00bcontent'
            b'PK\x01\x02\x14\x00\x14\x00\x08\x00\x00\x00\x00\x00!\x00'
            b'\xa90\xc5\xfe\x07\x00\x00\x00\x07\x00\x00\x00\x01\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x80\x01\x00\x00\x00\x00a'
            b'PK\x01\x02\x14\x00\x14\x00\x00\x00\x00\x00\x00\x00!\x00'
            b'\xa90\xc5\xfe\x07\x00\x00\x00\x07\x00\x00\x00\x01\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x80\x01&\x00\x00\x00b'
            b'PK\x05\x06\x00\x00\x00\x00\x02\x00\x02\x00^\x00\x00\x00L\x00'
            b'\x00\x00\x00\x00'
        )

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            zi = zh.getinfo('a')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 7)
            self.assertEqual(zi.file_size, 7)
            self.assertEqual(zi.flag_bits, 8)
            zi = zh.getinfo('b')
            self.assertEqual(zi.header_offset, 38)
            self.assertEqual(zi.compress_size, 7)
            self.assertEqual(zi.file_size, 7)
            self.assertEqual(zi.flag_bits, 0)
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack()

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            zi = zh.remove('a')
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack([zi])

        # local entry of 'a' should not be stripped (no valid entry)
        fz = io.BytesIO(data)
        with zipfile.ZipFile(fz, 'a') as zh:
            zh.remove('a')
            zh.repack()

        expected = (
            b'PK\x03\x04\x14\x00\x08\x00\x00\x00\x00\x00!\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00acontent'
            b'PK\x03\x04\x14\x00\x00\x00\x00\x00\x00\x00!\x00\xa90\xc5\xfe'
            b'\x07\x00\x00\x00\x07\x00\x00\x00\x01\x00\x00\x00bcontent'
            b'PK\x01\x02\x14\x00\x14\x00\x00\x00\x00\x00\x00\x00!\x00'
            b'\xa90\xc5\xfe\x07\x00\x00\x00\x07\x00\x00\x00\x01\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x80\x01&\x00\x00\x00b'
            b'PK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00\x00L\x00'
            b'\x00\x00\x00\x00'
        )
        fz.seek(0)
        self.assertEqual(fz.read(), expected)

    def test_overlap_with_central_dir(self):
        # see `test_overlap_with_central_dir` in built-in test.test_zipfile
        data = (
            b'PK\x01\x02\x14\x03\x14\x00\x00\x00\x08\x00G_|Z'
            b'\xe2\x1e8\xbb\x0b\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\xb4\x81\x00\x00\x00\x00aP'
            b'K\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00'
        )

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Bad magic number for file header'):
                zh.repack()

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            zi = zh.remove('a')
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Bad magic number for file header'):
                zh.repack([zi])

        # local entry of 'a' should not be stripped (not found)
        fz = io.BytesIO(data)
        with zipfile.ZipFile(fz, 'a') as zh:
            zh.remove('a')
            zh.repack()

        expected = (
            b'PK\x05\x06\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
            b'\x00\x00\x00\x00'
        )
        fz.seek(0)
        self.assertEqual(fz.read(), expected)

    def test_overlap_with_archive_comment(self):
        # see `test_overlap_with_archive_comment` in built-in test.test_zipfile
        data = (
            b'PK\x01\x02\x14\x03\x14\x00\x00\x00\x08\x00G_|Z'
            b'\xe2\x1e8\xbb\x0b\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\xb4\x81E\x00\x00\x00aP'
            b'K\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00\x00\x00'
            b'\x00\x00\x00*\x00'
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00G_|Z\xe2\x1e'
            b'8\xbb\x0b\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00aK'
            b'L\x1c\x05\xa3`\x14\x8cx\x00\x00'
        )

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack()

        with zipfile.ZipFile(io.BytesIO(data), 'a') as zh:
            zi = zh.remove('a')
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zh.repack([zi])

        # local entry of 'a' should not be stripped (not found)
        fz = io.BytesIO(data)
        with zipfile.ZipFile(fz, 'a') as zh:
            zh.remove('a')
            zh.repack()

        expected = (
            b'PK\x05\x06\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
            b'\x00\x00\x00*\x00'
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00G_|Z\xe2\x1e'
            b'8\xbb\x0b\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00aK'
            b'L\x1c\x05\xa3`\x14\x8cx\x00\x00'
        )
        fz.seek(0)
        self.assertEqual(fz.read(), expected)

class ZipRepackerTests(unittest.TestCase):
    def _generate_local_file_entry(self, arcname, raw_bytes,
                                   compression=zipfile.ZIP_STORED,
                                   force_zip64=False, dd=False, dd_sig=True):
        fz = io.BytesIO()
        f = Unseekable(fz) if dd else fz
        cm = (mock.patch.object(struct, 'pack', side_effect=struct_pack_no_dd_sig)
              if dd and not dd_sig else contextlib.nullcontext())
        with zipfile.ZipFile(f, 'w', compression=compression) as zh:
            with cm, zh.open(arcname, 'w', force_zip64=force_zip64) as fh:
                fh.write(raw_bytes)
            if dd:
                zi = zh.infolist()[0]
                self.assertTrue(zi.flag_bits & zipfile._MASK_USE_DATA_DESCRIPTOR,
                                f'data descriptor flag not set: {zi.filename}')
            fz.seek(0)
            return fz.read()

    def test_validate_local_file_entry_stored(self):
        self._test_validate_local_file_entry(method=zipfile.ZIP_STORED)

    @requires_zlib()
    def test_validate_local_file_entry_zlib(self):
        self._test_validate_local_file_entry(method=zipfile.ZIP_DEFLATED)

    @requires_bz2()
    def test_validate_local_file_entry_bz2(self):
        self._test_validate_local_file_entry(method=zipfile.ZIP_BZIP2)

    @requires_lzma()
    def test_validate_local_file_entry_lzma(self):
        self._test_validate_local_file_entry(method=zipfile.ZIP_LZMA)

    @requires_zstd()
    def test_validate_local_file_entry_zstd(self):
        self._test_validate_local_file_entry(method=zipfile.ZIP_ZSTANDARD)

    def _test_validate_local_file_entry(self, method):
        # strict_descriptor=False to exercise unsigned data descriptor scanning
        # (the default is strict_descriptor=True, tested separately below)
        repacker = zipfile._ZipRepacker(strict_descriptor=False)

        # basic
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        # offset
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_) + 1)
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        bytes_ = b'pre' + bytes_ + b'post'
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 3, len(bytes_) - 4)
        self.assertEqual(result, len(bytes_) - 7)
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 3, len(bytes_))
        self.assertEqual(result, len(bytes_) - 7)
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        # return None if no match at given offset
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 2, len(bytes_) - 4)
        self.assertEqual(result, None)
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 4, len(bytes_) - 4)
        self.assertEqual(result, None)
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        # return None if truncated local file header
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method)
        bytes_ = bytes_[:zipfile.sizeFileHeader - 1]
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, None)
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        # data descriptor
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method, dd=True)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_called_once_with(fz, 38, len(bytes_), False)
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        # data descriptor (unsigned)
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method, dd=True, dd_sig=False)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_called_once_with(fz, 38, len(bytes_), False)
        m_sddnsbd.assert_called_once_with(fz, 38, len(bytes_), False, method)
        if repacker._scan_data_descriptor_no_sig_by_decompression(fz, 38, len(bytes_), False, method):
            m_sddns.assert_not_called()
        else:
            m_sddns.assert_called_once_with(fz, 38, len(bytes_), False)

        # return None for data descriptor (unsigned) if `strict_descriptor=True`
        repacker = zipfile._ZipRepacker(strict_descriptor=True)
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method, dd=True, dd_sig=False)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, None)
        m_sdd.assert_called_once_with(fz, 38, len(bytes_), False)
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

    def test_validate_local_file_entry_zip64_stored(self):
        self._test_validate_local_file_entry_zip64(method=zipfile.ZIP_STORED)

    @requires_zlib()
    def test_validate_local_file_entry_zip64_zlib(self):
        self._test_validate_local_file_entry_zip64(method=zipfile.ZIP_DEFLATED)

    @requires_bz2()
    def test_validate_local_file_entry_zip64_bz2(self):
        self._test_validate_local_file_entry_zip64(method=zipfile.ZIP_BZIP2)

    @requires_lzma()
    def test_validate_local_file_entry_zip64_lzma(self):
        self._test_validate_local_file_entry_zip64(method=zipfile.ZIP_LZMA)

    @requires_zstd()
    def test_validate_local_file_entry_zip64_zstd(self):
        self._test_validate_local_file_entry_zip64(method=zipfile.ZIP_ZSTANDARD)

    def _test_validate_local_file_entry_zip64(self, method):
        # strict_descriptor=False to exercise unsigned data descriptor scanning
        # (the default is strict_descriptor=True, tested separately below)
        repacker = zipfile._ZipRepacker(strict_descriptor=False)

        # zip64
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method, force_zip64=True)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_not_called()
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        # data descriptor + zip64
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method, force_zip64=True, dd=True)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_called_once_with(fz, 58, len(bytes_), True)
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

        # data descriptor (unsigned) + zip64
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method, force_zip64=True, dd=True, dd_sig=False)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_called_once_with(fz, 58, len(bytes_), True)
        m_sddnsbd.assert_called_once_with(fz, 58, len(bytes_), True, method)
        if repacker._scan_data_descriptor_no_sig_by_decompression(fz, 58, len(bytes_), True, method):
            m_sddns.assert_not_called()
        else:
            m_sddns.assert_called_once_with(fz, 58, len(bytes_), True)

        # return None for data descriptor (unsigned) if `strict_descriptor=True`
        repacker = zipfile._ZipRepacker(strict_descriptor=True)
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', compression=method, force_zip64=True, dd=True, dd_sig=False)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, None)
        m_sdd.assert_called_once_with(fz, 58, len(bytes_), True)
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

    def test_validate_local_file_entry_overshoot(self):
        """A header whose compress_size points past end_offset is rejected."""
        repacker = zipfile._ZipRepacker()

        bytes_ = self._generate_local_file_entry('file.txt', b'dummy')
        fz = io.BytesIO(bytes_)
        # exact fit at end_offset is accepted
        self.assertEqual(
            repacker._validate_local_file_entry(fz, 0, len(bytes_)),
            len(bytes_),
        )
        # one byte short: entry would extend past end_offset
        self.assertIsNone(
            repacker._validate_local_file_entry(fz, 0, len(bytes_) - 1),
        )

        # zip64 extra supplying the oversized compress_size
        bytes_ = self._generate_local_file_entry(
            'file.txt', b'dummy', force_zip64=True)
        fz = io.BytesIO(bytes_)
        self.assertEqual(
            repacker._validate_local_file_entry(fz, 0, len(bytes_)),
            len(bytes_),
        )
        self.assertIsNone(
            repacker._validate_local_file_entry(fz, 0, len(bytes_) - 1),
        )

    def test_validate_local_file_entry_encrypted(self):
        # strict_descriptor=False to exercise unsigned data descriptor scanning
        # of an encrypted entry (the default strict_descriptor=True is tested below)
        repacker = zipfile._ZipRepacker(strict_descriptor=False)

        bytes_ = (
            b'PK\x03\x04'
            b'\x14\x00'
            b'\x09\x00'
            b'\x08\x00'
            b'\xAB\x28'
            b'\xD2\x5A'
            b'\x00\x00\x00\x00'
            b'\x00\x00\x00\x00'
            b'\x00\x00\x00\x00'
            b'\x08\x00'
            b'\x00\x00'
            b'file.txt'
            b'\x97\xF1\x83\x34\x9D\xC4\x8C\xD3\xED\x79\x8C\xA2\xBB\x49\xFF\x1B\x89'
            b'\x3F\xF2\xF4\x4F'
            b'\x11\x00\x00\x00'
            b'\x05\x00\x00\x00'
        )
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, len(bytes_))
        m_sdd.assert_called_once_with(fz, 38, len(bytes_), False)
        m_sddnsbd.assert_not_called()
        m_sddns.assert_called_once_with(fz, 38, len(bytes_), False)

        # return None for the unsigned data descriptor if `strict_descriptor=True`
        repacker = zipfile._ZipRepacker(strict_descriptor=True)
        fz = io.BytesIO(bytes_)
        with mock.patch.object(repacker, '_scan_data_descriptor',
                               wraps=repacker._scan_data_descriptor) as m_sdd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig_by_decompression',
                               wraps=repacker._scan_data_descriptor_no_sig_by_decompression) as m_sddnsbd, \
             mock.patch.object(repacker, '_scan_data_descriptor_no_sig',
                               wraps=repacker._scan_data_descriptor_no_sig) as m_sddns:
            result = repacker._validate_local_file_entry(fz, 0, len(bytes_))
        self.assertEqual(result, None)
        m_sdd.assert_called_once_with(fz, 38, len(bytes_), False)
        m_sddnsbd.assert_not_called()
        m_sddns.assert_not_called()

    def test_iter_scan_signature(self):
        bytes_ = b'sig__sig__sig__sig'
        ln = len(bytes_)
        fp = io.BytesIO(bytes_)
        repacker = zipfile._ZipRepacker()

        # basic
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 0, ln)),
            [0, 5, 10, 15],
        )

        # start_offset
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 1, ln)),
            [5, 10, 15],
        )
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 6, ln)),
            [10, 15],
        )
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 16, ln)),
            [],
        )

        # end_offset
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 0, ln - 1)),
            [0, 5, 10],
        )
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 0, ln - 6)),
            [0, 5],
        )

        # chunk_size
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 0, ln, 3)),
            [0, 5, 10, 15],
        )
        self.assertEqual(
            list(repacker._iter_scan_signature(fp, b'sig', 0, ln, 1)),
            [0, 5, 10, 15],
        )

    def test_scan_data_descriptor(self):
        repacker = zipfile._ZipRepacker()

        sig = zipfile._DD_SIGNATURE
        raw_bytes = comp_bytes = b'dummy'
        raw_len = comp_len = len(raw_bytes)
        raw_crc = zipfile.crc32(raw_bytes)

        # basic
        bytes_ = comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            (raw_crc, comp_len, raw_len, 16),
        )

        # return None if no signature
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        # return None if compressed size not match
        bytes_ = comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len + 1, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        bytes_ = comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len - 1, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        bytes_ = b'1' + comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        bytes_ = comp_bytes[1:] + struct.pack('<4L', sig, raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        # zip64
        bytes_ = comp_bytes + struct.pack('<2L2Q', sig, raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), True),
            (raw_crc, comp_len, raw_len, 24),
        )

        # offset
        bytes_ = comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 1, len(bytes_), False),
            None,
        )

        bytes_ = b'123' + comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 3, len(bytes_), False),
            (raw_crc, comp_len, raw_len, 16),
        )

        # end_offset
        bytes_ = comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_) - 1, False),
            None,
        )

        bytes_ = comp_bytes + struct.pack('<4L', sig, raw_crc, comp_len, raw_len) + b'123'
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_) - 3, False),
            (raw_crc, comp_len, raw_len, 16),
        )
        self.assertEqual(
            repacker._scan_data_descriptor(io.BytesIO(bytes_), 0, len(bytes_), False),
            (raw_crc, comp_len, raw_len, 16),
        )

    def test_scan_data_descriptor_no_sig(self):
        repacker = zipfile._ZipRepacker()

        raw_bytes = comp_bytes = b'dummy'
        raw_len = comp_len = len(raw_bytes)
        raw_crc = zipfile.crc32(raw_bytes)

        # basic
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False),
            (raw_crc, comp_len, raw_len, 12),
        )

        # return None if compressed size not match
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len + 1, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len - 1, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        bytes_ = b'1' + comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        bytes_ = comp_bytes[1:] + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False),
            None,
        )

        # zip64
        bytes_ = comp_bytes + struct.pack('<L2Q', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), True),
            (raw_crc, comp_len, raw_len, 20),
        )

        # offset
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 1, len(bytes_), False),
            None,
        )

        bytes_ = b'123' + comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 3, len(bytes_), False),
            (raw_crc, comp_len, raw_len, 12),
        )

        # end_offset
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_) - 1, False),
            None,
        )

        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len) + b'123'
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_) - 3, False),
            (raw_crc, comp_len, raw_len, 12),
        )
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False),
            (raw_crc, comp_len, raw_len, 12),
        )

        # chunk_size
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False, 12),
            (raw_crc, comp_len, raw_len, 12),
        )
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig(io.BytesIO(bytes_), 0, len(bytes_), False, 1),
            (raw_crc, comp_len, raw_len, 12),
        )

    def test_scan_data_descriptor_no_sig_by_decompression_stored(self):
        self._test_scan_data_descriptor_no_sig_by_decompression_invalid(zipfile.ZIP_STORED)

    @requires_zlib()
    def test_scan_data_descriptor_no_sig_by_decompression_zlib(self):
        self._test_scan_data_descriptor_no_sig_by_decompression(zipfile.ZIP_DEFLATED)

    @requires_bz2()
    def test_scan_data_descriptor_no_sig_by_decompression_bz2(self):
        self._test_scan_data_descriptor_no_sig_by_decompression(zipfile.ZIP_BZIP2)

    @requires_lzma()
    def test_scan_data_descriptor_no_sig_by_decompression_lzma(self):
        self._test_scan_data_descriptor_no_sig_by_decompression(zipfile.ZIP_LZMA)

    @requires_zstd()
    def test_scan_data_descriptor_no_sig_by_decompression_zstd(self):
        self._test_scan_data_descriptor_no_sig_by_decompression(zipfile.ZIP_ZSTANDARD)

    def test_scan_data_descriptor_no_sig_by_decompression_unknown(self):
        method = 1024  # simulate an unknown method
        self._test_scan_data_descriptor_no_sig_by_decompression_invalid(method)

    def _test_scan_data_descriptor_no_sig_by_decompression(self, method):
        repacker = zipfile._ZipRepacker()

        raw_bytes = b'dummy'
        raw_len = len(raw_bytes)
        raw_crc = zipfile.crc32(raw_bytes)

        compressor = zipfile._get_compressor(method)
        comp_bytes = compressor.compress(raw_bytes)
        comp_bytes += compressor.flush()
        comp_len = len(comp_bytes)

        # basic
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_), False, method),
            (raw_crc, comp_len, raw_len, 12),
        )

        # return None if data length < DD signature
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, 11, False, method),
            None,
        )

        # return None if compressed size not match
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len + 1, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_), False, method),
            None,
        )

        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len - 1, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_), False, method),
            None,
        )

        # zip64
        bytes_ = comp_bytes + struct.pack('<L2Q', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_), True, method),
            (raw_crc, comp_len, raw_len, 20),
        )

        # offset
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 1, len(bytes_), False, method),
            None,
        )

        bytes_ = b'123' + comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 3, len(bytes_), False, method),
            (raw_crc, comp_len, raw_len, 12),
        )

        # end_offset
        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len)
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_) - 1, False, method),
            None,
        )

        bytes_ = comp_bytes + struct.pack('<3L', raw_crc, comp_len, raw_len) + b'123'
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_) - 3, False, method),
            (raw_crc, comp_len, raw_len, 12),
        )
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_), False, method),
            (raw_crc, comp_len, raw_len, 12),
        )

    def _test_scan_data_descriptor_no_sig_by_decompression_invalid(self, method):
        repacker = zipfile._ZipRepacker()

        bytes_ = b'dummy'
        self.assertEqual(
            repacker._scan_data_descriptor_no_sig_by_decompression(
                io.BytesIO(bytes_), 0, len(bytes_), False, method),
            False,
        )

    @requires_zlib()
    def test_trace_compressed_block_end_zlib(self):
        import zlib
        self._test_trace_compressed_block_end(zipfile.ZIP_DEFLATED, zlib.error)

    @requires_bz2()
    def test_trace_compressed_block_end_bz2(self):
        self._test_trace_compressed_block_end(zipfile.ZIP_BZIP2, OSError)

    @requires_lzma()
    def test_trace_compressed_block_end_lzma(self):
        self._test_trace_compressed_block_end(zipfile.ZIP_LZMA, EOFError)

    @requires_zstd()
    def test_trace_compressed_block_end_zstd(self):
        import compression.zstd
        self._test_trace_compressed_block_end(zipfile.ZIP_ZSTANDARD, compression.zstd.ZstdError)

    def _test_trace_compressed_block_end(self, method, exc_cls):
        repacker = zipfile._ZipRepacker()

        compressor = zipfile._get_compressor(method)

        comp_bytes = compressor.compress(b'dummy')
        comp_bytes += compressor.flush()
        comp_len = len(comp_bytes)

        # basic
        decompressor = zipfile._get_decompressor(method)
        bytes_ = comp_bytes
        self.assertEqual(
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 0, len(bytes_), decompressor),
            comp_len,
        )

        # offset
        decompressor = zipfile._get_decompressor(method)
        bytes_ = comp_bytes
        with self.assertRaises(exc_cls):
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 1, len(bytes_), decompressor)

        decompressor = zipfile._get_decompressor(method)
        bytes_ = b'123' + comp_bytes
        with self.assertRaises(exc_cls):
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 0, len(bytes_), decompressor)

        decompressor = zipfile._get_decompressor(method)
        bytes_ = b'123' + comp_bytes
        self.assertEqual(
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 3, len(bytes_), decompressor),
            comp_len + 3,
        )

        # end_offset
        decompressor = zipfile._get_decompressor(method)
        bytes_ = comp_bytes
        with self.assertRaises(EOFError):
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 0, len(bytes_) - 1, decompressor)

        decompressor = zipfile._get_decompressor(method)
        bytes_ = comp_bytes + b'123'
        self.assertEqual(
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 0, len(bytes_) - 3, decompressor),
            comp_len,
        )

        # chunk_size
        decompressor = zipfile._get_decompressor(method)
        bytes_ = comp_bytes
        self.assertEqual(
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 0, len(bytes_), decompressor, 16),
            comp_len,
        )

        decompressor = zipfile._get_decompressor(method)
        bytes_ = comp_bytes
        self.assertEqual(
            repacker._trace_compressed_block_end(io.BytesIO(bytes_), 0, len(bytes_), decompressor, 1),
            comp_len,
        )

    def test_calc_local_file_entry_size(self):
        repacker = zipfile._ZipRepacker()

        # basic
        fz = io.BytesIO()
        with zipfile.ZipFile(fz, 'w') as zh:
            with zh.open('file.txt', 'w') as fh:
                fh.write(b'dummy')
            zi = zh.infolist()[-1]

        self.assertEqual(
            repacker._calc_local_file_entry_size(fz, zi),
            43,
        )

        # data descriptor
        fz = io.BytesIO()
        with zipfile.ZipFile(Unseekable(fz), 'w') as zh:
            with zh.open('file.txt', 'w') as fh:
                fh.write(b'dummy')
            zi = zh.infolist()[-1]

        self.assertEqual(
            repacker._calc_local_file_entry_size(fz, zi),
            59,
        )

        # data descriptor (unsigned)
        fz = io.BytesIO()
        with zipfile.ZipFile(Unseekable(fz), 'w') as zh:
            with mock.patch.object(struct, 'pack', side_effect=struct_pack_no_dd_sig), \
                 zh.open('file.txt', 'w') as fh:
                fh.write(b'dummy')
            zi = zh.infolist()[-1]

        self.assertEqual(
            repacker._calc_local_file_entry_size(fz, zi),
            55,
        )

    def test_calc_local_file_entry_size_zip64(self):
        repacker = zipfile._ZipRepacker()

        # zip64
        fz = io.BytesIO()
        with zipfile.ZipFile(fz, 'w') as zh:
            with zh.open('file.txt', 'w', force_zip64=True) as fh:
                fh.write(b'dummy')
            zi = zh.infolist()[-1]

        self.assertEqual(
            repacker._calc_local_file_entry_size(fz, zi),
            63,
        )

        # data descriptor + zip64
        fz = io.BytesIO()
        with zipfile.ZipFile(Unseekable(fz), 'w') as zh:
            with zh.open('file.txt', 'w', force_zip64=True) as fh:
                fh.write(b'dummy')
            zi = zh.infolist()[-1]

        self.assertEqual(
            repacker._calc_local_file_entry_size(fz, zi),
            87,
        )

        # data descriptor (unsigned) + zip64
        fz = io.BytesIO()
        with zipfile.ZipFile(Unseekable(fz), 'w') as zh:
            with mock.patch.object(struct, 'pack', side_effect=struct_pack_no_dd_sig), \
                 zh.open('file.txt', 'w', force_zip64=True) as fh:
                fh.write(b'dummy')
            zi = zh.infolist()[-1]

        self.assertEqual(
            repacker._calc_local_file_entry_size(fz, zi),
            83,
        )

    def test_copy_bytes(self):
        repacker = zipfile._ZipRepacker()

        fp = io.BytesIO(b'abc123')
        repacker._copy_bytes(fp, 0, 3, 3)
        self.assertEqual(fp.getvalue(), b'abcabc')

        fp = io.BytesIO(b'abc123')
        repacker._copy_bytes(fp, 3, 0, 3)
        self.assertEqual(fp.getvalue(), b'123123')

        fp = io.BytesIO(b'abc123')
        repacker._copy_bytes(fp, 0, 4, 3)
        self.assertEqual(fp.getvalue(), b'abc1abc')

        fp = io.BytesIO(b'abc123')
        repacker._copy_bytes(fp, 0, 10, 3)
        self.assertEqual(fp.getvalue(), b'abc123\x00\x00\x00\x00abc')

        fp = io.BytesIO(b'abc123')
        repacker._copy_bytes(fp, 0, 3, 2)
        self.assertEqual(fp.getvalue(), b'abcab3')

        # check chunk_size
        repacker = zipfile._ZipRepacker(chunk_size=6)
        fp = io.BytesIO(b'abcdef123456')
        with mock.patch.object(fp, 'read', wraps=fp.read) as m_read:
            repacker._copy_bytes(fp, 0, 12, 6)
        self.assertEqual(fp.getvalue(), b'abcdef123456abcdef')
        m_read.assert_called_once_with(6)

        repacker = zipfile._ZipRepacker(chunk_size=3)
        fp = io.BytesIO(b'abcdef123456')
        with mock.patch.object(fp, 'read', wraps=fp.read) as m_read:
            repacker._copy_bytes(fp, 0, 12, 6)
        self.assertEqual(fp.getvalue(), b'abcdef123456abcdef')
        self.assertEqual(m_read.mock_calls, [mock.call(3), mock.call(3)])

        repacker = zipfile._ZipRepacker(chunk_size=1)
        fp = io.BytesIO(b'abcdef123456')
        with mock.patch.object(fp, 'read', wraps=fp.read) as m_read:
            repacker._copy_bytes(fp, 0, 12, 6)
        self.assertEqual(fp.getvalue(), b'abcdef123456abcdef')
        self.assertEqual(m_read.mock_calls, [
            mock.call(1), mock.call(1), mock.call(1), mock.call(1), mock.call(1), mock.call(1)])

    def test_copy_bytes_short_read(self):
        """Raise rather than loop forever if EOF is hit before size bytes."""
        repacker = zipfile._ZipRepacker()
        fp = io.BytesIO(b'abc123')
        with self.assertRaises(zipfile.BadZipFile):
            repacker._copy_bytes(fp, 0, 0, 100)


class PyZipFileTests(unittest.TestCase):
    def assertCompiledIn(self, name, namelist):
        if name + 'o' not in namelist:
            self.assertIn(name + 'c', namelist)

    def requiresWriteAccess(self, path):
        # effective_ids unavailable on windows
        if not os.access(path, os.W_OK,
                         effective_ids=os.access in os.supports_effective_ids):
            self.skipTest('requires write access to the installed location')
        filename = os.path.join(path, 'test_zipfile.try')
        try:
            fd = os.open(filename, os.O_WRONLY | os.O_CREAT)
            os.close(fd)
        except Exception:
            self.skipTest('requires write access to the installed location')
        unlink(filename)

    def test_write_pyfile(self):
        self.requiresWriteAccess(os.path.dirname(__file__))
        with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
            fn = __file__
            if fn.endswith('.pyc'):
                path_split = fn.split(os.sep)
                if os.altsep is not None:
                    path_split.extend(fn.split(os.altsep))
                if '__pycache__' in path_split:
                    fn = importlib.util.source_from_cache(fn)
                else:
                    fn = fn[:-1]

            zipfp.writepy(fn)

            bn = os.path.basename(fn)
            self.assertNotIn(bn, zipfp.namelist())
            self.assertCompiledIn(bn, zipfp.namelist())

        with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
            fn = __file__
            if fn.endswith('.pyc'):
                fn = fn[:-1]

            zipfp.writepy(fn, "testpackage")

            bn = "%s/%s" % ("testpackage", os.path.basename(fn))
            self.assertNotIn(bn, zipfp.namelist())
            self.assertCompiledIn(bn, zipfp.namelist())

    def test_write_python_package(self):
        import email
        packagedir = os.path.dirname(email.__file__)
        self.requiresWriteAccess(packagedir)

        with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
            zipfp.writepy(packagedir)

            # Check for a couple of modules at different levels of the
            # hierarchy
            names = zipfp.namelist()
            self.assertCompiledIn('email/__init__.py', names)
            self.assertCompiledIn('email/mime/text.py', names)

    def test_write_filtered_python_package(self):
        import test
        packagedir = os.path.dirname(test.__file__)
        self.requiresWriteAccess(packagedir)

        with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:

            # first make sure that the test folder gives error messages
            # (on the badsyntax_... files)
            with captured_stdout() as reportSIO:
                zipfp.writepy(packagedir)
            reportStr = reportSIO.getvalue()
            self.assertTrue('SyntaxError' in reportStr)

            # then check that the filter works on the whole package
            with captured_stdout() as reportSIO:
                zipfp.writepy(packagedir, filterfunc=lambda whatever: False)
            reportStr = reportSIO.getvalue()
            self.assertTrue('SyntaxError' not in reportStr)

            # then check that the filter works on individual files
            def filter(path):
                return not os.path.basename(path).startswith("bad")
            with captured_stdout() as reportSIO, self.assertWarns(UserWarning):
                zipfp.writepy(packagedir, filterfunc=filter)
            reportStr = reportSIO.getvalue()
            if reportStr:
                print(reportStr)
            self.assertTrue('SyntaxError' not in reportStr)

    def test_write_with_optimization(self):
        import email
        packagedir = os.path.dirname(email.__file__)
        self.requiresWriteAccess(packagedir)
        optlevel = 1 if __debug__ else 0
        ext = '.pyc'

        with TemporaryFile() as t, \
             zipfile.PyZipFile(t, "w", optimize=optlevel) as zipfp:
            zipfp.writepy(packagedir)

            names = zipfp.namelist()
            self.assertIn('email/__init__' + ext, names)
            self.assertIn('email/mime/text' + ext, names)

    def test_write_python_directory(self):
        os.mkdir(TESTFN2)
        try:
            with open(os.path.join(TESTFN2, "mod1.py"), "w", encoding='utf-8') as fp:
                fp.write("print(42)\n")

            with open(os.path.join(TESTFN2, "mod2.py"), "w", encoding='utf-8') as fp:
                fp.write("print(42 * 42)\n")

            with open(os.path.join(TESTFN2, "mod2.txt"), "w", encoding='utf-8') as fp:
                fp.write("bla bla bla\n")

            with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
                zipfp.writepy(TESTFN2)

                names = zipfp.namelist()
                self.assertCompiledIn('mod1.py', names)
                self.assertCompiledIn('mod2.py', names)
                self.assertNotIn('mod2.txt', names)

        finally:
            rmtree(TESTFN2)

    def test_write_python_directory_filtered(self):
        os.mkdir(TESTFN2)
        try:
            with open(os.path.join(TESTFN2, "mod1.py"), "w", encoding='utf-8') as fp:
                fp.write("print(42)\n")

            with open(os.path.join(TESTFN2, "mod2.py"), "w", encoding='utf-8') as fp:
                fp.write("print(42 * 42)\n")

            with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
                zipfp.writepy(TESTFN2, filterfunc=lambda fn:
                                                  not fn.endswith('mod2.py'))

                names = zipfp.namelist()
                self.assertCompiledIn('mod1.py', names)
                self.assertNotIn('mod2.py', names)

        finally:
            rmtree(TESTFN2)

    def test_write_non_pyfile(self):
        with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
            with open(TESTFN, 'w', encoding='utf-8') as f:
                f.write('most definitely not a python file')
            self.assertRaises(RuntimeError, zipfp.writepy, TESTFN)
            unlink(TESTFN)

    def test_write_pyfile_bad_syntax(self):
        os.mkdir(TESTFN2)
        try:
            with open(os.path.join(TESTFN2, "mod1.py"), "w", encoding='utf-8') as fp:
                fp.write("Bad syntax in python file\n")

            with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
                # syntax errors are printed to stdout
                with captured_stdout() as s:
                    zipfp.writepy(os.path.join(TESTFN2, "mod1.py"))

                self.assertIn("SyntaxError", s.getvalue())

                # as it will not have compiled the python file, it will
                # include the .py file not .pyc
                names = zipfp.namelist()
                self.assertIn('mod1.py', names)
                self.assertNotIn('mod1.pyc', names)

        finally:
            rmtree(TESTFN2)

    def test_write_pathlike(self):
        os.mkdir(TESTFN2)
        try:
            with open(os.path.join(TESTFN2, "mod1.py"), "w", encoding='utf-8') as fp:
                fp.write("print(42)\n")

            with TemporaryFile() as t, zipfile.PyZipFile(t, "w") as zipfp:
                zipfp.writepy(FakePath(os.path.join(TESTFN2, "mod1.py")))
                names = zipfp.namelist()
                self.assertCompiledIn('mod1.py', names)
        finally:
            rmtree(TESTFN2)


class ExtractTests(unittest.TestCase):

    def make_test_file(self):
        with zipfile.ZipFile(TESTFN2, "w", zipfile.ZIP_STORED) as zipfp:
            for fpath, fdata in SMALL_TEST_DATA:
                zipfp.writestr(fpath, fdata)

    def test_extract(self):
        with temp_cwd():
            self.make_test_file()
            with zipfile.ZipFile(TESTFN2, "r") as zipfp:
                for fpath, fdata in SMALL_TEST_DATA:
                    writtenfile = zipfp.extract(fpath)

                    # make sure it was written to the right place
                    correctfile = os.path.join(os.getcwd(), fpath)
                    correctfile = os.path.normpath(correctfile)

                    self.assertEqual(writtenfile, correctfile)

                    # make sure correct data is in correct file
                    with open(writtenfile, "rb") as f:
                        self.assertEqual(fdata.encode(), f.read())

                    unlink(writtenfile)

    def _test_extract_with_target(self, target):
        self.make_test_file()
        with zipfile.ZipFile(TESTFN2, "r") as zipfp:
            for fpath, fdata in SMALL_TEST_DATA:
                writtenfile = zipfp.extract(fpath, target)

                # make sure it was written to the right place
                correctfile = os.path.join(target, fpath)
                correctfile = os.path.normpath(correctfile)
                self.assertTrue(os.path.samefile(writtenfile, correctfile), (writtenfile, target))

                # make sure correct data is in correct file
                with open(writtenfile, "rb") as f:
                    self.assertEqual(fdata.encode(), f.read())

                unlink(writtenfile)

        unlink(TESTFN2)

    def test_extract_with_target(self):
        with temp_dir() as extdir:
            self._test_extract_with_target(extdir)

    def test_extract_with_target_pathlike(self):
        with temp_dir() as extdir:
            self._test_extract_with_target(FakePath(extdir))

    def test_extract_all(self):
        with temp_cwd():
            self.make_test_file()
            with zipfile.ZipFile(TESTFN2, "r") as zipfp:
                zipfp.extractall()
                for fpath, fdata in SMALL_TEST_DATA:
                    outfile = os.path.join(os.getcwd(), fpath)

                    with open(outfile, "rb") as f:
                        self.assertEqual(fdata.encode(), f.read())

                    unlink(outfile)

    def _test_extract_all_with_target(self, target):
        self.make_test_file()
        with zipfile.ZipFile(TESTFN2, "r") as zipfp:
            zipfp.extractall(target)
            for fpath, fdata in SMALL_TEST_DATA:
                outfile = os.path.join(target, fpath)

                with open(outfile, "rb") as f:
                    self.assertEqual(fdata.encode(), f.read())

                unlink(outfile)

        unlink(TESTFN2)

    def test_extract_all_with_target(self):
        with temp_dir() as extdir:
            self._test_extract_all_with_target(extdir)

    def test_extract_all_with_target_pathlike(self):
        with temp_dir() as extdir:
            self._test_extract_all_with_target(FakePath(extdir))

    def check_file(self, filename, content):
        self.assertTrue(os.path.isfile(filename))
        with open(filename, 'rb') as f:
            self.assertEqual(f.read(), content)

    def test_sanitize_windows_name(self):
        san = zipfile.ZipFile._sanitize_windows_name
        # Passing pathsep in allows this test to work regardless of platform.
        self.assertEqual(san(r',,?,C:,foo,bar/z', ','), r'_,C_,foo,bar/z')
        self.assertEqual(san(r'a\b,c<d>e|f"g?h*i', ','), r'a\b,c_d_e_f_g_h_i')
        self.assertEqual(san('../../foo../../ba..r', '/'), r'foo/ba..r')
        self.assertEqual(san('  /  /foo  /  /ba  r', '/'), r'foo/ba  r')
        self.assertEqual(san(' . /. /foo ./ . /. ./ba .r', '/'), r'foo/ba .r')

    def test_extract_hackers_arcnames_common_cases(self):
        common_hacknames = [
            ('../foo/bar', 'foo/bar'),
            ('foo/../bar', 'foo/bar'),
            ('foo/../../bar', 'foo/bar'),
            ('foo/bar/..', 'foo/bar'),
            ('./../foo/bar', 'foo/bar'),
            ('/foo/bar', 'foo/bar'),
            ('/foo/../bar', 'foo/bar'),
            ('/foo/../../bar', 'foo/bar'),
        ]
        self._test_extract_hackers_arcnames(common_hacknames)

    @unittest.skipIf(os.path.sep != '\\', 'Requires \\ as path separator.')
    def test_extract_hackers_arcnames_windows_only(self):
        """Test combination of path fixing and windows name sanitization."""
        windows_hacknames = [
            (r'..\foo\bar', 'foo/bar'),
            (r'..\/foo\/bar', 'foo/bar'),
            (r'foo/\..\/bar', 'foo/bar'),
            (r'foo\/../\bar', 'foo/bar'),
            (r'C:foo/bar', 'foo/bar'),
            (r'C:/foo/bar', 'foo/bar'),
            (r'C://foo/bar', 'foo/bar'),
            (r'C:\foo\bar', 'foo/bar'),
            (r'//conky/mountpoint/foo/bar', 'foo/bar'),
            (r'\\conky\mountpoint\foo\bar', 'foo/bar'),
            (r'///conky/mountpoint/foo/bar', 'mountpoint/foo/bar'),
            (r'\\\conky\mountpoint\foo\bar', 'mountpoint/foo/bar'),
            (r'//conky//mountpoint/foo/bar', 'mountpoint/foo/bar'),
            (r'\\conky\\mountpoint\foo\bar', 'mountpoint/foo/bar'),
            (r'//?/C:/foo/bar', 'foo/bar'),
            (r'\\?\C:\foo\bar', 'foo/bar'),
            (r'C:/../C:/foo/bar', 'C_/foo/bar'),
            (r'a:b\c<d>e|f"g?h*i', 'b/c_d_e_f_g_h_i'),
            ('../../foo../../ba..r', 'foo/ba..r'),
        ]
        self._test_extract_hackers_arcnames(windows_hacknames)

    @unittest.skipIf(os.path.sep != '/', r'Requires / as path separator.')
    def test_extract_hackers_arcnames_posix_only(self):
        posix_hacknames = [
            ('//foo/bar', 'foo/bar'),
            ('../../foo../../ba..r', 'foo../ba..r'),
            (r'foo/..\bar', r'foo/..\bar'),
        ]
        self._test_extract_hackers_arcnames(posix_hacknames)

    def _test_extract_hackers_arcnames(self, hacknames):
        for arcname, fixedname in hacknames:
            content = b'foobar' + arcname.encode()
            with zipfile.ZipFile(TESTFN2, 'w', zipfile.ZIP_STORED) as zipfp:
                zinfo = zipfile.ZipInfo()
                # preserve backslashes
                zinfo.filename = arcname
                zinfo.external_attr = 0o600 << 16
                zipfp.writestr(zinfo, content)

            arcname = arcname.replace(os.sep, "/")
            targetpath = os.path.join('target', 'subdir', 'subsub')
            correctfile = os.path.join(targetpath, *fixedname.split('/'))

            with zipfile.ZipFile(TESTFN2, 'r') as zipfp:
                writtenfile = zipfp.extract(arcname, targetpath)
                self.assertEqual(writtenfile, correctfile,
                                 msg='extract %r: %r != %r' %
                                 (arcname, writtenfile, correctfile))
            self.check_file(correctfile, content)
            rmtree('target')

            with zipfile.ZipFile(TESTFN2, 'r') as zipfp:
                zipfp.extractall(targetpath)
            self.check_file(correctfile, content)
            rmtree('target')

            correctfile = os.path.join(os.getcwd(), *fixedname.split('/'))

            with zipfile.ZipFile(TESTFN2, 'r') as zipfp:
                writtenfile = zipfp.extract(arcname)
                self.assertEqual(writtenfile, correctfile,
                                 msg="extract %r" % arcname)
            self.check_file(correctfile, content)
            rmtree(fixedname.split('/')[0])

            with zipfile.ZipFile(TESTFN2, 'r') as zipfp:
                zipfp.extractall()
            self.check_file(correctfile, content)
            rmtree(fixedname.split('/')[0])

            unlink(TESTFN2)


class ExtractorTests(unittest.TestCase):
    test_data = [
        ('folder1/', b'', (1990, 1, 2, 0, 0, 0), (0o47777 << 16) | 0x10),
        ('folder1/file1.txt', b'qawsedrftg', (1990, 2, 2, 0, 0, 0), 0o106642 << 16),
        ('implicit_folder/file2.txt', b'azsxdcfvgb', (1990, 3, 2, 0, 0, 0), 0o100246 << 16),
    ]

    @classmethod
    def setUpClass(cls):
        os.mkdir(TESTFNDIR)
        cls.dmode = os.stat(TESTFNDIR).st_mode
        rmtree(TESTFNDIR)

        with open(TESTFN, 'wb'):
            pass
        cls.fmode = os.stat(TESTFN).st_mode
        unlink(TESTFN)

    def setUp(self):
        os.mkdir(TESTFNDIR)

    def tearDown(self):
        unlink(TESTFN)
        rmtree(TESTFNDIR)

    def make_test_archive(self, data):
        with zipfile.ZipFile(TESTFN, 'w') as zipfp:
            for filename, content, dt, ext_attr in data:
                zinfo = zipfile.ZipInfo(filename, dt)
                zinfo.external_attr = ext_attr
                zipfp.writestr(zinfo, content)

    def test_extract_default(self):
        """Should not restore attributes by default."""
        self.make_test_archive(self.test_data)
        with zipfile.ZipFile(TESTFN) as zipfp:
            for filename, content, dt, ext_attr in self.test_data:
                with self.subTest(filename=filename):
                    zipfp.extract(filename, TESTFNDIR)
                    now = time.time()
                    outfile = os.path.join(TESTFNDIR, filename)
                    mtime = os.path.getmtime(outfile)
                    self.assertAlmostEqual(mtime, now, delta=5)

    def test_extract_time(self):
        """Should restore mtime/atime."""
        for extractor_cls, mask in (
            (zipfile.ZipExtractorTime, 0),
            (zipfile.ZipExtractorTimeModeX, 0o111),
            (zipfile.ZipExtractorTimeModeSafe, 0o777),
            (zipfile.ZipExtractorTimeMode, 0o7777),
        ):
            rmtree(TESTFNDIR)
            self.make_test_archive(self.test_data)
            with zipfile.ZipFile(TESTFN) as zipfp:
                for filename, content, dt, ext_attr in self.test_data:
                    with self.subTest(filename=filename, extractor=extractor_cls):
                        zipfp.extract(filename, TESTFNDIR, extractor=extractor_cls)
                        outfile = os.path.join(TESTFNDIR, filename)
                        mtuple = time.localtime(os.path.getmtime(outfile))[:6]
                        atuple = time.localtime(os.path.getatime(outfile))[:6]
                        self.assertEqual(mtuple, dt)
                        self.assertEqual(atuple, dt)

    def test_extract_all_default(self):
        """Should not restore attributes by default."""
        self.make_test_archive(self.test_data)
        now = time.time()
        with zipfile.ZipFile(TESTFN) as zipfp:
            zipfp.extractall(TESTFNDIR)
        for filename, content, dt, ext_attr in self.test_data:
            with self.subTest(filename=filename):
                outfile = os.path.join(TESTFNDIR, filename)
                mtime = os.path.getmtime(outfile)
                self.assertAlmostEqual(mtime, now, delta=5)

    def test_extract_all_time(self):
        """Should restore mtime/atime."""
        for extractor_cls, mask in (
            (zipfile.ZipExtractorTime, 0),
            (zipfile.ZipExtractorTimeModeX, 0o111),
            (zipfile.ZipExtractorTimeModeSafe, 0o777),
            (zipfile.ZipExtractorTimeMode, 0o7777),
        ):
            rmtree(TESTFNDIR)
            self.make_test_archive(self.test_data)
            with zipfile.ZipFile(TESTFN) as zipfp:
                zipfp.extractall(TESTFNDIR, extractor=extractor_cls)
            for filename, content, dt, ext_attr in self.test_data:
                with self.subTest(filename=filename, extractor=extractor_cls):
                    outfile = os.path.join(TESTFNDIR, filename)
                    mtuple = time.localtime(os.path.getmtime(outfile))[:6]
                    atuple = time.localtime(os.path.getatime(outfile))[:6]
                    self.assertEqual(mtuple, dt)
                    self.assertEqual(atuple, dt)

    @unittest.skipIf(sys.platform == 'win32' or sys.platform == 'wasi', 'Requires file permissions')
    def test_extract_all_mode(self):
        """Should restore (masked) mode."""
        for extractor_cls, mask in (
            (zipfile.ZipExtractorTime, 0),
            (zipfile.ZipExtractorTimeModeX, 0o111),
            (zipfile.ZipExtractorTimeModeSafe, 0o777),
            (zipfile.ZipExtractorTimeMode, 0o7777),
        ):
            rmtree(TESTFNDIR)
            self.make_test_archive(self.test_data)
            with zipfile.ZipFile(TESTFN) as zipfp:
                zipfp.extractall(TESTFNDIR, extractor=extractor_cls)
            for filename, content, dt, ext_attr in self.test_data:
                with self.subTest(filename=filename, extractor=extractor_cls):
                    outfile = os.path.join(TESTFNDIR, filename)
                    default_mode = (self.dmode if os.path.isdir(outfile) else self.fmode)
                    expected_mode = (default_mode & ~mask | ((ext_attr >> 16) & mask))
                    mode = os.stat(outfile).st_mode
                    self.assertEqual(oct(mode), oct(expected_mode))

    @unittest.skipIf(sys.platform == 'win32' or sys.platform == 'wasi', 'Requires file permissions')
    def test_extract_all_hierarchy(self):
        """Should safely extract contents into a non-writable directory."""
        test_data = [
            ('folder1/', b'', (1990, 1, 2, 0, 0, 0), (0o40100 << 16) | 0x10),
            ('folder1/file1.txt', b'qawsedrftg', (1990, 2, 2, 0, 0, 0), 0o100000 << 16),
            ('folder1/file2.txt', b'azsxdcfvgb', (1990, 3, 2, 0, 0, 0), 0o100777 << 16),
        ]
        mask = 0o7777
        self.make_test_archive(self.test_data)
        with zipfile.ZipFile(TESTFN) as zipfp:
            zipfp.extractall(TESTFNDIR, extractor=zipfile.ZipExtractorTimeMode)
        for filename, content, dt, ext_attr in self.test_data:
            with self.subTest(filename=filename):
                outfile = os.path.join(TESTFNDIR, filename)
                default_mode = (self.dmode if os.path.isdir(outfile) else self.fmode)
                expected_mode = (default_mode & ~mask | ((ext_attr >> 16) & mask))
                mode = os.stat(outfile).st_mode
                self.assertEqual(oct(mode), oct(expected_mode))


class OverwriteTests(archiver_tests.OverwriteTests, unittest.TestCase):
    testdir = TESTFN

    @classmethod
    def setUpClass(cls):
        p = cls.ar_with_file = TESTFN + '-with-file.zip'
        cls.addClassCleanup(unlink, p)
        with zipfile.ZipFile(p, 'w') as zipfp:
            zipfp.writestr('test', b'newcontent')

        p = cls.ar_with_dir = TESTFN + '-with-dir.zip'
        cls.addClassCleanup(unlink, p)
        with zipfile.ZipFile(p, 'w') as zipfp:
            zipfp.mkdir('test')

        p = cls.ar_with_implicit_dir = TESTFN + '-with-implicit-dir.zip'
        cls.addClassCleanup(unlink, p)
        with zipfile.ZipFile(p, 'w') as zipfp:
            zipfp.writestr('test/file', b'newcontent')

    def open(self, path):
        return zipfile.ZipFile(path, 'r')

    def extractall(self, ar):
        ar.extractall(self.testdir)


class OtherTests(unittest.TestCase):
    def test_open_via_zip_info(self):
        # Create the ZIP archive
        with zipfile.ZipFile(TESTFN2, "w", zipfile.ZIP_STORED) as zipfp:
            zipfp.writestr("name", "foo")
            with self.assertWarns(UserWarning):
                zipfp.writestr("name", "bar")
            self.assertEqual(zipfp.namelist(), ["name"] * 2)

        with zipfile.ZipFile(TESTFN2, "r") as zipfp:
            infos = zipfp.infolist()
            data = b""
            for info in infos:
                with zipfp.open(info) as zipopen:
                    data += zipopen.read()
            self.assertIn(data, {b"foobar", b"barfoo"})
            data = b""
            for info in infos:
                data += zipfp.read(info)
            self.assertIn(data, {b"foobar", b"barfoo"})

    def test_writestr_extended_local_header_issue1202(self):
        with zipfile.ZipFile(TESTFN2, 'w') as orig_zip:
            for data in 'abcdefghijklmnop':
                zinfo = zipfile.ZipInfo(data)
                zinfo.flag_bits |= zipfile._MASK_USE_DATA_DESCRIPTOR  # Include an extended local header.
                orig_zip.writestr(zinfo, data)

    @with_source_date_epoch(epoch=1735715999)
    def test_write_with_source_date_epoch(self):
        with zipfile.ZipFile(TESTFN, "w") as zf:
            zf.writestr("test_source_date_epoch.txt", "Testing SOURCE_DATE_EPOCH")

        with zipfile.ZipFile(TESTFN, "r") as zf:
            zip_info = zf.getinfo("test_source_date_epoch.txt")
            expected_utc = (2025, 1, 1, 7, 19, 58)
            self.assertEqual(zip_info.date_time, expected_utc)

    @without_source_date_epoch
    def test_write_without_source_date_epoch(self):
        with zipfile.ZipFile(TESTFN, "w") as zf:
            zf.writestr("test_no_source_date_epoch.txt", "Testing without SOURCE_DATE_EPOCH")

        with zipfile.ZipFile(TESTFN, "r") as zf:
            zip_info = zf.getinfo("test_no_source_date_epoch.txt")
            self.assertTimestampAlmostEqual(time.localtime(), zip_info.date_time, tolerance=2)

    def assertTimestampAlmostEqual(self, time1, time2, tolerance):
        import datetime
        dt1 = datetime.datetime(*time1[:6])
        dt2 = datetime.datetime(*time2[:6])
        self.assertLessEqual((dt1 - dt2).total_seconds(), tolerance)

    def test_close(self):
        """Check that the zipfile is closed after the 'with' block."""
        with zipfile.ZipFile(TESTFN2, "w") as zipfp:
            for fpath, fdata in SMALL_TEST_DATA:
                zipfp.writestr(fpath, fdata)
                self.assertIsNotNone(zipfp.fp, 'zipfp is not open')
        self.assertIsNone(zipfp.fp, 'zipfp is not closed')

        with zipfile.ZipFile(TESTFN2, "r") as zipfp:
            self.assertIsNotNone(zipfp.fp, 'zipfp is not open')
        self.assertIsNone(zipfp.fp, 'zipfp is not closed')

    def test_close_on_exception(self):
        """Check that the zipfile is closed if an exception is raised in the
        'with' block."""
        with zipfile.ZipFile(TESTFN2, "w") as zipfp:
            for fpath, fdata in SMALL_TEST_DATA:
                zipfp.writestr(fpath, fdata)

        try:
            with zipfile.ZipFile(TESTFN2, "r") as zipfp2:
                raise zipfile.BadZipFile()
        except zipfile.BadZipFile:
            self.assertIsNone(zipfp2.fp, 'zipfp is not closed')

    def test_garbage_collection(self):
        # gh-81954: Warn if a writable zipfile is closed by GC.
        with self.assertWarns(ResourceWarning):
            zipfile.ZipFile(io.BytesIO(), "w")
            gc_collect()

        # Only warn if there is possible data loss.
        # Properly closed via context manager.
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("f.txt", b"data")

        with check_no_resource_warning(self):
            # Read mode: No possible data loss.
            zipfile.ZipFile(buf, "r")

            # Write with manual explicit close: No pending data.
            zf = zipfile.ZipFile(io.BytesIO(), "w")
            zf.writestr("f.txt", b"data")
            zf.close()
            del zf

        # ResourceWarning escalated to an error is reported as unraisable,
        # and the archive is still closed.
        buf = io.BytesIO()
        zf = zipfile.ZipFile(buf, "w")
        zf.writestr("f.txt", b"data")
        with (warnings.catch_warnings(action="error", category=ResourceWarning),
              catch_unraisable_exception() as cm):
            del zf
            gc_collect()
            self.assertIs(cm.unraisable.exc_type, ResourceWarning)

        with zipfile.ZipFile(buf, "r") as zf:
            self.assertEqual(zf.namelist(), ["f.txt"])
            self.assertEqual(zf.read("f.txt"), b"data")

    def test_unsupported_version(self):
        # File has an extract_version of 120
        data = (b'PK\x03\x04x\x00\x00\x00\x00\x00!p\xa1@\x00\x00\x00\x00\x00\x00'
                b'\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00xPK\x01\x02x\x03x\x00\x00\x00\x00'
                b'\x00!p\xa1@\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00'
                b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x80\x01\x00\x00\x00\x00xPK\x05\x06'
                b'\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00\x00\x1f\x00\x00\x00\x00\x00')

        self.assertRaises(NotImplementedError, zipfile.ZipFile,
                          io.BytesIO(data), 'r')

    @requires_zlib()
    def test_read_unicode_filenames(self):
        # bug #10801
        fname = findfile('zip_cp437_header.zip', subdir='archivetestdata')
        with zipfile.ZipFile(fname) as zipfp:
            for name in zipfp.namelist():
                zipfp.open(name).close()

    def test_write_unicode_filenames(self):
        with zipfile.ZipFile(TESTFN, "w") as zf:
            zf.writestr("foo.txt", "Test for unicode filename")
            zf.writestr("\xf6.txt", "Test for unicode filename")
            self.assertIsInstance(zf.infolist()[0].filename, str)

        with zipfile.ZipFile(TESTFN, "r") as zf:
            self.assertEqual(zf.filelist[0].filename, "foo.txt")
            self.assertEqual(zf.filelist[1].filename, "\xf6.txt")

    def create_zipfile_with_extra_data(self, filename, extra_data_name):
        with zipfile.ZipFile(TESTFN, mode='w') as zf:
            filename_encoded = filename.encode("utf-8")
            # create a ZipInfo object with Unicode path extra field
            zip_info = zipfile.ZipInfo(filename)

            tag_for_unicode_path = b'\x75\x70'
            version_of_unicode_path = b'\x01'

            filename_crc = struct.pack('<L', zipfile.crc32(filename_encoded))

            extra_data = version_of_unicode_path + filename_crc + extra_data_name
            tsize = len(extra_data).to_bytes(2, 'little')

            zip_info.extra = tag_for_unicode_path + tsize + extra_data

            # add the file to the ZIP archive
            zf.writestr(zip_info, b'Hello World!')

    def test_read_zipfile_containing_unicode_path_extra_field(self):
        self.create_zipfile_with_extra_data("이름.txt", "이름.txt".encode("utf-8"))
        with zipfile.ZipFile(TESTFN, "r") as zf:
            self.assertEqual(zf.filelist[0].filename, "이름.txt")

    def test_read_zipfile_warning(self):
        self.create_zipfile_with_extra_data("이름.txt", b"")
        with self.assertWarns(UserWarning):
            zipfile.ZipFile(TESTFN, "r").close()

    def test_read_zipfile_error(self):
        self.create_zipfile_with_extra_data("이름.txt", b"\xff")
        with self.assertRaises(zipfile.BadZipfile):
            zipfile.ZipFile(TESTFN, "r").close()

    def test_read_after_write_unicode_filenames(self):
        with zipfile.ZipFile(TESTFN2, 'w') as zipfp:
            zipfp.writestr('приклад', b'sample')
            self.assertEqual(zipfp.read('приклад'), b'sample')

    def test_exclusive_create_zip_file(self):
        """Test exclusive creating a new zipfile."""
        unlink(TESTFN2)
        filename = 'testfile.txt'
        content = b'hello, world. this is some content.'
        with zipfile.ZipFile(TESTFN2, "x", zipfile.ZIP_STORED) as zipfp:
            zipfp.writestr(filename, content)
        with self.assertRaises(FileExistsError):
            zipfile.ZipFile(TESTFN2, "x", zipfile.ZIP_STORED)
        with zipfile.ZipFile(TESTFN2, "r") as zipfp:
            self.assertEqual(zipfp.namelist(), [filename])
            self.assertEqual(zipfp.read(filename), content)

    def test_create_non_existent_file_for_append(self):
        if os.path.exists(TESTFN):
            os.unlink(TESTFN)

        filename = 'testfile.txt'
        content = b'hello, world. this is some content.'

        try:
            with zipfile.ZipFile(TESTFN, 'a') as zf:
                zf.writestr(filename, content)
        except OSError:
            self.fail('Could not append data to a non-existent zip file.')

        self.assertTrue(os.path.exists(TESTFN))

        with zipfile.ZipFile(TESTFN, 'r') as zf:
            self.assertEqual(zf.read(filename), content)

    def test_close_erroneous_file(self):
        # This test checks that the ZipFile constructor closes the file object
        # it opens if there's an error in the file.  If it doesn't, the
        # traceback holds a reference to the ZipFile object and, indirectly,
        # the file object.
        # On Windows, this causes the os.unlink() call to fail because the
        # underlying file is still open.  This is SF bug #412214.
        #
        with open(TESTFN, "w", encoding="utf-8") as fp:
            fp.write("this is not a legal zip file\n")
        try:
            zf = zipfile.ZipFile(TESTFN)
        except zipfile.BadZipFile:
            pass

    def test_is_zip_erroneous_file(self):
        """Check that is_zipfile() correctly identifies non-zip files."""
        # - passing a filename
        with open(TESTFN, "w", encoding='utf-8') as fp:
            fp.write("this is not a legal zip file\n")
        self.assertFalse(zipfile.is_zipfile(TESTFN))
        # - passing a path-like object
        self.assertFalse(zipfile.is_zipfile(FakePath(TESTFN)))
        # - passing a file object
        with open(TESTFN, "rb") as fp:
            self.assertFalse(zipfile.is_zipfile(fp))
        # - passing a file-like object
        fp = io.BytesIO()
        fp.write(b"this is not a legal zip file\n")
        self.assertFalse(zipfile.is_zipfile(fp))
        fp.seek(0, 0)
        self.assertFalse(zipfile.is_zipfile(fp))
        # - passing non-zipfile with ZIP header elements
        # data created using pyPNG like so:
        #  d = [(ord('P'), ord('K'), 5, 6), (ord('P'), ord('K'), 6, 6)]
        #  w = png.Writer(1,2,alpha=True,compression=0)
        #  f = open('onepix.png', 'wb')
        #  w.write(f, d)
        #  w.close()
        data = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00"
                b"\x00\x02\x08\x06\x00\x00\x00\x99\x81\xb6'\x00\x00\x00\x15I"
                b"DATx\x01\x01\n\x00\xf5\xff\x00PK\x05\x06\x00PK\x06\x06\x07"
                b"\xac\x01N\xc6|a\r\x00\x00\x00\x00IEND\xaeB`\x82")
        # - passing a filename
        with open(TESTFN, "wb") as fp:
            fp.write(data)
        self.assertFalse(zipfile.is_zipfile(TESTFN))
        # - passing a file-like object
        fp = io.BytesIO()
        fp.write(data)
        self.assertFalse(zipfile.is_zipfile(fp))

    def test_damaged_zipfile(self):
        """Check that zipfiles with missing bytes at the end raise BadZipFile."""
        # - Create a valid zip file
        fp = io.BytesIO()
        with zipfile.ZipFile(fp, mode="w") as zipf:
            zipf.writestr("foo.txt", b"O, for a Muse of Fire!")
        zipfiledata = fp.getvalue()

        # - Now create copies of it missing the last N bytes and make sure
        #   a BadZipFile exception is raised when we try to open it
        for N in range(len(zipfiledata)):
            fp = io.BytesIO(zipfiledata[:N])
            self.assertRaises(zipfile.BadZipFile, zipfile.ZipFile, fp)

    def test_is_zip_valid_file(self):
        """Check that is_zipfile() correctly identifies zip files."""
        # - passing a filename
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            zipf.writestr("foo.txt", b"O, for a Muse of Fire!")

        self.assertTrue(zipfile.is_zipfile(TESTFN))
        # - passing a file object
        with open(TESTFN, "rb") as fp:
            self.assertTrue(zipfile.is_zipfile(fp))
            fp.seek(0, 0)
            zip_contents = fp.read()
        # - passing a file-like object
        fp = io.BytesIO()
        end = fp.write(zip_contents)
        self.assertEqual(fp.tell(), end)
        mid = end // 2
        fp.seek(mid, 0)
        self.assertTrue(zipfile.is_zipfile(fp))
        # check that the position is left unchanged after the call
        # see: https://github.com/python/cpython/issues/122356
        self.assertEqual(fp.tell(), mid)
        self.assertTrue(zipfile.is_zipfile(fp))
        self.assertEqual(fp.tell(), mid)

    def test_is_zip_bad_central_directory_offset(self):
        """Check that is_zipfile() rejects a central directory before the file."""
        fp = io.BytesIO()
        with zipfile.ZipFile(fp, mode="w") as zipf:
            zipf.writestr("foo.txt", b"O, for a Muse of Fire!")
        data = bytearray(fp.getvalue())
        endrec = len(data) - zipfile.sizeEndCentDir
        struct.pack_into("<L", data, endrec + 12, len(data))
        fp = io.BytesIO(data)
        pos = fp.seek(5)
        self.assertFalse(zipfile.is_zipfile(fp))
        self.assertEqual(fp.tell(), pos)
        self.assertRaises(zipfile.BadZipFile, zipfile.ZipFile, io.BytesIO(data))

    def test_non_existent_file_raises_OSError(self):
        # make sure we don't raise an AttributeError when a partially-constructed
        # ZipFile instance is finalized; this tests for regression on SF tracker
        # bug #403871.

        # The bug we're testing for caused an AttributeError to be raised
        # when a ZipFile instance was created for a file that did not
        # exist; the .fp member was not initialized but was needed by the
        # __del__() method.  Since the AttributeError is in the __del__(),
        # it is ignored, but the user should be sufficiently annoyed by
        # the message on the output that regression will be noticed
        # quickly.
        self.assertRaises(OSError, zipfile.ZipFile, TESTFN)

    def test_empty_file_raises_BadZipFile(self):
        f = open(TESTFN, 'w', encoding='utf-8')
        f.close()
        self.assertRaises(zipfile.BadZipFile, zipfile.ZipFile, TESTFN)

        with open(TESTFN, 'w', encoding='utf-8') as fp:
            fp.write("short file")
        self.assertRaises(zipfile.BadZipFile, zipfile.ZipFile, TESTFN)

    def test_negative_central_directory_offset_raises_BadZipFile(self):
        # Zip file containing an empty EOCD record
        buffer = bytearray(b'PK\x05\x06' + b'\0'*18)

        # Set the size of the central directory bytes to become 1,
        # causing the central directory offset to become negative
        for dirsize in 1, 2**32-1:
            buffer[12:16] = struct.pack('<L', dirsize)
            f = io.BytesIO(buffer)
            self.assertRaises(zipfile.BadZipFile, zipfile.ZipFile, f)

    def test_closed_zip_raises_ValueError(self):
        """Verify that testzip() doesn't swallow inappropriate exceptions."""
        data = io.BytesIO()
        with zipfile.ZipFile(data, mode="w") as zipf:
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")

        # This is correct; calling .read on a closed ZipFile should raise
        # a ValueError, and so should calling .testzip.  An earlier
        # version of .testzip would swallow this exception (and any other)
        # and report that the first file in the archive was corrupt.
        self.assertRaises(ValueError, zipf.read, "foo.txt")
        self.assertRaises(ValueError, zipf.open, "foo.txt")
        self.assertRaises(ValueError, zipf.testzip)
        self.assertRaises(ValueError, zipf.writestr, "bogus.txt", "bogus")
        with open(TESTFN, 'w', encoding='utf-8') as f:
            f.write('zipfile test data')
        self.assertRaises(ValueError, zipf.write, TESTFN)

    def test_bad_constructor_mode(self):
        """Check that bad modes passed to ZipFile constructor are caught."""
        self.assertRaises(ValueError, zipfile.ZipFile, TESTFN, "q")

    def test_bad_open_mode(self):
        """Check that bad modes passed to ZipFile.open are caught."""
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")

        with zipfile.ZipFile(TESTFN, mode="r") as zipf:
            # read the data to make sure the file is there
            zipf.read("foo.txt")
            self.assertRaises(ValueError, zipf.open, "foo.txt", "q")
            # universal newlines support is removed
            self.assertRaises(ValueError, zipf.open, "foo.txt", "U")
            self.assertRaises(ValueError, zipf.open, "foo.txt", "rU")

    def test_read0(self):
        """Check that calling read(0) on a ZipExtFile object returns an empty
        string and doesn't advance file pointer."""
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")
            # read the data to make sure the file is there
            with zipf.open("foo.txt") as f:
                for i in range(FIXEDTEST_SIZE):
                    self.assertEqual(f.read(0), b'')

                self.assertEqual(f.read(), b"O, for a Muse of Fire!")

    def test_open_non_existent_item(self):
        """Check that attempting to call open() for an item that doesn't
        exist in the archive raises a RuntimeError."""
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            self.assertRaises(KeyError, zipf.open, "foo.txt", "r")

    def test_bad_compression_mode(self):
        """Check that bad compression methods passed to ZipFile.open are
        caught."""
        self.assertRaises(NotImplementedError, zipfile.ZipFile, TESTFN, "w", -1)

    def test_mismatched_compression_method(self):
        fp = io.BytesIO()
        with zipfile.ZipFile(fp, "w", zipfile.ZIP_STORED) as zipf:
            zipf.writestr("foo.txt", b"hello")

        fp.seek(8)  # Compression method in the local file header.
        fp.write(struct.pack("<H", zipfile.ZIP_DEFLATED))
        with zipfile.ZipFile(fp) as zipf:
            with self.assertRaisesRegex(zipfile.BadZipFile, "Compression method"):
                zipf.open("foo.txt")

    def test_unsupported_compression(self):
        # data is declared as shrunk, but actually deflated
        data = (b'PK\x03\x04.\x00\x00\x00\x01\x00\xe4C\xa1@\x00\x00\x00'
                b'\x00\x02\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00x\x03\x00PK\x01'
                b'\x02.\x03.\x00\x00\x00\x01\x00\xe4C\xa1@\x00\x00\x00\x00\x02\x00\x00'
                b'\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
                b'\x80\x01\x00\x00\x00\x00xPK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00'
                b'/\x00\x00\x00!\x00\x00\x00\x00\x00')
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zipf:
            self.assertRaises(NotImplementedError, zipf.open, 'x')

    def test_null_byte_in_filename(self):
        """Check that a filename containing a null byte is properly
        terminated."""
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            zipf.writestr("foo.txt\x00qqq", b"O, for a Muse of Fire!")
            self.assertEqual(zipf.namelist(), ['foo.txt'])

    def test_struct_sizes(self):
        """Check that ZIP internal structure sizes are calculated correctly."""
        self.assertEqual(zipfile.sizeEndCentDir, 22)
        self.assertEqual(zipfile.sizeCentralDir, 46)
        self.assertEqual(zipfile.sizeEndCentDir64, 56)
        self.assertEqual(zipfile.sizeEndCentDir64Locator, 20)

    def test_comments(self):
        """Check that comments on the archive are handled properly."""

        # check default comment is empty
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            self.assertEqual(zipf.comment, b'')
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")

        with zipfile.ZipFile(TESTFN, mode="r") as zipfr:
            self.assertEqual(zipfr.comment, b'')

        # check a simple short comment
        comment = b'Bravely taking to his feet, he beat a very brave retreat.'
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            zipf.comment = comment
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")
        with zipfile.ZipFile(TESTFN, mode="r") as zipfr:
            self.assertEqual(zipf.comment, comment)

        # check a comment of max length
        comment2 = ''.join(['%d' % (i**3 % 10) for i in range((1 << 16)-1)])
        comment2 = comment2.encode("ascii")
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            zipf.comment = comment2
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")

        with zipfile.ZipFile(TESTFN, mode="r") as zipfr:
            self.assertEqual(zipfr.comment, comment2)

        # check a comment that is too long is truncated
        with zipfile.ZipFile(TESTFN, mode="w") as zipf:
            with self.assertWarns(UserWarning):
                zipf.comment = comment2 + b'oops'
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")
        with zipfile.ZipFile(TESTFN, mode="r") as zipfr:
            self.assertEqual(zipfr.comment, comment2)

        # check that comments are correctly modified in append mode
        with zipfile.ZipFile(TESTFN,mode="w") as zipf:
            zipf.comment = b"original comment"
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")
        with zipfile.ZipFile(TESTFN,mode="a") as zipf:
            zipf.comment = b"an updated comment"
        with zipfile.ZipFile(TESTFN,mode="r") as zipf:
            self.assertEqual(zipf.comment, b"an updated comment")

        # check that comments are correctly shortened in append mode
        # and the file is indeed truncated
        with zipfile.ZipFile(TESTFN,mode="w") as zipf:
            zipf.comment = b"original comment that's longer"
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")
        original_zip_size = os.path.getsize(TESTFN)
        with zipfile.ZipFile(TESTFN,mode="a") as zipf:
            zipf.comment = b"shorter comment"
        self.assertTrue(original_zip_size > os.path.getsize(TESTFN))
        with zipfile.ZipFile(TESTFN,mode="r") as zipf:
            self.assertEqual(zipf.comment, b"shorter comment")

    def test_unicode_comment(self):
        with zipfile.ZipFile(TESTFN, "w", zipfile.ZIP_STORED) as zipf:
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")
            with self.assertRaises(TypeError):
                zipf.comment = "this is an error"

    def test_change_comment_in_empty_archive(self):
        with zipfile.ZipFile(TESTFN, "a", zipfile.ZIP_STORED) as zipf:
            self.assertFalse(zipf.filelist)
            zipf.comment = b"this is a comment"
        with zipfile.ZipFile(TESTFN, "r") as zipf:
            self.assertEqual(zipf.comment, b"this is a comment")

    def test_change_comment_in_nonempty_archive(self):
        with zipfile.ZipFile(TESTFN, "w", zipfile.ZIP_STORED) as zipf:
            zipf.writestr("foo.txt", "O, for a Muse of Fire!")
        with zipfile.ZipFile(TESTFN, "a", zipfile.ZIP_STORED) as zipf:
            self.assertTrue(zipf.filelist)
            zipf.comment = b"this is a comment"
        with zipfile.ZipFile(TESTFN, "r") as zipf:
            self.assertEqual(zipf.comment, b"this is a comment")

    def test_empty_zipfile(self):
        # Check that creating a file in 'w' or 'a' mode and closing without
        # adding any files to the archives creates a valid empty ZIP file
        zipf = zipfile.ZipFile(TESTFN, mode="w")
        zipf.close()
        try:
            zipf = zipfile.ZipFile(TESTFN, mode="r")
        except zipfile.BadZipFile:
            self.fail("Unable to create empty ZIP file in 'w' mode")
        zipf.close()

        zipf = zipfile.ZipFile(TESTFN, mode="a")
        zipf.close()
        try:
            zipf = zipfile.ZipFile(TESTFN, mode="r")
        except:
            self.fail("Unable to create empty ZIP file in 'a' mode")
        zipf.close()

    def test_append_preserves_ascii_utf8_flag(self):
        comments = (b'', 'caf\N{LATIN SMALL LETTER E WITH ACUTE}'.encode('utf-8'))
        updates = (
            ('append', lambda zf: zf.writestr('added.txt', b'added')),
            ('comment', lambda zf: setattr(zf, 'comment', b'archive comment')),
        )
        for comment, (operation, update) in itertools.product(comments, updates):
            with self.subTest(comment=comment, operation=operation):
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w') as archive:
                    entry = zipfile.ZipInfo('file.txt')
                    entry.comment = comment
                    archive.writestr(entry, b'payload')
                original = bytearray(stream.getvalue())
                central_offset = original.index(b'PK\x01\x02')
                struct.pack_into('<H', original, 6, 1 << 11)
                struct.pack_into('<H', original, central_offset + 8, 1 << 11)
                stream = io.BytesIO(original)
                with zipfile.ZipFile(stream, 'a') as archive:
                    update(archive)
                with zipfile.ZipFile(stream) as archive:
                    entry = archive.getinfo('file.txt')
                    self.assertEqual(entry.flag_bits, 1 << 11)
                    self.assertEqual(entry.comment, comment)
                    self.assertEqual(archive.read('file.txt'), b'payload')
                    self.assertIsNone(archive.testzip())
                self.assertEqual(stream.getvalue()[:central_offset],
                                 original[:central_offset])

    def test_new_entry_filename_encoding_flags(self):
        cases = (
            ('file.txt', b'\x82', 0, 'cp437', 0,
             '\N{LATIN SMALL LETTER E WITH ACUTE}'),
            ('caf\N{LATIN SMALL LETTER E WITH ACUTE}.txt', b'\xc3\xa9',
             0, 'utf-8', 1 << 11,
             '\N{LATIN SMALL LETTER E WITH ACUTE}'),
            ('file.txt', b'\xc3\xa9', 1 << 11, 'utf-8', 1 << 11,
             '\N{LATIN SMALL LETTER E WITH ACUTE}'),
            ('file.txt', b'', 1 << 11, 'utf-8', 1 << 11, ''),
            ('file.txt', b'ascii', 1 << 11, 'utf-8', 1 << 11, 'ascii'),
        )
        for (name, comment, initial_flags, encoding, expected_flags,
             expected_comment) in cases:
            with self.subTest(name=name, comment=comment,
                              initial_flags=initial_flags):
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w') as archive:
                    entry = zipfile.ZipInfo(name)
                    entry.flag_bits = initial_flags
                    entry.comment = comment
                    archive.writestr(entry, b'payload')
                with zipfile.ZipFile(stream) as archive:
                    entry = archive.getinfo(name)
                    self.assertEqual(entry.flag_bits, expected_flags)
                    self.assertEqual(entry.comment, comment)
                    self.assertEqual(entry.comment.decode(encoding),
                                     expected_comment)
                    self.assertEqual(archive.read(name), b'payload')
                    self.assertIsNone(archive.testzip())

    def test_open_empty_file(self):
        # Issue 1710703: Check that opening a file with less than 22 bytes
        # raises a BadZipFile exception (rather than the previously unhelpful
        # OSError)
        f = open(TESTFN, 'w', encoding='utf-8')
        f.close()
        self.assertRaises(zipfile.BadZipFile, zipfile.ZipFile, TESTFN, 'r')

    def test_create_zipinfo_before_1980(self):
        self.assertRaises(ValueError,
                          zipfile.ZipInfo, 'seventies', (1979, 1, 1, 0, 0, 0))

    def test_create_empty_zipinfo_repr(self):
        """Before bpo-26185, repr() on empty ZipInfo object was failing."""
        zi = zipfile.ZipInfo(filename="empty")
        self.assertEqual(repr(zi), "<ZipInfo filename='empty' file_size=0>")

    def test_for_archive(self):
        base_filename = TESTFN2.rstrip('/')

        with zipfile.ZipFile(TESTFN, mode="w", compresslevel=1,
                             compression=zipfile.ZIP_STORED) as zf:
            # no trailing forward slash
            zi = zipfile.ZipInfo(base_filename)._for_archive(zf)
            self.assertEqual(zi.compress_level, 1)
            self.assertEqual(zi.compress_type, zipfile.ZIP_STORED)
            # - rw- --- ---
            filemode = stat.S_IFREG | stat.S_IRUSR | stat.S_IWUSR
            # filemode is stored as the highest 16 bits of external_attr
            self.assertEqual(zi.external_attr >> 16, filemode)
            self.assertEqual(zi.external_attr & 0xFF, 0)  # no MS-DOS flag

        with zipfile.ZipFile(TESTFN, mode="w", compresslevel=1,
                             compression=zipfile.ZIP_STORED) as zf:
            # with a trailing slash
            zi = zipfile.ZipInfo(f'{base_filename}/')._for_archive(zf)
            self.assertEqual(zi.compress_level, 1)
            self.assertEqual(zi.compress_type, zipfile.ZIP_STORED)
            # d rwx rwx r-x
            filemode = stat.S_IFDIR
            filemode |= stat.S_IRWXU | stat.S_IRWXG
            filemode |= stat.S_IROTH | stat.S_IXOTH
            self.assertEqual(zi.external_attr >> 16, filemode)
            self.assertEqual(zi.external_attr & 0xFF, 0x10)  # MS-DOS flag

    def test_create_empty_zipinfo_default_attributes(self):
        """Ensure all required attributes are set."""
        zi = zipfile.ZipInfo()
        self.assertEqual(zi.orig_filename, "NoName")
        self.assertEqual(zi.filename, "NoName")
        self.assertEqual(zi.date_time, (1980, 1, 1, 0, 0, 0))
        self.assertEqual(zi.compress_type, zipfile.ZIP_STORED)
        self.assertEqual(zi.comment, b"")
        self.assertEqual(zi.extra, b"")
        self.assertIn(zi.create_system, (0, 3))
        self.assertEqual(zi.create_version, zipfile.DEFAULT_VERSION)
        self.assertEqual(zi.extract_version, zipfile.DEFAULT_VERSION)
        self.assertEqual(zi.reserved, 0)
        self.assertEqual(zi.flag_bits, 0)
        self.assertEqual(zi.volume, 0)
        self.assertEqual(zi.internal_attr, 0)
        self.assertEqual(zi.external_attr, 0)

        # Before bpo-26185, both were missing
        self.assertEqual(zi.file_size, 0)
        self.assertEqual(zi.compress_size, 0)

    def test_zipfile_with_short_extra_field(self):
        """If an extra field in the header is less than 4 bytes, skip it."""
        zipdata = (
            b'PK\x03\x04\x14\x00\x00\x00\x00\x00\x93\x9b\xad@\x8b\x9e'
            b'\xd9\xd3\x01\x00\x00\x00\x01\x00\x00\x00\x03\x00\x03\x00ab'
            b'c\x00\x00\x00APK\x01\x02\x14\x03\x14\x00\x00\x00\x00'
            b'\x00\x93\x9b\xad@\x8b\x9e\xd9\xd3\x01\x00\x00\x00\x01\x00\x00'
            b'\x00\x03\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\xa4\x81\x00'
            b'\x00\x00\x00abc\x00\x00PK\x05\x06\x00\x00\x00\x00'
            b'\x01\x00\x01\x003\x00\x00\x00%\x00\x00\x00\x00\x00'
        )
        with zipfile.ZipFile(io.BytesIO(zipdata), 'r') as zipf:
            # testzip returns the name of the first corrupt file, or None
            self.assertIsNone(zipf.testzip())

    def test_open_conflicting_handles(self):
        # It's only possible to open one writable file handle at a time
        msg1 = b"It's fun to charter an accountant!"
        msg2 = b"And sail the wide accountant sea"
        msg3 = b"To find, explore the funds offshore"
        with zipfile.ZipFile(TESTFN2, 'w', zipfile.ZIP_STORED) as zipf:
            with zipf.open('foo', mode='w') as w2:
                w2.write(msg1)
            with zipf.open('bar', mode='w') as w1:
                with self.assertRaises(ValueError):
                    zipf.open('handle', mode='w')
                with self.assertRaises(ValueError):
                    zipf.open('foo', mode='r')
                with self.assertRaises(ValueError):
                    zipf.writestr('str', 'abcde')
                with self.assertRaises(ValueError):
                    zipf.write(__file__, 'file')
                with self.assertRaises(ValueError):
                    zipf.mkdir('directory')
                with self.assertRaises(ValueError):
                    zipf.close()
                w1.write(msg2)
            with zipf.open('baz', mode='w') as w2:
                w2.write(msg3)

        with zipfile.ZipFile(TESTFN2, 'r') as zipf:
            self.assertEqual(zipf.read('foo'), msg1)
            self.assertEqual(zipf.read('bar'), msg2)
            self.assertEqual(zipf.read('baz'), msg3)
            self.assertEqual(zipf.namelist(), ['foo', 'bar', 'baz'])

    def test_seek_tell(self):
        # Test seek functionality
        txt = b"Where's Bruce?"
        bloc = txt.find(b"Bruce")
        # Check seek on a file
        with zipfile.ZipFile(TESTFN, "w") as zipf:
            zipf.writestr("foo.txt", txt)
        with zipfile.ZipFile(TESTFN, "r") as zipf:
            with zipf.open("foo.txt", "r") as fp:
                fp.seek(bloc, os.SEEK_SET)
                self.assertEqual(fp.tell(), bloc)
                fp.seek(-bloc, os.SEEK_CUR)
                self.assertEqual(fp.tell(), 0)
                fp.seek(bloc, os.SEEK_CUR)
                self.assertEqual(fp.tell(), bloc)
                self.assertEqual(fp.read(5), txt[bloc:bloc+5])
                self.assertEqual(fp.tell(), bloc + 5)
                fp.seek(0, os.SEEK_END)
                self.assertEqual(fp.tell(), len(txt))
                fp.seek(0, os.SEEK_SET)
                self.assertEqual(fp.tell(), 0)
        # Check seek on memory file
        data = io.BytesIO()
        with zipfile.ZipFile(data, mode="w") as zipf:
            zipf.writestr("foo.txt", txt)
        with zipfile.ZipFile(data, mode="r") as zipf:
            with zipf.open("foo.txt", "r") as fp:
                fp.seek(bloc, os.SEEK_SET)
                self.assertEqual(fp.tell(), bloc)
                fp.seek(-bloc, os.SEEK_CUR)
                self.assertEqual(fp.tell(), 0)
                fp.seek(bloc, os.SEEK_CUR)
                self.assertEqual(fp.tell(), bloc)
                self.assertEqual(fp.read(5), txt[bloc:bloc+5])
                self.assertEqual(fp.tell(), bloc + 5)
                fp.seek(0, os.SEEK_END)
                self.assertEqual(fp.tell(), len(txt))
                fp.seek(0, os.SEEK_SET)
                self.assertEqual(fp.tell(), 0)

    def test_read_after_seek(self):
        # Issue 102956: Make sure seek(x, os.SEEK_CUR) doesn't break read()
        txt = b"Charge men!"
        bloc = txt.find(b"men")
        with zipfile.ZipFile(TESTFN, "w") as zipf:
            zipf.writestr("foo.txt", txt)
        with zipfile.ZipFile(TESTFN, mode="r") as zipf:
            with zipf.open("foo.txt", "r") as fp:
                fp.seek(bloc, os.SEEK_CUR)
                self.assertEqual(fp.read(-1), b'men!')
        with zipfile.ZipFile(TESTFN, mode="r") as zipf:
            with zipf.open("foo.txt", "r") as fp:
                fp.read(6)
                fp.seek(1, os.SEEK_CUR)
                self.assertEqual(fp.read(-1), b'men!')

    def test_uncompressed_interleaved_seek_read(self):
        # gh-127847: Make sure the position in the archive is correct
        # in the special case of seeking in a ZIP_STORED entry.
        with zipfile.ZipFile(TESTFN, "w") as zipf:
            zipf.writestr("a.txt", "123")
            zipf.writestr("b.txt", "456")
        with zipfile.ZipFile(TESTFN, "r") as zipf:
            with zipf.open("a.txt", "r") as a, zipf.open("b.txt", "r") as b:
                self.assertEqual(a.read(1), b"1")
                self.assertEqual(b.seek(1), 1)
                self.assertEqual(b.read(1), b"5")

    @requires_bz2()
    def test_decompress_without_3rd_party_library(self):
        data = b'PK\x05\x06\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
        zip_file = io.BytesIO(data)
        with zipfile.ZipFile(zip_file, 'w', compression=zipfile.ZIP_BZIP2) as zf:
            zf.writestr('a.txt', b'a')
        with mock.patch('zipfile.bz2', None):
            with zipfile.ZipFile(zip_file) as zf:
                self.assertRaises(RuntimeError, zf.extract, 'a.txt')

    @requires_zlib()
    def test_full_overlap_different_names(self):
        # The ZIP file contains two central directory entries with
        # different names which refer to the same local header.
        # The name of the local header matches the name of the first
        # central directory entry.
        data = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00b\xed'
            b'\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\d\x0b`P'
            b'K\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2'
            b'\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00aPK'
            b'\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00bPK\x05'
            b'\x06\x00\x00\x00\x00\x02\x00\x02\x00^\x00\x00\x00/\x00\x00'
            b'\x00\x00\x00'
        )
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zipf:
            self.assertEqual(zipf.namelist(), ['a', 'b'])
            zi = zipf.getinfo('a')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 16)
            self.assertEqual(zi.file_size, 1033)
            zi = zipf.getinfo('b')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 16)
            self.assertEqual(zi.file_size, 1033)
            self.assertEqual(len(zipf.read('b')), 1033)
            with self.assertRaisesRegex(zipfile.BadZipFile, 'File name.*differ'):
                zipf.read('a')

    @requires_zlib()
    def test_full_overlap_different_names2(self):
        # The ZIP file contains two central directory entries with
        # different names which refer to the same local header.
        # The name of the local header matches the name of the second
        # central directory entry.
        data = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00a\xed'
            b'\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\d\x0b`P'
            b'K\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2'
            b'\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00aPK'
            b'\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00bPK\x05'
            b'\x06\x00\x00\x00\x00\x02\x00\x02\x00^\x00\x00\x00/\x00\x00'
            b'\x00\x00\x00'
        )
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zipf:
            self.assertEqual(zipf.namelist(), ['a', 'b'])
            zi = zipf.getinfo('a')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 16)
            self.assertEqual(zi.file_size, 1033)
            zi = zipf.getinfo('b')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 16)
            self.assertEqual(zi.file_size, 1033)
            with self.assertRaisesRegex(zipfile.BadZipFile, 'File name.*differ'):
                zipf.read('b')
            with self.assertWarnsRegex(UserWarning, 'Overlapped entries') as cm:
                self.assertEqual(len(zipf.read('a')), 1033)
            self.assertEqual(cm.filename, __file__)

    @requires_zlib()
    def test_full_overlap_same_name(self):
        # The ZIP file contains two central directory entries with
        # the same name which refer to the same local header.
        data = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00a\xed'
            b'\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\d\x0b`P'
            b'K\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2'
            b'\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00aPK'
            b'\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0lH\x05\xe2\x1e'
            b'8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00aPK\x05'
            b'\x06\x00\x00\x00\x00\x02\x00\x02\x00^\x00\x00\x00/\x00\x00'
            b'\x00\x00\x00'
        )
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zipf:
            self.assertEqual(zipf.namelist(), ['a', 'a'])
            self.assertEqual(len(zipf.infolist()), 2)
            zi = zipf.getinfo('a')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 16)
            self.assertEqual(zi.file_size, 1033)
            self.assertEqual(len(zipf.read('a')), 1033)
            self.assertEqual(len(zipf.read(zi)), 1033)
            self.assertEqual(len(zipf.read(zipf.infolist()[1])), 1033)
            with self.assertWarnsRegex(UserWarning, 'Overlapped entries') as cm:
                self.assertEqual(len(zipf.read(zipf.infolist()[0])), 1033)
            self.assertEqual(cm.filename, __file__)
            with self.assertWarnsRegex(UserWarning, 'Overlapped entries') as cm:
                zipf.open(zipf.infolist()[0]).close()
            self.assertEqual(cm.filename, __file__)

    @requires_zlib()
    def test_quoted_overlap(self):
        # The ZIP file contains two files. The second local header
        # is contained in the range of the first file.
        data = (
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00\xa0lH\x05Y\xfc'
            b'8\x044\x00\x00\x00(\x04\x00\x00\x01\x00\x00\x00a\x00'
            b'\x1f\x00\xe0\xffPK\x03\x04\x14\x00\x00\x00\x08\x00\xa0l'
            b'H\x05\xe2\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00'
            b'\x00\x00b\xed\xc0\x81\x08\x00\x00\x00\xc00\xd6\xfbK\\'
            b'd\x0b`PK\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0'
            b'lH\x05Y\xfc8\x044\x00\x00\x00(\x04\x00\x00\x01'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
            b'\x00aPK\x01\x02\x14\x00\x14\x00\x00\x00\x08\x00\xa0l'
            b'H\x05\xe2\x1e8\xbb\x10\x00\x00\x00\t\x04\x00\x00\x01\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00$\x00\x00\x00'
            b'bPK\x05\x06\x00\x00\x00\x00\x02\x00\x02\x00^\x00\x00'
            b'\x00S\x00\x00\x00\x00\x00'
        )
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zipf:
            self.assertEqual(zipf.namelist(), ['a', 'b'])
            zi = zipf.getinfo('a')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 52)
            self.assertEqual(zi.file_size, 1064)
            zi = zipf.getinfo('b')
            self.assertEqual(zi.header_offset, 36)
            self.assertEqual(zi.compress_size, 16)
            self.assertEqual(zi.file_size, 1033)
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zipf.read('a')
            self.assertEqual(len(zipf.read('b')), 1033)

    @requires_zlib()
    def test_overlap_with_central_dir(self):
        # The local header offset is equal to the central directory offset.
        data = (
            b'PK\x01\x02\x14\x03\x14\x00\x00\x00\x08\x00G_|Z'
            b'\xe2\x1e8\xbb\x0b\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\xb4\x81\x00\x00\x00\x00aP'
            b'K\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00\x00\x00'
            b'\x00\x00\x00\x00\x00'
        )
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zipf:
            self.assertEqual(zipf.namelist(), ['a'])
            self.assertEqual(len(zipf.infolist()), 1)
            zi = zipf.getinfo('a')
            self.assertEqual(zi.header_offset, 0)
            self.assertEqual(zi.compress_size, 11)
            self.assertEqual(zi.file_size, 1033)
            # Found central directory signature PK\x01\x02 instead of
            # local header signature PK\x03\x04.
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Bad magic number'):
                zipf.read('a')

    @requires_zlib()
    def test_overlap_with_archive_comment(self):
        # The local header is written after the central directory,
        # in the archive comment.
        data = (
            b'PK\x01\x02\x14\x03\x14\x00\x00\x00\x08\x00G_|Z'
            b'\xe2\x1e8\xbb\x0b\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00'
            b'\x00\x00\x00\x00\x00\x00\x00\x00\xb4\x81E\x00\x00\x00aP'
            b'K\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00/\x00\x00\x00\x00'
            b'\x00\x00\x00*\x00'
            b'PK\x03\x04\x14\x00\x00\x00\x08\x00G_|Z\xe2\x1e'
            b'8\xbb\x0b\x00\x00\x00\t\x04\x00\x00\x01\x00\x00\x00aK'
            b'L\x1c\x05\xa3`\x14\x8cx\x00\x00'
        )
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zipf:
            self.assertEqual(zipf.namelist(), ['a'])
            self.assertEqual(len(zipf.infolist()), 1)
            zi = zipf.getinfo('a')
            self.assertEqual(zi.header_offset, 69)
            self.assertEqual(zi.compress_size, 11)
            self.assertEqual(zi.file_size, 1033)
            with self.assertRaisesRegex(zipfile.BadZipFile, 'Overlapped entries'):
                zipf.read('a')

    def tearDown(self):
        unlink(TESTFN)
        unlink(TESTFN2)


class AbstractBoundedDecompressTests:
    # ZipExtFile._read1() bounds the output of each decompress() call so that a
    # small member declaring a large uncompressed size cannot expand into one
    # unbounded read.
    def test_read1_output_is_bounded(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=self.compression) as zf:
            zf.writestr("big", b"\0" * (4 * 1024 * 1024))
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            with zf.open("big") as f:
                self.assertLessEqual(len(f._read1(100)), f.MIN_READ_SIZE)


class StoredBoundedDecompressTests(AbstractBoundedDecompressTests,
                                   unittest.TestCase):
    compression = zipfile.ZIP_STORED


@requires_zlib()
class DeflateBoundedDecompressTests(AbstractBoundedDecompressTests,
                                    unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED


@requires_bz2()
class Bzip2BoundedDecompressTests(AbstractBoundedDecompressTests,
                                  unittest.TestCase):
    compression = zipfile.ZIP_BZIP2


@requires_lzma()
class LzmaBoundedDecompressTests(AbstractBoundedDecompressTests,
                                 unittest.TestCase):
    compression = zipfile.ZIP_LZMA


@requires_zstd()
class ZstdBoundedDecompressTests(AbstractBoundedDecompressTests,
                                 unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD


class MonkeypatchedDecompressorTests(unittest.TestCase):
    # Some third-party projects monkey-patch _get_decompressor() to add
    # additional compression schemes. This can break at any time as the
    # internal compressor objects change.
    # To protect users, we try to keep this case working.
    # See also: GH-156002 and GH-113767.
    COMPRESSION = 99

    class Compressor:
        """Compressor with only the original BZ2Compressor API"""
        def compress(self, data):
            return data.swapcase()

        def flush(self):
            return b''

    class Decompressor:
        """Decompressor with only the 3.3+ BZ2Decompressor API"""
        eof = False

        def decompress(self, data):
            return data.swapcase()

    def setUp(self):
        orig_check_compression = zipfile._check_compression
        orig_get_compressor = zipfile._get_compressor
        orig_get_decompressor = zipfile._get_decompressor

        def check_compression(compression):
            if compression != self.COMPRESSION:
                orig_check_compression(compression)

        def get_compressor(compress_type, compresslevel=None):
            if compress_type == self.COMPRESSION:
                return self.Compressor()
            return orig_get_compressor(compress_type, compresslevel)

        def get_decompressor(compress_type):
            if compress_type == self.COMPRESSION:
                return self.Decompressor()
            return orig_get_decompressor(compress_type)

        self.enterContext(mock.patch.object(
            zipfile, '_check_compression', check_compression))
        self.enterContext(mock.patch.object(
            zipfile, '_get_compressor', get_compressor))
        self.enterContext(mock.patch.object(
            zipfile, '_get_decompressor', get_decompressor))

    def test_roundtrip_monkeypatched_decompressor(self):
        data = bytes(range(256)) * 8
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=self.COMPRESSION) as zf:
            zf.writestr("member", data)
        self.assertIn(data.swapcase(), buf.getvalue())
        with (ignore_warnings(category=DeprecationWarning,
                              message='.*two arguments.*'),
              zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf):
            self.assertEqual(zf.read("member"), data)
            with zf.open("member") as f:
                self.assertEqual(f.read(100), data[:100])
                self.assertEqual(f.read1(100), data[100:200])
                f.seek(-100, os.SEEK_END)
                self.assertEqual(f.read(), data[-100:])
                # Rewinding past the read buffer re-creates the decompressor.
                f.seek(0)
                self.assertEqual(f.read(), data)


class AbstractBadCrcTests:
    def test_testzip_with_bad_crc(self):
        """Tests that files with bad CRCs return their name from testzip."""
        zipdata = self.zip_with_bad_crc

        with zipfile.ZipFile(io.BytesIO(zipdata), mode="r") as zipf:
            # testzip returns the name of the first corrupt file, or None
            self.assertEqual('afile', zipf.testzip())

    def test_read_with_bad_crc(self):
        """Tests that files with bad CRCs raise a BadZipFile exception when read."""
        zipdata = self.zip_with_bad_crc

        # Using ZipFile.read()
        with zipfile.ZipFile(io.BytesIO(zipdata), mode="r") as zipf:
            self.assertRaises(zipfile.BadZipFile, zipf.read, 'afile')

        # Using ZipExtFile.read()
        with zipfile.ZipFile(io.BytesIO(zipdata), mode="r") as zipf:
            with zipf.open('afile', 'r') as corrupt_file:
                self.assertRaises(zipfile.BadZipFile, corrupt_file.read)

        # Same with small reads (in order to exercise the buffering logic)
        with zipfile.ZipFile(io.BytesIO(zipdata), mode="r") as zipf:
            with zipf.open('afile', 'r') as corrupt_file:
                corrupt_file.MIN_READ_SIZE = 2
                with self.assertRaises(zipfile.BadZipFile):
                    while corrupt_file.read(2):
                        pass


class StoredBadCrcTests(AbstractBadCrcTests, unittest.TestCase):
    compression = zipfile.ZIP_STORED
    zip_with_bad_crc = (
        b'PK\003\004\024\0\0\0\0\0 \213\212;:r'
        b'\253\377\f\0\0\0\f\0\0\0\005\0\0\000af'
        b'ilehello,AworldP'
        b'K\001\002\024\003\024\0\0\0\0\0 \213\212;:'
        b'r\253\377\f\0\0\0\f\0\0\0\005\0\0\0\0'
        b'\0\0\0\0\0\0\0\200\001\0\0\0\000afi'
        b'lePK\005\006\0\0\0\0\001\0\001\0003\000'
        b'\0\0/\0\0\0\0\0')

@requires_zlib()
class DeflateBadCrcTests(AbstractBadCrcTests, unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED
    zip_with_bad_crc = (
        b'PK\x03\x04\x14\x00\x00\x00\x08\x00n}\x0c=FA'
        b'KE\x10\x00\x00\x00n\x00\x00\x00\x05\x00\x00\x00af'
        b'ile\xcbH\xcd\xc9\xc9W(\xcf/\xcaI\xc9\xa0'
        b'=\x13\x00PK\x01\x02\x14\x03\x14\x00\x00\x00\x08\x00n'
        b'}\x0c=FAKE\x10\x00\x00\x00n\x00\x00\x00\x05'
        b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x80\x01\x00\x00\x00'
        b'\x00afilePK\x05\x06\x00\x00\x00\x00\x01\x00'
        b'\x01\x003\x00\x00\x003\x00\x00\x00\x00\x00')

@requires_bz2()
class Bzip2BadCrcTests(AbstractBadCrcTests, unittest.TestCase):
    compression = zipfile.ZIP_BZIP2
    zip_with_bad_crc = (
        b'PK\x03\x04\x14\x03\x00\x00\x0c\x00nu\x0c=FA'
        b'KE8\x00\x00\x00n\x00\x00\x00\x05\x00\x00\x00af'
        b'ileBZh91AY&SY\xd4\xa8\xca'
        b'\x7f\x00\x00\x0f\x11\x80@\x00\x06D\x90\x80 \x00 \xa5'
        b'P\xd9!\x03\x03\x13\x13\x13\x89\xa9\xa9\xc2u5:\x9f'
        b'\x8b\xb9"\x9c(HjTe?\x80PK\x01\x02\x14'
        b'\x03\x14\x03\x00\x00\x0c\x00nu\x0c=FAKE8'
        b'\x00\x00\x00n\x00\x00\x00\x05\x00\x00\x00\x00\x00\x00\x00\x00'
        b'\x00 \x80\x80\x81\x00\x00\x00\x00afilePK'
        b'\x05\x06\x00\x00\x00\x00\x01\x00\x01\x003\x00\x00\x00[\x00'
        b'\x00\x00\x00\x00')

@requires_lzma()
class LzmaBadCrcTests(AbstractBadCrcTests, unittest.TestCase):
    compression = zipfile.ZIP_LZMA
    zip_with_bad_crc = (
        b'PK\x03\x04\x14\x03\x00\x00\x0e\x00nu\x0c=FA'
        b'KE\x1b\x00\x00\x00n\x00\x00\x00\x05\x00\x00\x00af'
        b'ile\t\x04\x05\x00]\x00\x00\x00\x04\x004\x19I'
        b'\xee\x8d\xe9\x17\x89:3`\tq!.8\x00PK'
        b'\x01\x02\x14\x03\x14\x03\x00\x00\x0e\x00nu\x0c=FA'
        b'KE\x1b\x00\x00\x00n\x00\x00\x00\x05\x00\x00\x00\x00\x00'
        b'\x00\x00\x00\x00 \x80\x80\x81\x00\x00\x00\x00afil'
        b'ePK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x003\x00\x00'
        b'\x00>\x00\x00\x00\x00\x00')

@requires_zstd()
class ZstdBadCrcTests(AbstractBadCrcTests, unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD
    zip_with_bad_crc = (
        b'PK\x03\x04?\x00\x00\x00]\x00\x00\x00!\x00V\xb1\x17J\x14\x00'
        b'\x00\x00\x0b\x00\x00\x00\x05\x00\x00\x00afile(\xb5/\xfd\x00'
        b'XY\x00\x00Hello WorldPK\x01\x02?\x03?\x00\x00\x00]\x00\x00\x00'
        b'!\x00V\xb0\x17J\x14\x00\x00\x00\x0b\x00\x00\x00\x05\x00\x00\x00'
        b'\x00\x00\x00\x00\x00\x00\x00\x00\x80\x01\x00\x00\x00\x00afilePK'
        b'\x05\x06\x00\x00\x00\x00\x01\x00\x01\x003\x00\x00\x007\x00\x00\x00'
        b'\x00\x00')

class DecryptionTests(unittest.TestCase):
    """Check that ZIP decryption works. Since the library does not
    support encryption at the moment, we use a pre-generated encrypted
    ZIP file."""

    data = (
        b'PK\x03\x04\x14\x00\x01\x00\x00\x00n\x92i.#y\xef?&\x00\x00\x00\x1a\x00'
        b'\x00\x00\x08\x00\x00\x00test.txt\xfa\x10\xa0gly|\xfa-\xc5\xc0=\xf9y'
        b'\x18\xe0\xa8r\xb3Z}Lg\xbc\xae\xf9|\x9b\x19\xe4\x8b\xba\xbb)\x8c\xb0\xdbl'
        b'PK\x01\x02\x14\x00\x14\x00\x01\x00\x00\x00n\x92i.#y\xef?&\x00\x00\x00'
        b'\x1a\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00\x00\x01\x00 \x00\xb6\x81'
        b'\x00\x00\x00\x00test.txtPK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x006\x00'
        b'\x00\x00L\x00\x00\x00\x00\x00' )
    data2 = (
        b'PK\x03\x04\x14\x00\t\x00\x08\x00\xcf}38xu\xaa\xb2\x14\x00\x00\x00\x00\x02'
        b'\x00\x00\x04\x00\x15\x00zeroUT\t\x00\x03\xd6\x8b\x92G\xda\x8b\x92GUx\x04'
        b'\x00\xe8\x03\xe8\x03\xc7<M\xb5a\xceX\xa3Y&\x8b{oE\xd7\x9d\x8c\x98\x02\xc0'
        b'PK\x07\x08xu\xaa\xb2\x14\x00\x00\x00\x00\x02\x00\x00PK\x01\x02\x17\x03'
        b'\x14\x00\t\x00\x08\x00\xcf}38xu\xaa\xb2\x14\x00\x00\x00\x00\x02\x00\x00'
        b'\x04\x00\r\x00\x00\x00\x00\x00\x00\x00\x00\x00\xa4\x81\x00\x00\x00\x00ze'
        b'roUT\x05\x00\x03\xd6\x8b\x92GUx\x00\x00PK\x05\x06\x00\x00\x00\x00\x01'
        b'\x00\x01\x00?\x00\x00\x00[\x00\x00\x00\x00\x00' )

    plain = b'zipfile.py encryption test'
    plain2 = b'\x00'*512

    def setUp(self):
        with open(TESTFN, "wb") as fp:
            fp.write(self.data)
        self.zip = zipfile.ZipFile(TESTFN, "r")
        with open(TESTFN2, "wb") as fp:
            fp.write(self.data2)
        self.zip2 = zipfile.ZipFile(TESTFN2, "r")

    def tearDown(self):
        self.zip.close()
        os.unlink(TESTFN)
        self.zip2.close()
        os.unlink(TESTFN2)

    def test_no_password(self):
        # Reading the encrypted file without password
        # must generate a RunTime exception
        self.assertRaises(RuntimeError, self.zip.read, "test.txt")
        self.assertRaises(RuntimeError, self.zip2.read, "zero")

    def test_bad_password(self):
        self.zip.setpassword(b"perl")
        self.assertRaises(RuntimeError, self.zip.read, "test.txt")
        self.zip2.setpassword(b"perl")
        self.assertRaises(RuntimeError, self.zip2.read, "zero")

    @requires_zlib()
    def test_good_password(self):
        self.zip.setpassword(b"python")
        self.assertEqual(self.zip.read("test.txt"), self.plain)
        self.zip2.setpassword(b"12345")
        self.assertEqual(self.zip2.read("zero"), self.plain2)

    def test_unicode_password(self):
        expected_msg = "pwd: expected bytes, got str"

        with self.assertRaisesRegex(TypeError, expected_msg):
            self.zip.setpassword("unicode")

        with self.assertRaisesRegex(TypeError, expected_msg):
            self.zip.read("test.txt", "python")

        with self.assertRaisesRegex(TypeError, expected_msg):
            self.zip.open("test.txt", pwd="python")

        with self.assertRaisesRegex(TypeError, expected_msg):
            self.zip.extract("test.txt", pwd="python")

        with self.assertRaisesRegex(TypeError, expected_msg):
            self.zip.pwd = "python"
            self.zip.open("test.txt")

    def test_seek_tell(self):
        self.zip.setpassword(b"python")
        txt = self.plain
        test_word = b'encryption'
        bloc = txt.find(test_word)
        bloc_len = len(test_word)
        with self.zip.open("test.txt", "r") as fp:
            fp.seek(bloc, os.SEEK_SET)
            self.assertEqual(fp.tell(), bloc)
            fp.seek(-bloc, os.SEEK_CUR)
            self.assertEqual(fp.tell(), 0)
            fp.seek(bloc, os.SEEK_CUR)
            self.assertEqual(fp.tell(), bloc)
            self.assertEqual(fp.read(bloc_len), txt[bloc:bloc+bloc_len])

            # Make sure that the second read after seeking back beyond
            # _readbuffer returns the same content (ie. rewind to the start of
            # the file to read forward to the required position).
            old_read_size = fp.MIN_READ_SIZE
            fp.MIN_READ_SIZE = 1
            fp._readbuffer = b''
            fp._offset = 0
            fp.seek(0, os.SEEK_SET)
            self.assertEqual(fp.tell(), 0)
            fp.seek(bloc, os.SEEK_CUR)
            self.assertEqual(fp.read(bloc_len), txt[bloc:bloc+bloc_len])
            fp.MIN_READ_SIZE = old_read_size

            fp.seek(0, os.SEEK_END)
            self.assertEqual(fp.tell(), len(txt))
            fp.seek(0, os.SEEK_SET)
            self.assertEqual(fp.tell(), 0)

            # Read the file completely to definitely call any eof integrity
            # checks (crc) and make sure they still pass.
            fp.read()


class AbstractTestsWithRandomBinaryFiles:
    @classmethod
    def setUpClass(cls):
        datacount = randint(16, 64)*1024 + randint(1, 1024)
        cls.data = b''.join(struct.pack('<f', random()*randint(-1000, 1000))
                            for i in range(datacount))

    def setUp(self):
        # Make a source file with some lines
        with open(TESTFN, "wb") as fp:
            fp.write(self.data)

    def tearDown(self):
        unlink(TESTFN)
        unlink(TESTFN2)

    def make_test_archive(self, f, compression):
        # Create the ZIP archive
        with zipfile.ZipFile(f, "w", compression) as zipfp:
            zipfp.write(TESTFN, "another.name")
            zipfp.write(TESTFN, TESTFN)

    def zip_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r", compression) as zipfp:
            testdata = zipfp.read(TESTFN)
            self.assertEqual(len(testdata), len(self.data))
            self.assertEqual(testdata, self.data)
            self.assertEqual(zipfp.read("another.name"), self.data)

    def test_read(self):
        for f in get_files(self):
            self.zip_test(f, self.compression)

    def zip_open_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r", compression) as zipfp:
            zipdata1 = []
            with zipfp.open(TESTFN) as zipopen1:
                while True:
                    read_data = zipopen1.read(256)
                    if not read_data:
                        break
                    zipdata1.append(read_data)

            zipdata2 = []
            with zipfp.open("another.name") as zipopen2:
                while True:
                    read_data = zipopen2.read(256)
                    if not read_data:
                        break
                    zipdata2.append(read_data)

            testdata1 = b''.join(zipdata1)
            self.assertEqual(len(testdata1), len(self.data))
            self.assertEqual(testdata1, self.data)

            testdata2 = b''.join(zipdata2)
            self.assertEqual(len(testdata2), len(self.data))
            self.assertEqual(testdata2, self.data)

    def test_open(self):
        for f in get_files(self):
            self.zip_open_test(f, self.compression)

    def zip_random_open_test(self, f, compression):
        self.make_test_archive(f, compression)

        # Read the ZIP archive
        with zipfile.ZipFile(f, "r", compression) as zipfp:
            zipdata1 = []
            with zipfp.open(TESTFN) as zipopen1:
                while True:
                    read_data = zipopen1.read(randint(1, 1024))
                    if not read_data:
                        break
                    zipdata1.append(read_data)

            testdata = b''.join(zipdata1)
            self.assertEqual(len(testdata), len(self.data))
            self.assertEqual(testdata, self.data)

    def test_random_open(self):
        for f in get_files(self):
            self.zip_random_open_test(f, self.compression)


class StoredTestsWithRandomBinaryFiles(AbstractTestsWithRandomBinaryFiles,
                                       unittest.TestCase):
    compression = zipfile.ZIP_STORED

@requires_zlib()
class DeflateTestsWithRandomBinaryFiles(AbstractTestsWithRandomBinaryFiles,
                                        unittest.TestCase):
    compression = zipfile.ZIP_DEFLATED

@requires_bz2()
class Bzip2TestsWithRandomBinaryFiles(AbstractTestsWithRandomBinaryFiles,
                                      unittest.TestCase):
    compression = zipfile.ZIP_BZIP2

@requires_lzma()
class LzmaTestsWithRandomBinaryFiles(AbstractTestsWithRandomBinaryFiles,
                                     unittest.TestCase):
    compression = zipfile.ZIP_LZMA

@requires_zstd()
class ZstdTestsWithRandomBinaryFiles(AbstractTestsWithRandomBinaryFiles,
                                     unittest.TestCase):
    compression = zipfile.ZIP_ZSTANDARD

# Provide the tell() method but not seek()
class Tellable:
    def __init__(self, fp):
        self.fp = fp
        self.offset = 0

    def write(self, data):
        n = self.fp.write(data)
        self.offset += n
        return n

    def tell(self):
        return self.offset

    def flush(self):
        self.fp.flush()

class Unseekable:
    def __init__(self, fp):
        self.fp = fp

    def write(self, data):
        return self.fp.write(data)

    def flush(self):
        self.fp.flush()

class UnseekableTests(unittest.TestCase):
    def test_writestr(self):
        for wrapper in (lambda f: f), Tellable, Unseekable:
            with self.subTest(wrapper=wrapper):
                f = io.BytesIO()
                f.write(b'abc')
                bf = io.BufferedWriter(f)
                with zipfile.ZipFile(wrapper(bf), 'w', zipfile.ZIP_STORED) as zipfp:
                    zipfp.writestr('ones', b'111')
                    zipfp.writestr('twos', b'222')
                self.assertEqual(f.getvalue()[:5], b'abcPK')
                with zipfile.ZipFile(f, mode='r') as zipf:
                    with zipf.open('ones') as zopen:
                        self.assertEqual(zopen.read(), b'111')
                    with zipf.open('twos') as zopen:
                        self.assertEqual(zopen.read(), b'222')

    def test_write(self):
        for wrapper in (lambda f: f), Tellable, Unseekable:
            with self.subTest(wrapper=wrapper):
                f = io.BytesIO()
                f.write(b'abc')
                bf = io.BufferedWriter(f)
                with zipfile.ZipFile(wrapper(bf), 'w', zipfile.ZIP_STORED) as zipfp:
                    self.addCleanup(unlink, TESTFN)
                    with open(TESTFN, 'wb') as f2:
                        f2.write(b'111')
                    zipfp.write(TESTFN, 'ones')
                    with open(TESTFN, 'wb') as f2:
                        f2.write(b'222')
                    zipfp.write(TESTFN, 'twos')
                self.assertEqual(f.getvalue()[:5], b'abcPK')
                with zipfile.ZipFile(f, mode='r') as zipf:
                    with zipf.open('ones') as zopen:
                        self.assertEqual(zopen.read(), b'111')
                    with zipf.open('twos') as zopen:
                        self.assertEqual(zopen.read(), b'222')

    def test_open_write(self):
        for wrapper in (lambda f: f), Tellable, Unseekable:
            with self.subTest(wrapper=wrapper):
                f = io.BytesIO()
                f.write(b'abc')
                bf = io.BufferedWriter(f)
                with zipfile.ZipFile(wrapper(bf), 'w', zipfile.ZIP_STORED) as zipf:
                    with zipf.open('ones', 'w') as zopen:
                        zopen.write(b'111')
                    with zipf.open('twos', 'w') as zopen:
                        zopen.write(b'222')
                self.assertEqual(f.getvalue()[:5], b'abcPK')
                with zipfile.ZipFile(f) as zipf:
                    self.assertEqual(zipf.read('ones'), b'111')
                    self.assertEqual(zipf.read('twos'), b'222')


@requires_zlib()
class TestsWithMultipleOpens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data1 = b'111' + randbytes(10000)
        cls.data2 = b'222' + randbytes(10000)

    def make_test_archive(self, f):
        # Create the ZIP archive
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as zipfp:
            zipfp.writestr('ones', self.data1)
            zipfp.writestr('twos', self.data2)

    def test_same_file(self):
        # Verify that (when the ZipFile is in control of creating file objects)
        # multiple open() calls can be made without interfering with each other.
        for f in get_files(self):
            self.make_test_archive(f)
            with zipfile.ZipFile(f, mode="r") as zipf:
                with zipf.open('ones') as zopen1, zipf.open('ones') as zopen2:
                    data1 = zopen1.read(500)
                    data2 = zopen2.read(500)
                    data1 += zopen1.read()
                    data2 += zopen2.read()
                self.assertEqual(data1, data2)
                self.assertEqual(data1, self.data1)

    def test_different_file(self):
        # Verify that (when the ZipFile is in control of creating file objects)
        # multiple open() calls can be made without interfering with each other.
        for f in get_files(self):
            self.make_test_archive(f)
            with zipfile.ZipFile(f, mode="r") as zipf:
                with zipf.open('ones') as zopen1, zipf.open('twos') as zopen2:
                    data1 = zopen1.read(500)
                    data2 = zopen2.read(500)
                    data1 += zopen1.read()
                    data2 += zopen2.read()
                self.assertEqual(data1, self.data1)
                self.assertEqual(data2, self.data2)

    def test_interleaved(self):
        # Verify that (when the ZipFile is in control of creating file objects)
        # multiple open() calls can be made without interfering with each other.
        for f in get_files(self):
            self.make_test_archive(f)
            with zipfile.ZipFile(f, mode="r") as zipf:
                with zipf.open('ones') as zopen1:
                    data1 = zopen1.read(500)
                    with zipf.open('twos') as zopen2:
                        data2 = zopen2.read(500)
                        data1 += zopen1.read()
                        data2 += zopen2.read()
                self.assertEqual(data1, self.data1)
                self.assertEqual(data2, self.data2)

    def test_read_after_close(self):
        for f in get_files(self):
            self.make_test_archive(f)
            with contextlib.ExitStack() as stack:
                with zipfile.ZipFile(f, 'r') as zipf:
                    zopen1 = stack.enter_context(zipf.open('ones'))
                    zopen2 = stack.enter_context(zipf.open('twos'))
                data1 = zopen1.read(500)
                data2 = zopen2.read(500)
                data1 += zopen1.read()
                data2 += zopen2.read()
            self.assertEqual(data1, self.data1)
            self.assertEqual(data2, self.data2)

    def test_read_after_write(self):
        for f in get_files(self):
            with zipfile.ZipFile(f, 'w', zipfile.ZIP_DEFLATED) as zipf:
                zipf.writestr('ones', self.data1)
                zipf.writestr('twos', self.data2)
                with zipf.open('ones') as zopen1:
                    data1 = zopen1.read(500)
            self.assertEqual(data1, self.data1[:500])
            with zipfile.ZipFile(f, 'r') as zipf:
                data1 = zipf.read('ones')
                data2 = zipf.read('twos')
            self.assertEqual(data1, self.data1)
            self.assertEqual(data2, self.data2)

    def test_write_after_read(self):
        for f in get_files(self):
            with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as zipf:
                zipf.writestr('ones', self.data1)
                with zipf.open('ones') as zopen1:
                    zopen1.read(500)
                    zipf.writestr('twos', self.data2)
            with zipfile.ZipFile(f, 'r') as zipf:
                data1 = zipf.read('ones')
                data2 = zipf.read('twos')
            self.assertEqual(data1, self.data1)
            self.assertEqual(data2, self.data2)

    def test_many_opens(self):
        # Verify that read() and open() promptly close the file descriptor,
        # and don't rely on the garbage collector to free resources.
        startcount = fd_count()
        self.make_test_archive(TESTFN2)
        with zipfile.ZipFile(TESTFN2, mode="r") as zipf:
            for x in range(100):
                zipf.read('ones')
                with zipf.open('ones') as zopen1:
                    pass
        self.assertEqual(startcount, fd_count())

    def test_write_while_reading(self):
        with zipfile.ZipFile(TESTFN2, 'w', zipfile.ZIP_DEFLATED) as zipf:
            zipf.writestr('ones', self.data1)
        with zipfile.ZipFile(TESTFN2, 'a', zipfile.ZIP_DEFLATED) as zipf:
            with zipf.open('ones', 'r') as r1:
                data1 = r1.read(500)
                with zipf.open('twos', 'w') as w1:
                    w1.write(self.data2)
                data1 += r1.read()
        self.assertEqual(data1, self.data1)
        with zipfile.ZipFile(TESTFN2) as zipf:
            self.assertEqual(zipf.read('twos'), self.data2)

    def tearDown(self):
        unlink(TESTFN2)


class TestWithDirectory(unittest.TestCase):
    def setUp(self):
        os.mkdir(TESTFN2)

    def test_extract_dir(self):
        with zipfile.ZipFile(findfile("zipdir.zip", subdir="archivetestdata")) as zipf:
            zipf.extractall(TESTFN2)
        self.assertTrue(os.path.isdir(os.path.join(TESTFN2, "a")))
        self.assertTrue(os.path.isdir(os.path.join(TESTFN2, "a", "b")))
        self.assertTrue(os.path.exists(os.path.join(TESTFN2, "a", "b", "c")))

    def test_bug_6050(self):
        # Extraction should succeed if directories already exist
        os.mkdir(os.path.join(TESTFN2, "a"))
        self.test_extract_dir()

    def test_extract_dir_backslash(self):
        zfname = findfile("zipdir_backslash.zip", subdir="archivetestdata")
        with zipfile.ZipFile(zfname) as zipf:
            zipf.extractall(TESTFN2)
        if os.name == 'nt':
            self.assertTrue(os.path.isdir(os.path.join(TESTFN2, "a")))
            self.assertTrue(os.path.isdir(os.path.join(TESTFN2, "a", "b")))
            self.assertTrue(os.path.isfile(os.path.join(TESTFN2, "a", "b", "c")))
            self.assertTrue(os.path.isdir(os.path.join(TESTFN2, "d")))
            self.assertTrue(os.path.isdir(os.path.join(TESTFN2, "d", "e")))
        else:
            self.assertTrue(os.path.isfile(os.path.join(TESTFN2, "a\\b\\c")))
            self.assertTrue(os.path.isfile(os.path.join(TESTFN2, "d\\e\\")))
            self.assertFalse(os.path.exists(os.path.join(TESTFN2, "a")))
            self.assertFalse(os.path.exists(os.path.join(TESTFN2, "d")))

    def test_write_dir(self):
        dirpath = os.path.join(TESTFN2, "x")
        os.mkdir(dirpath)
        mode = os.stat(dirpath).st_mode & 0xFFFF
        with zipfile.ZipFile(TESTFN, "w") as zipf:
            zipf.write(dirpath)
            zinfo = zipf.filelist[0]
            self.assertEndsWith(zinfo.filename, "/x/")
            self.assertEqual(zinfo.external_attr, (mode << 16) | 0x10)
            zipf.write(dirpath, "y")
            zinfo = zipf.filelist[1]
            self.assertEqual(zinfo.filename, "y/")
            self.assertEqual(zinfo.external_attr, (mode << 16) | 0x10)
        with zipfile.ZipFile(TESTFN, "r") as zipf:
            zinfo = zipf.filelist[0]
            self.assertEndsWith(zinfo.filename, "/x/")
            self.assertEqual(zinfo.external_attr, (mode << 16) | 0x10)
            zinfo = zipf.filelist[1]
            self.assertEqual(zinfo.filename, "y/")
            self.assertEqual(zinfo.external_attr, (mode << 16) | 0x10)
            target = os.path.join(TESTFN2, "target")
            os.mkdir(target)
            zipf.extractall(target)
            self.assertTrue(os.path.isdir(os.path.join(target, "y")))
            self.assertEqual(len(os.listdir(target)), 2)

    def test_writestr_dir(self):
        os.mkdir(os.path.join(TESTFN2, "x"))
        with zipfile.ZipFile(TESTFN, "w") as zipf:
            zipf.writestr("x/", b'')
            zinfo = zipf.filelist[0]
            self.assertEqual(zinfo.filename, "x/")
            self.assertEqual(zinfo.external_attr, (0o40775 << 16) | 0x10)
        with zipfile.ZipFile(TESTFN, "r") as zipf:
            zinfo = zipf.filelist[0]
            self.assertEndsWith(zinfo.filename, "x/")
            self.assertEqual(zinfo.external_attr, (0o40775 << 16) | 0x10)
            target = os.path.join(TESTFN2, "target")
            os.mkdir(target)
            zipf.extractall(target)
            self.assertTrue(os.path.isdir(os.path.join(target, "x")))
            self.assertEqual(os.listdir(target), ["x"])

    def test_mkdir(self):
        with zipfile.ZipFile(TESTFN, "w") as zf:
            zf.mkdir("directory")
            zinfo = zf.filelist[0]
            self.assertEqual(zinfo.filename, "directory/")
            self.assertEqual(zinfo.external_attr, (0o40777 << 16) | 0x10)

            zf.mkdir("directory2/")
            zinfo = zf.filelist[1]
            self.assertEqual(zinfo.filename, "directory2/")
            self.assertEqual(zinfo.external_attr, (0o40777 << 16) | 0x10)

            zf.mkdir("directory3", mode=0o777)
            zinfo = zf.filelist[2]
            self.assertEqual(zinfo.filename, "directory3/")
            self.assertEqual(zinfo.external_attr, (0o40777 << 16) | 0x10)

            old_zinfo = zipfile.ZipInfo("directory4/")
            old_zinfo.external_attr = (0o40777 << 16) | 0x10
            old_zinfo.CRC = 0
            old_zinfo.file_size = 0
            old_zinfo.compress_size = 0
            zf.mkdir(old_zinfo)
            new_zinfo = zf.filelist[3]
            self.assertEqual(old_zinfo.filename, "directory4/")
            self.assertEqual(old_zinfo.external_attr, new_zinfo.external_attr)

            target = os.path.join(TESTFN2, "target")
            os.mkdir(target)
            zf.extractall(target)
            self.assertEqual(set(os.listdir(target)), {"directory", "directory2", "directory3", "directory4"})

        with self.assertRaises(ValueError):
            zf.mkdir("closed")

    def test_create_directory_with_write(self):
        with zipfile.ZipFile(TESTFN, "w") as zf:
            zf.writestr(zipfile.ZipInfo('directory/'), '')

            zinfo = zf.filelist[0]
            self.assertEqual(zinfo.filename, "directory/")

            directory = os.path.join(TESTFN2, "directory2")
            os.mkdir(directory)
            mode = os.stat(directory).st_mode & 0xFFFF
            zf.write(directory, arcname="directory2/")
            zinfo = zf.filelist[1]
            self.assertEqual(zinfo.filename, "directory2/")
            self.assertEqual(zinfo.external_attr, (mode << 16) | 0x10)

            target = os.path.join(TESTFN2, "target")
            os.mkdir(target)
            zf.extractall(target)

            self.assertEqual(set(os.listdir(target)), {"directory", "directory2"})

    def test_root_folder_in_zipfile(self):
        """
        gh-112795: Some tools or self constructed codes will add '/' folder to
        the zip file, this is a strange behavior, but we should support it.
        """
        in_memory_file = io.BytesIO()
        with zipfile.ZipFile(in_memory_file, "w") as zf:
            zf.mkdir('/')
            zf.writestr('./a.txt', 'aaa')
            zf.extractall(TESTFN2)

    def tearDown(self):
        rmtree(TESTFN2)
        if os.path.exists(TESTFN):
            unlink(TESTFN)


class ZipInfoTests(unittest.TestCase):
    def test_from_file(self):
        zi = zipfile.ZipInfo.from_file(__file__)
        self.assertEqual(posixpath.basename(zi.filename), 'test_core.py')
        self.assertFalse(zi.is_dir())
        self.assertEqual(zi.file_size, os.path.getsize(__file__))

    def test_from_file_pathlike(self):
        zi = zipfile.ZipInfo.from_file(FakePath(__file__))
        self.assertEqual(posixpath.basename(zi.filename), 'test_core.py')
        self.assertFalse(zi.is_dir())
        self.assertEqual(zi.file_size, os.path.getsize(__file__))

    def test_from_file_bytes(self):
        zi = zipfile.ZipInfo.from_file(os.fsencode(__file__), 'test')
        self.assertEqual(posixpath.basename(zi.filename), 'test')
        self.assertFalse(zi.is_dir())
        self.assertEqual(zi.file_size, os.path.getsize(__file__))

    def test_from_file_fileno(self):
        with open(__file__, 'rb') as f:
            zi = zipfile.ZipInfo.from_file(f.fileno(), 'test')
            self.assertEqual(posixpath.basename(zi.filename), 'test')
            self.assertFalse(zi.is_dir())
            self.assertEqual(zi.file_size, os.path.getsize(__file__))

    def test_from_dir(self):
        dirpath = os.path.dirname(os.path.abspath(__file__))
        zi = zipfile.ZipInfo.from_file(dirpath, 'stdlib_tests')
        self.assertEqual(zi.filename, 'stdlib_tests/')
        self.assertTrue(zi.is_dir())
        self.assertEqual(zi.compress_type, zipfile.ZIP_STORED)
        self.assertEqual(zi.file_size, 0)

    def test_compresslevel_property(self):
        zinfo = zipfile.ZipInfo("xxx")
        self.assertFalse(zinfo._compresslevel)
        self.assertFalse(zinfo.compress_level)
        zinfo._compresslevel = 99  # test the legacy @property.setter
        self.assertEqual(zinfo.compress_level, 99)
        self.assertEqual(zinfo._compresslevel, 99)
        zinfo.compress_level = 8
        self.assertEqual(zinfo.compress_level, 8)
        self.assertEqual(zinfo._compresslevel, 8)


class CommandLineTest(unittest.TestCase):

    def zipfilecmd(self, *args, **kwargs):
        rc, out, err = script_helper.assert_python_ok('-m', 'zipfile', *args,
                                                      **kwargs)
        return out.replace(os.linesep.encode(), b'\n')

    def zipfilecmd_failure(self, *args):
        return script_helper.assert_python_failure('-m', 'zipfile', *args)

    def test_bad_use(self):
        rc, out, err = self.zipfilecmd_failure()
        self.assertEqual(out, b'')
        self.assertIn(b'usage', err.lower())
        self.assertIn(b'error', err.lower())
        self.assertIn(b'required', err.lower())
        rc, out, err = self.zipfilecmd_failure('-l', '')
        self.assertEqual(out, b'')
        self.assertNotEqual(err.strip(), b'')

    def test_test_command(self):
        zip_name = findfile('zipdir.zip', subdir='archivetestdata')
        for opt in '-t', '--test':
            out = self.zipfilecmd(opt, zip_name)
            self.assertEqual(out.rstrip(), b'Done testing')
        zip_name = findfile('testtar.tar')
        rc, out, err = self.zipfilecmd_failure('-t', zip_name)
        self.assertEqual(out, b'')

    def test_list_command(self):
        zip_name = findfile('zipdir.zip', subdir='archivetestdata')
        t = io.StringIO()
        with zipfile.ZipFile(zip_name, 'r') as tf:
            tf.printdir(t)
        expected = t.getvalue().encode('ascii', 'backslashreplace')
        for opt in '-l', '--list':
            out = self.zipfilecmd(opt, zip_name,
                                  PYTHONIOENCODING='ascii:backslashreplace')
            self.assertEqual(out, expected)

    @requires_zlib()
    def test_create_command(self):
        self.addCleanup(unlink, TESTFN)
        with open(TESTFN, 'w', encoding='utf-8') as f:
            f.write('test 1')
        os.mkdir(TESTFNDIR)
        self.addCleanup(rmtree, TESTFNDIR)
        with open(os.path.join(TESTFNDIR, 'file.txt'), 'w', encoding='utf-8') as f:
            f.write('test 2')
        files = [TESTFN, TESTFNDIR]
        namelist = [TESTFN, TESTFNDIR + '/', TESTFNDIR + '/file.txt']
        for opt in '-c', '--create':
            try:
                out = self.zipfilecmd(opt, TESTFN2, *files)
                self.assertEqual(out, b'')
                with zipfile.ZipFile(TESTFN2) as zf:
                    self.assertEqual(zf.namelist(), namelist)
                    self.assertEqual(zf.read(namelist[0]), b'test 1')
                    self.assertEqual(zf.read(namelist[2]), b'test 2')
            finally:
                unlink(TESTFN2)

    def test_extract_command(self):
        zip_name = findfile('zipdir.zip', subdir='archivetestdata')
        for opt in '-e', '--extract':
            with temp_dir() as extdir:
                out = self.zipfilecmd(opt, zip_name, extdir)
                self.assertEqual(out, b'')
                with zipfile.ZipFile(zip_name) as zf:
                    for zi in zf.infolist():
                        path = os.path.join(extdir,
                                    zi.filename.replace('/', os.sep))
                        if zi.is_dir():
                            self.assertTrue(os.path.isdir(path))
                        else:
                            self.assertTrue(os.path.isfile(path))
                            with open(path, 'rb') as f:
                                self.assertEqual(f.read(), zf.read(zi))


class TestExecutablePrependedZip(unittest.TestCase):
    """Test our ability to open zip files with an executable prepended."""

    def setUp(self):
        self.exe_zip = findfile('exe_with_zip', subdir='archivetestdata')
        self.exe_zip64 = findfile('exe_with_z64', subdir='archivetestdata')

    def _test_zip_works(self, name):
        # bpo28494 sanity check: ensure is_zipfile works on these.
        self.assertTrue(zipfile.is_zipfile(name),
                        f'is_zipfile failed on {name}')
        # Ensure we can operate on these via ZipFile.
        with zipfile.ZipFile(name) as zipfp:
            for n in zipfp.namelist():
                data = zipfp.read(n)
                self.assertIn(b'FAVORITE_NUMBER', data)

    def test_read_zip_with_exe_prepended(self):
        self._test_zip_works(self.exe_zip)

    def test_read_zip64_with_exe_prepended(self):
        self._test_zip_works(self.exe_zip64)

    @unittest.skipUnless(sys.executable, 'sys.executable required.')
    @unittest.skipUnless(os.access('/bin/bash', os.X_OK),
                         'Test relies on #!/bin/bash working.')
    @requires_subprocess()
    def test_execute_zip2(self):
        output = subprocess.check_output([self.exe_zip, sys.executable])
        self.assertIn(b'number in executable: 5', output)

    @unittest.skipUnless(sys.executable, 'sys.executable required.')
    @unittest.skipUnless(os.access('/bin/bash', os.X_OK),
                         'Test relies on #!/bin/bash working.')
    @requires_subprocess()
    def test_execute_zip64(self):
        output = subprocess.check_output([self.exe_zip64, sys.executable])
        self.assertIn(b'number in executable: 5', output)


class EncodedMetadataTests(unittest.TestCase):
    file_names = ['\u4e00', '\u4e8c', '\u4e09']  # Han 'one', 'two', 'three'
    file_content = [
        "This is pure ASCII.\n".encode('ascii'),
        # This is modern Japanese. (UTF-8)
        "\u3053\u308c\u306f\u73fe\u4ee3\u7684\u65e5\u672c\u8a9e\u3067\u3059\u3002\n".encode('utf-8'),
        # This is obsolete Japanese. (Shift JIS)
        "\u3053\u308c\u306f\u53e4\u3044\u65e5\u672c\u8a9e\u3067\u3059\u3002\n".encode('shift_jis'),
    ]

    def setUp(self):
        self.addCleanup(unlink, TESTFN)
        # Create .zip of 3 members with Han names encoded in Shift JIS.
        # Each name is 1 Han character encoding to 2 bytes in Shift JIS.
        # The ASCII names are arbitrary as long as they are length 2 and
        # not otherwise contained in the zip file.
        # Data elements are encoded bytes (ascii, utf-8, shift_jis).
        placeholders = ["n1", "n2"] + self.file_names[2:]
        with zipfile.ZipFile(TESTFN, mode="w") as tf:
            for temp, content in zip(placeholders, self.file_content):
                tf.writestr(temp, content, zipfile.ZIP_STORED)
        # Hack in the Shift JIS names with flag bit 11 (UTF-8) unset.
        with open(TESTFN, "rb") as tf:
            data = tf.read()
        for name, temp in zip(self.file_names, placeholders[:2]):
            data = data.replace(temp.encode('ascii'),
                                name.encode('shift_jis'))
        with open(TESTFN, "wb") as tf:
            tf.write(data)

    def _test_read(self, zipfp, expected_names, expected_content):
        # Check the namelist
        names = zipfp.namelist()
        self.assertEqual(sorted(names), sorted(expected_names))

        # Check infolist
        infos = zipfp.infolist()
        names = [zi.filename for zi in infos]
        self.assertEqual(sorted(names), sorted(expected_names))

        # check getinfo
        for name, content in zip(expected_names, expected_content):
            info = zipfp.getinfo(name)
            self.assertEqual(info.filename, name)
            self.assertEqual(info.file_size, len(content))
            self.assertEqual(zipfp.read(name), content)

    def test_read_with_metadata_encoding(self):
        # Read the ZIP archive with correct metadata_encoding
        with zipfile.ZipFile(TESTFN, "r", metadata_encoding='shift_jis') as zipfp:
            self._test_read(zipfp, self.file_names, self.file_content)

    def test_read_without_metadata_encoding(self):
        # Read the ZIP archive without metadata_encoding
        expected_names = [name.encode('shift_jis').decode('cp437')
                          for name in self.file_names[:2]] + self.file_names[2:]
        with zipfile.ZipFile(TESTFN, "r") as zipfp:
            self._test_read(zipfp, expected_names, self.file_content)

    def test_read_with_incorrect_metadata_encoding(self):
        # Read the ZIP archive with incorrect metadata_encoding
        expected_names = [name.encode('shift_jis').decode('koi8-u')
                          for name in self.file_names[:2]] + self.file_names[2:]
        with zipfile.ZipFile(TESTFN, "r", metadata_encoding='koi8-u') as zipfp:
            self._test_read(zipfp, expected_names, self.file_content)

    def test_read_with_unsuitable_metadata_encoding(self):
        # Read the ZIP archive with metadata_encoding unsuitable for
        # decoding metadata
        with self.assertRaises(UnicodeDecodeError):
            zipfile.ZipFile(TESTFN, "r", metadata_encoding='ascii')
        with self.assertRaises(UnicodeDecodeError):
            zipfile.ZipFile(TESTFN, "r", metadata_encoding='utf-8')

    def test_read_after_append(self):
        newname = '\u56db'  # Han 'four'
        newname2 = 'fünf'  # representable in cp437, but still stored as UTF-8
        expected_names = [*self.file_names, newname, newname2]
        mojibake_expected_names = [name.encode('shift_jis').decode('cp437')
                                   if i < 2 else name
                                   for i, name in enumerate(expected_names)]
        expected_content = (*self.file_content, b"newcontent", b"newcontent2")

        with zipfile.ZipFile(TESTFN, "a") as zipfp:
            zipfp.writestr(newname, "newcontent")
            zipfp.writestr(newname2, "newcontent2")
            self.assertEqual(sorted(zipfp.namelist()), sorted(mojibake_expected_names))

        with zipfile.ZipFile(TESTFN, "r") as zipfp:
            self._test_read(zipfp, mojibake_expected_names, expected_content)

        with zipfile.ZipFile(TESTFN, "r", metadata_encoding='shift_jis') as zipfp:
            self._test_read(zipfp, expected_names, expected_content)

    def test_write_with_metadata_encoding(self):
        ZF = zipfile.ZipFile
        for mode in ("w", "x", "a"):
            with self.assertRaisesRegex(ValueError,
                                        "^metadata_encoding is only"):
                ZF("nonesuch.zip", mode, metadata_encoding="shift_jis")

    def test_add_comment(self):
        with zipfile.ZipFile(TESTFN, "r") as zipfp:
            mojibake_expected_names = zipfp.namelist()

        with zipfile.ZipFile(TESTFN, "a") as zipfp:
            zipfp.comment = b'comment'
            self.assertEqual(zipfp.namelist(), mojibake_expected_names)

        with zipfile.ZipFile(TESTFN, "r") as zipfp:
            self._test_read(zipfp, mojibake_expected_names, self.file_content)

        with zipfile.ZipFile(TESTFN, "r", metadata_encoding='shift_jis') as zipfp:
            self._test_read(zipfp, self.file_names, self.file_content)

    def test_cli_with_metadata_encoding(self):
        errmsg = "Non-conforming encodings not supported with -c."
        args = ["--metadata-encoding=shift_jis", "-c", "nonesuch", "nonesuch"]
        with (captured_stdout() as stdout,
              captured_stderr() as stderr,
              save_restore_sys_path()):
                self.assertRaises(SystemExit, zipfile.main, args)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn(errmsg, stderr.getvalue())

        with captured_stdout() as stdout, save_restore_sys_path():
            zipfile.main(["--metadata-encoding=shift_jis", "-t", TESTFN])
        listing = stdout.getvalue()

        with captured_stdout() as stdout, save_restore_sys_path():
            zipfile.main(["--metadata-encoding=shift_jis", "-l", TESTFN])
        listing = stdout.getvalue()
        for name in self.file_names:
            self.assertIn(name, listing)

    def test_cli_with_metadata_encoding_extract(self):
        os.mkdir(TESTFN2)
        self.addCleanup(rmtree, TESTFN2)
        # Depending on locale, extracted file names can be not encodable
        # with the filesystem encoding.
        for fn in self.file_names:
            try:
                os.stat(os.path.join(TESTFN2, fn))
            except OSError:
                pass
            except UnicodeEncodeError:
                self.skipTest(f'cannot encode file name {fn!a}')

        with save_restore_sys_path():
            zipfile.main(["--metadata-encoding=shift_jis", "-e",
                          TESTFN, TESTFN2])
        listing = os.listdir(TESTFN2)
        for name in self.file_names:
            self.assertIn(name, listing)


class StripExtraTests(unittest.TestCase):
    # Note: all of the "z" characters are technically invalid, but up
    # to 3 bytes at the end of the extra will be passed through as they
    # are too short to encode a valid extra.

    ZIP64_EXTRA = 1

    def test_no_data(self):
        s = struct.Struct("<HH")
        a = s.pack(self.ZIP64_EXTRA, 0)
        b = s.pack(2, 0)
        c = s.pack(3, 0)

        self.assertEqual(b'', zipfile._Extra.strip(a, (self.ZIP64_EXTRA,)))
        self.assertEqual(b, zipfile._Extra.strip(b, (self.ZIP64_EXTRA,)))
        self.assertEqual(
            b+b"z", zipfile._Extra.strip(b+b"z", (self.ZIP64_EXTRA,)))

        self.assertEqual(b+c, zipfile._Extra.strip(a+b+c, (self.ZIP64_EXTRA,)))
        self.assertEqual(b+c, zipfile._Extra.strip(b+a+c, (self.ZIP64_EXTRA,)))
        self.assertEqual(b+c, zipfile._Extra.strip(b+c+a, (self.ZIP64_EXTRA,)))

    def test_with_data(self):
        s = struct.Struct("<HH")
        a = s.pack(self.ZIP64_EXTRA, 1) + b"a"
        b = s.pack(2, 2) + b"bb"
        c = s.pack(3, 3) + b"ccc"

        self.assertEqual(b"", zipfile._Extra.strip(a, (self.ZIP64_EXTRA,)))
        self.assertEqual(b, zipfile._Extra.strip(b, (self.ZIP64_EXTRA,)))
        self.assertEqual(
            b+b"z", zipfile._Extra.strip(b+b"z", (self.ZIP64_EXTRA,)))

        self.assertEqual(b+c, zipfile._Extra.strip(a+b+c, (self.ZIP64_EXTRA,)))
        self.assertEqual(b+c, zipfile._Extra.strip(b+a+c, (self.ZIP64_EXTRA,)))
        self.assertEqual(b+c, zipfile._Extra.strip(b+c+a, (self.ZIP64_EXTRA,)))

    def test_multiples(self):
        s = struct.Struct("<HH")
        a = s.pack(self.ZIP64_EXTRA, 1) + b"a"
        b = s.pack(2, 2) + b"bb"

        self.assertEqual(b"", zipfile._Extra.strip(a+a, (self.ZIP64_EXTRA,)))
        self.assertEqual(b"", zipfile._Extra.strip(a+a+a, (self.ZIP64_EXTRA,)))
        self.assertEqual(
            b"z", zipfile._Extra.strip(a+a+b"z", (self.ZIP64_EXTRA,)))
        self.assertEqual(
            b+b"z", zipfile._Extra.strip(a+a+b+b"z", (self.ZIP64_EXTRA,)))

        self.assertEqual(b, zipfile._Extra.strip(a+a+b, (self.ZIP64_EXTRA,)))
        self.assertEqual(b, zipfile._Extra.strip(a+b+a, (self.ZIP64_EXTRA,)))
        self.assertEqual(b, zipfile._Extra.strip(b+a+a, (self.ZIP64_EXTRA,)))

    def test_too_short(self):
        self.assertEqual(b"", zipfile._Extra.strip(b"", (self.ZIP64_EXTRA,)))
        self.assertEqual(b"z", zipfile._Extra.strip(b"z", (self.ZIP64_EXTRA,)))
        self.assertEqual(
            b"zz", zipfile._Extra.strip(b"zz", (self.ZIP64_EXTRA,)))
        self.assertEqual(
            b"zzz", zipfile._Extra.strip(b"zzz", (self.ZIP64_EXTRA,)))


class StatIO(io.BytesIO):
    """Buffer which remembers the number of bytes that were read."""

    def __init__(self):
        super().__init__()
        self.bytes_read = 0

    def read(self, size=-1):
        bs = super().read(size)
        self.bytes_read += len(bs)
        return bs


class StoredZipExtFileRandomReadTest(unittest.TestCase):
    """Tests whether an uncompressed, unencrypted zip entry can be randomly
    seek and read without reading redundant bytes."""
    def test_stored_seek_and_read(self):

        sio = StatIO()
        # 20000 bytes
        txt = b'0123456789' * 2000

        # The seek length must be greater than ZipExtFile.MIN_READ_SIZE
        # as `ZipExtFile._read2()` reads in blocks of this size and we
        # need to seek out of the buffered data
        read_buffer_size = zipfile.ZipExtFile.MIN_READ_SIZE
        self.assertGreaterEqual(10002, read_buffer_size)  # for forward seek test
        self.assertGreaterEqual(5003, read_buffer_size)  # for backward seek test
        # The read length must be less than MIN_READ_SIZE, since we assume that
        # only 1 block is read in the test.
        read_length = 100
        self.assertGreaterEqual(read_buffer_size, read_length)  # for read() calls

        with zipfile.ZipFile(sio, "w", compression=zipfile.ZIP_STORED) as zipf:
            zipf.writestr("foo.txt", txt)

        # check random seek and read on a file
        with zipfile.ZipFile(sio, "r") as zipf:
            with zipf.open("foo.txt", "r") as fp:
                # Test this optimized read hasn't rewound and read from the
                # start of the file (as in the case of the unoptimized path)

                # forward seek
                old_count = sio.bytes_read
                forward_seek_len = 10002
                current_pos = 0
                fp.seek(forward_seek_len, os.SEEK_CUR)
                current_pos += forward_seek_len
                self.assertEqual(fp.tell(), current_pos)
                self.assertEqual(fp._left, fp._compress_left)
                arr = fp.read(read_length)
                current_pos += read_length
                self.assertEqual(fp.tell(), current_pos)
                self.assertEqual(arr, txt[current_pos - read_length:current_pos])
                self.assertEqual(fp._left, fp._compress_left)
                read_count = sio.bytes_read - old_count
                self.assertLessEqual(read_count, read_buffer_size)

                # backward seek
                old_count = sio.bytes_read
                backward_seek_len = 5003
                fp.seek(-backward_seek_len, os.SEEK_CUR)
                current_pos -= backward_seek_len
                self.assertEqual(fp.tell(), current_pos)
                self.assertEqual(fp._left, fp._compress_left)
                arr = fp.read(read_length)
                current_pos += read_length
                self.assertEqual(fp.tell(), current_pos)
                self.assertEqual(arr, txt[current_pos - read_length:current_pos])
                self.assertEqual(fp._left, fp._compress_left)
                read_count = sio.bytes_read - old_count
                self.assertLessEqual(read_count, read_buffer_size)

                # eof flags test
                fp.seek(0, os.SEEK_END)
                fp.seek(12345, os.SEEK_SET)
                current_pos = 12345
                arr = fp.read(read_length)
                current_pos += read_length
                self.assertEqual(arr, txt[current_pos - read_length:current_pos])


if __name__ == "__main__":
    unittest.main()
