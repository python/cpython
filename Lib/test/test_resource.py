import contextlib
import sys
import textwrap
import unittest
from test import support
from test.support import import_helper
from test.support import os_helper
from test.support import script_helper

resource = import_helper.import_module('resource')

# This test is checking a few specific problem spots with the resource module.

class ResourceTest(unittest.TestCase):

    def test_args(self):
        self.assertRaises(TypeError, resource.getrlimit)
        self.assertRaises(TypeError, resource.getrlimit, 0, 42)
        self.assertRaises(OverflowError, resource.getrlimit, 2**1000)
        self.assertRaises(OverflowError, resource.getrlimit, -2**1000)
        self.assertRaises(TypeError, resource.getrlimit, '0')
        self.assertRaises(TypeError, resource.setrlimit)
        self.assertRaises(TypeError, resource.setrlimit, 0)
        self.assertRaises(TypeError, resource.setrlimit, 0, 42)
        self.assertRaises(TypeError, resource.setrlimit, 0, 42, 42)
        self.assertRaises(OverflowError, resource.setrlimit, 2**1000, (42, 42))
        self.assertRaises(OverflowError, resource.setrlimit, -2**1000, (42, 42))
        self.assertRaises(ValueError, resource.setrlimit, 0, (42,))
        self.assertRaises(ValueError, resource.setrlimit, 0, (42, 42, 42))
        self.assertRaises(TypeError, resource.setrlimit, '0', (42, 42))
        self.assertRaises(TypeError, resource.setrlimit, 0, ('42', 42))
        self.assertRaises(TypeError, resource.setrlimit, 0, (42, '42'))

    @unittest.skipIf(sys.platform == "vxworks",
                     "setting RLIMIT_FSIZE is not supported on VxWorks")
    @unittest.skipUnless(hasattr(resource, 'RLIMIT_FSIZE'), 'requires resource.RLIMIT_FSIZE')
    def test_fsize_ismax(self):
        (cur, max) = resource.getrlimit(resource.RLIMIT_FSIZE)
        # RLIMIT_FSIZE should be RLIM_INFINITY, which will be a really big
        # number on a platform with large file support.  On these platforms,
        # we need to test that the get/setrlimit functions properly convert
        # the number to a C long long and that the conversion doesn't raise
        # an error.
        self.assertGreater(resource.RLIM_INFINITY, 0)
        self.assertGreaterEqual(max, 0)
        self.assertLessEqual(cur, max)
        resource.setrlimit(resource.RLIMIT_FSIZE, (max, max))
        resource.setrlimit(resource.RLIMIT_FSIZE, (cur, max))

    @unittest.skipIf(sys.platform in ("vxworks", "cygwin"),
                     f"setting RLIMIT_FSIZE is not supported on {sys.platform}")
    @unittest.skipUnless(hasattr(resource, 'RLIMIT_FSIZE'), 'requires resource.RLIMIT_FSIZE')
    def test_fsize_enforced(self):
        self.addCleanup(os_helper.unlink, os_helper.TESTFN)
        try:
            (cur, max_lim) = resource.getrlimit(resource.RLIMIT_FSIZE)
        except OSError as e:
            self.skipTest(f"getrlimit(RLIMIT_FSIZE) failed: {e}")
        if max_lim != resource.RLIM_INFINITY and max_lim < 1025:
            self.skipTest(f"system RLIMIT_FSIZE hard limit ({max_lim}) is too small for this test")
        with open(os_helper.TESTFN, "wb", buffering=0) as f:
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (1024, max_lim))
                f.write(b"X" * 1024)
                with self.assertRaises(OSError, msg="f.write() did not raise OSError when exceeding RLIMIT_FSIZE"):
                    f.write(b"Y")
                    f.flush()
            finally:
                # Close will attempt to flush the byte we wrote
                # Restore limit first to avoid getting a spurious error
                resource.setrlimit(resource.RLIMIT_FSIZE, (cur, max_lim))

    @unittest.skipIf(sys.platform == "vxworks",
                     "setting RLIMIT_FSIZE is not supported on VxWorks")
    @unittest.skipUnless(hasattr(resource, 'RLIMIT_FSIZE'), 'requires resource.RLIMIT_FSIZE')
    def test_fsize_too_big(self):
        # Be sure that setrlimit is checking for really large values
        too_big = 10**50
        (cur, max) = resource.getrlimit(resource.RLIMIT_FSIZE)
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (too_big, max))
        except (OverflowError, ValueError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (max, too_big))
        except (OverflowError, ValueError):
            pass

    @unittest.skipIf(sys.platform in ("vxworks", "cygwin"),
                     f"setting RLIMIT_FSIZE is not supported on {sys.platform}")
    @unittest.skipUnless(hasattr(resource, 'RLIMIT_FSIZE'), 'requires resource.RLIMIT_FSIZE')
    def test_fsize_not_too_big(self):
        (cur, max) = resource.getrlimit(resource.RLIMIT_FSIZE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_FSIZE, (cur, max))

        def expected(cur):
            # The glibc wrapper functions use a 64-bit rlim_t data type,
            # even on 32-bit platforms. If a program tried to set a resource
            # limit to a value larger than can be represented in a 32-bit
            # unsigned long, then the glibc setrlimit() wrapper function
            # silently converted the limit value to RLIM_INFINITY.
            if sys.maxsize < 2**32 <= cur <= resource.RLIM_INFINITY:
                return [(resource.RLIM_INFINITY, max), (cur, max)]
            # Solaris silently converts limits that do not fit in a signed
            # 64-bit integer to RLIM_INFINITY.
            if cur >= 2**63-1:
                return [(resource.RLIM_INFINITY, max),
                        (min(cur, resource.RLIM_INFINITY), max)]
            return [(min(cur, resource.RLIM_INFINITY), max)]

        resource.setrlimit(resource.RLIMIT_FSIZE, (2**31-5, max))
        self.assertEqual(resource.getrlimit(resource.RLIMIT_FSIZE), (2**31-5, max))
        resource.setrlimit(resource.RLIMIT_FSIZE, (2**31, max))
        self.assertIn(resource.getrlimit(resource.RLIMIT_FSIZE), expected(2**31))
        resource.setrlimit(resource.RLIMIT_FSIZE, (2**32-5, max))
        self.assertIn(resource.getrlimit(resource.RLIMIT_FSIZE), expected(2**32-5))

        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (2**32, max))
        except OverflowError:
            pass
        else:
            self.assertIn(resource.getrlimit(resource.RLIMIT_FSIZE), expected(2**32))

            resource.setrlimit(resource.RLIMIT_FSIZE, (2**63-5, max))
            self.assertIn(resource.getrlimit(resource.RLIMIT_FSIZE), expected(2**63-5))
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (2**63, max))
            except ValueError:
                # There is a hard limit on macOS.
                pass
            else:
                self.assertIn(resource.getrlimit(resource.RLIMIT_FSIZE), expected(2**63))
                resource.setrlimit(resource.RLIMIT_FSIZE, (2**64-5, max))
                self.assertIn(resource.getrlimit(resource.RLIMIT_FSIZE), expected(2**64-5))

    @unittest.skipIf(sys.platform == "vxworks",
                     "setting RLIMIT_FSIZE is not supported on VxWorks")
    @unittest.skipUnless(hasattr(resource, 'RLIMIT_FSIZE'), 'requires resource.RLIMIT_FSIZE')
    def test_fsize_negative(self):
        self.assertGreater(resource.RLIM_INFINITY, 0)
        (cur, max) = resource.getrlimit(resource.RLIMIT_FSIZE)
        for value in -5, -2**31, -2**32-5, -2**63, -2**64-5, -2**1000:
            with self.subTest(value=value):
                self.assertRaises(ValueError, resource.setrlimit, resource.RLIMIT_FSIZE, (value, max))
                self.assertRaises(ValueError, resource.setrlimit, resource.RLIMIT_FSIZE, (cur, value))

        if resource.RLIM_INFINITY in (2**32-3, 2**32-1, 2**64-3, 2**64-1):
            value = (resource.RLIM_INFINITY & 0xffff) - 0x10000
            with self.assertWarnsRegex(DeprecationWarning, "RLIM_INFINITY"):
                resource.setrlimit(resource.RLIMIT_FSIZE, (value, max))
            with self.assertWarnsRegex(DeprecationWarning, "RLIM_INFINITY"):
                resource.setrlimit(resource.RLIMIT_FSIZE, (cur, value))


    @unittest.skipUnless(hasattr(resource, "getrusage"), "needs getrusage")
    def test_getrusage(self):
        self.assertRaises(TypeError, resource.getrusage)
        self.assertRaises(TypeError, resource.getrusage, 42, 42)
        usageself = resource.getrusage(resource.RUSAGE_SELF)
        usagechildren = resource.getrusage(resource.RUSAGE_CHILDREN)
        # May not be available on all systems.
        try:
            usageboth = resource.getrusage(resource.RUSAGE_BOTH)
        except (ValueError, AttributeError):
            pass
        try:
            usage_thread = resource.getrusage(resource.RUSAGE_THREAD)
        except (ValueError, AttributeError):
            pass

    # Issue 6083: Reference counting bug
    @unittest.skipIf(sys.platform in ("vxworks", "cygwin"),
                     f"setting RLIMIT_CPU is not supported on {sys.platform}")
    @unittest.skipUnless(hasattr(resource, 'RLIMIT_CPU'), 'requires resource.RLIMIT_CPU')
    def test_setrusage_refcount(self):
        limits = resource.getrlimit(resource.RLIMIT_CPU)
        class BadSequence:
            def __len__(self):
                return 2
            def __getitem__(self, key):
                if key in (0, 1):
                    return len(tuple(range(1000000)))
                raise IndexError

        resource.setrlimit(resource.RLIMIT_CPU, BadSequence())

    def test_pagesize(self):
        pagesize = resource.getpagesize()
        self.assertIsInstance(pagesize, int)
        self.assertGreaterEqual(pagesize, 0)

    def test_contants(self):
        self.assertIsInstance(resource.RLIM_INFINITY, int)
        if sys.platform.startswith(('freebsd', 'solaris', 'sunos', 'aix')):
            self.assertHasAttr(resource, 'RLIM_SAVED_CUR')
            self.assertHasAttr(resource, 'RLIM_SAVED_MAX')
        if hasattr(resource, 'RLIM_SAVED_CUR'):
            self.assertIsInstance(resource.RLIM_SAVED_CUR, int)
            self.assertIsInstance(resource.RLIM_SAVED_MAX, int)

    @unittest.skipUnless(sys.platform in ('linux', 'android'), 'Linux only')
    def test_linux_constants(self):
        for attr in ['MSGQUEUE', 'NICE', 'RTPRIO', 'RTTIME', 'SIGPENDING']:
            with contextlib.suppress(AttributeError):
                self.assertIsInstance(getattr(resource, 'RLIMIT_' + attr), int)

    def test_freebsd_contants(self):
        for attr in ['SWAP', 'SBSIZE', 'NPTS', 'UMTXP', 'VMEM', 'PIPEBUF']:
            with contextlib.suppress(AttributeError):
                self.assertIsInstance(getattr(resource, 'RLIMIT_' + attr), int)

    @unittest.skipUnless(hasattr(resource, 'prlimit'), 'no prlimit')
    @support.requires_linux_version(2, 6, 36)
    def test_prlimit(self):
        self.assertRaises(TypeError, resource.prlimit)
        self.assertRaises(ProcessLookupError, resource.prlimit,
                          -1, resource.RLIMIT_AS)
        limit = resource.getrlimit(resource.RLIMIT_AS)
        self.assertEqual(resource.prlimit(0, resource.RLIMIT_AS), limit)
        self.assertEqual(resource.prlimit(0, resource.RLIMIT_AS, limit),
                         limit)

    # Issue 20191: Reference counting bug
    @unittest.skipUnless(hasattr(resource, 'prlimit'), 'no prlimit')
    @support.requires_linux_version(2, 6, 36)
    @support.requires_subprocess()
    def test_prlimit_refcount(self):
        # In a subprocess, because an unprivileged process can't raise
        # the hard limit back
        code = textwrap.dedent("""
            import resource, sys

            class BadSeq:
                def __len__(self):
                    return 2
                def __getitem__(self, key):
                    lim = limits[key]
                    return lim - 1 if lim > 0 else lim + sys.maxsize*2  # new reference

            limits = resource.getrlimit(resource.RLIMIT_AS)
            assert resource.prlimit(0, resource.RLIMIT_AS, BadSeq()) == limits
        """)
        script_helper.assert_python_ok('-c', code)


# macOS maps more than the limit at startup
@unittest.skipUnless(sys.platform == 'linux', 'Linux only')
@unittest.skipUnless(sys.maxsize > 2**32, 'requires a 64-bit build')
@unittest.skipIf(support.check_sanitizer(address=True, memory=True, thread=True),
                 'sanitizers reserve a lot of address space')
@support.requires_subprocess()
class AddressSpaceLimitTests(unittest.TestCase):
    # Addresses that Python reserves but doesn't use must not count against
    # a limit on them.

    def setUp(self):
        # Not a decorator: it would skip the whole file without _testcapi
        if not support.with_pymalloc():
            self.skipTest('need pymalloc')
        if resource.getrlimit(resource.RLIMIT_AS)[0] != resource.RLIM_INFINITY:
            self.skipTest('Python reserves no addresses under a limit')

    def check(self, code):
        code = textwrap.dedent("""
            import mmap, os, resource, subprocess, sys, threading
            MiB = 1 << 20
            hard = resource.getrlimit(resource.RLIMIT_AS)[1]
            def start_thread():
                thread = threading.Thread(target=int)
                thread.start()
                thread.join()
        """) + textwrap.dedent(code)
        # In other locales glibc can map an archive of more than 200 MiB, which
        # counts against the limit
        script_helper.assert_python_ok('-c', code, PYTHONMALLOC='pymalloc',
                                       LC_ALL='C')

    def test_set_limit(self):
        calls = ['resource.setrlimit(']
        if hasattr(resource, 'prlimit'):
            calls += ['resource.prlimit(0, ', 'resource.prlimit(os.getpid(), ']
        for call in calls:
            with self.subTest(call=call):
                self.check(f"""
                    {call}resource.RLIMIT_AS, (512 * MiB, hard))
                    start_thread()
                    blocks = [bytes(100) for i in range(200_000)]
                    del blocks
                    bytearray(50 * MiB)
                    blocks = [bytes(100) for i in range(200_000)]
                """)

    def test_no_memory_for_arenas(self):
        self.check("""
            def fill():
                count = 0
                blocks = None
                try:
                    while True:
                        blocks = (blocks, bytes(400))
                        count += 1
                except MemoryError:
                    pass
                while blocks is not None:
                    blocks = blocks[0]
                return count
            hard_data = resource.getrlimit(resource.RLIMIT_DATA)[1]
            resource.setrlimit(resource.RLIMIT_DATA, (200 * MiB, hard_data))
            first = fill()
            second = fill()
            assert second > first / 2, (first, second)
        """)

    @unittest.skipUnless(hasattr(resource, 'prlimit'), 'no prlimit')
    def test_set_limit_by_thread_id(self):
        self.check("""
            def set_limit():
                resource.prlimit(threading.get_native_id(), resource.RLIMIT_AS,
                                 (512 * MiB, hard))
                mmap.mmap(-1, 50 * MiB).close()
                done.append(True)
            done = []
            thread = threading.Thread(target=set_limit)
            thread.start()
            thread.join()
            assert done
        """)

    @unittest.skipUnless(hasattr(resource, 'prlimit'), 'no prlimit')
    def test_set_limit_from_outside(self):
        # Python doesn't notice the limit, but must give up the addresses when
        # it can't free an arena
        self.check("""
            def fill():
                for i in range(len(blocks)):
                    blocks[i] = bytes(400)
            def clear():
                for i in range(len(blocks)):
                    blocks[i] = None
            # Under the limit there are no addresses for a new list
            blocks = [None] * 50_000
            fill()
            code = ('import resource, sys;'
                    'resource.prlimit(int(sys.argv[1]), resource.RLIMIT_AS,'
                    f'                 ({512 * MiB}, {hard}))')
            subprocess.run([sys.executable, '-c', code, str(os.getpid())],
                           check=True)
            clear()
            mmap.mmap(-1, 100 * MiB).close()
            for i in range(3):
                fill()
                clear()
        """)

    def test_freed_memory(self):
        # The last block keeps its arena in use
        for order in 'del blocks; set_limit()', 'set_limit(); del blocks':
            with self.subTest(order=order):
                self.check(f"""
                    def set_limit():
                        resource.setrlimit(resource.RLIMIT_AS,
                                           (400 * MiB, hard))
                    blocks = [bytes(400) for i in range(700_000)]
                    last = blocks[-1]
                    {order}
                    mmap.mmap(-1, 150 * MiB).close()
                    blocks = [bytes(400) for i in range(100_000)]
                    assert last == bytes(400)
                """)

    @support.bigmemtest(size=3_000_000, memuse=480, dry_run=False)
    def test_several_regions(self, size):
        self.check(f"""
            fill = lambda n: [bytes([i % 251]) * 400 for i in range(n)]
            blocks = fill({size})
            resource.setrlimit(resource.RLIMIT_AS, (2048 * MiB, hard))
            mmap.mmap(-1, 256 * MiB).close()
            assert all(b[0] == b[-1] == i % 251 for i, b in enumerate(blocks))
            del blocks[::2]
            blocks += fill({size} // 4)
            del blocks
            mmap.mmap(-1, 1536 * MiB).close()
        """)

    def test_inherited_limit(self):
        self.check("""
            resource.setrlimit(resource.RLIMIT_AS, (1536 * MiB, hard))
            code = 'import mmap; mmap.mmap(-1, 1 << 30).close()'
            subprocess.run([sys.executable, '-c', code], check=True)
        """)

    def test_isolated_interpreters(self):
        import_helper.import_module('_interpreters')
        for set_limit in 'exec(code)', 'interps[0].exec(code)':
            with self.subTest(set_limit=set_limit):
                self.check(f"""
                    from concurrent import interpreters
                    fill = ('blocks = [bytes(400) for i in range(20_000)];'
                            'last = blocks[-1]')
                    interps = [interpreters.create() for i in range(10)]
                    for interp in interps:
                        interp.exec(fill)
                    interps.pop(3).close()
                    interps.pop().close()
                    code = ('import resource;'
                            'resource.setrlimit(resource.RLIMIT_AS,'
                            f'                   ({{400 * MiB}}, {{hard}}))')
                    {set_limit}
                    mmap.mmap(-1, 100 * MiB).close()
                    interps.append(interpreters.create())
                    interps[-1].exec(fill)
                    for interp in interps:
                        interp.exec('del blocks;' + fill)
                        interp.exec('assert last == bytes(400)')
                        interp.close()
                """)

    def test_closed_interpreters(self):
        import_helper.import_module('_interpreters')
        self.check("""
            from concurrent import interpreters
            def address_space():
                with open('/proc/self/statm') as f:
                    return int(f.read().split()[0]) * mmap.PAGESIZE
            def use_interpreter():
                interp = interpreters.create()
                interp.exec('blocks = [bytes(400) for i in range(20_000)]')
                interp.close()
            use_interpreter()
            before = address_space()
            for i in range(10):
                use_interpreter()
            assert address_space() - before < 200 * MiB
        """)


if __name__ == "__main__":
    unittest.main()
