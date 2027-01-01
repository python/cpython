import os
import sys
import threading
import unittest
from test import support
from test.support import os_helper, threading_helper

try:
    from _testinternalcapi import perf_map_state_teardown, write_perf_map_entry
except ImportError:
    raise unittest.SkipTest("requires _testinternalcapi")

if not support.supports_perf_trampoline_profiling():
    raise unittest.SkipTest("perf trampoline profiling not supported")

# Tests using perf map files in /tmp must not run in parallel.
support.requires_exclusive('perf')

class TestPerfMapWriting(unittest.TestCase):
    def tearDown(self):
        perf_map_state_teardown()

    def test_write_perf_map_entry(self):
        self.assertEqual(write_perf_map_entry(0x1234, 5678, "entry1"), 0)
        self.assertEqual(write_perf_map_entry(0x2345, 6789, "entry2"), 0)
        with open(f"/tmp/perf-{os.getpid()}.map") as f:
            perf_file_contents = f.read()
            self.assertIn("1234 162e entry1", perf_file_contents)
            self.assertIn("2345 1a85 entry2", perf_file_contents)

    @unittest.skipIf(sys.maxsize <= 2**32, "requires size_t wider than unsigned int")
    def test_write_perf_map_entry_large_size(self):
        code_addr = 0x3456
        code_size = 1 << 33
        entry_name = "entry_big"

        self.assertEqual(write_perf_map_entry(code_addr, code_size, entry_name), 0)
        with open(f"/tmp/perf-{os.getpid()}.map") as f:
            perf_file_contents = f.read()
            self.assertIn(f"{code_addr:x} {code_size:x} {entry_name}",
                          perf_file_contents)

    @threading_helper.requires_working_threading()
    def test_concurrent_write_and_teardown(self):
        # gh-162655: PyUnstable_PerfMapState_Fini() must not race with
        # concurrent PyUnstable_WritePerfMapEntry() calls.
        self.addCleanup(os_helper.unlink, f"/tmp/perf-{os.getpid()}.map")
        num_workers = 8
        barrier = threading.Barrier(num_workers + 1)
        stop = threading.Event()
        errors = []

        def worker(worker_id):
            name = f"worker_{worker_id}"
            addr = 0x10000 + worker_id * 0x10
            try:
                try:
                    barrier.wait(timeout=support.SHORT_TIMEOUT)
                except BaseException:
                    barrier.abort()
                    raise
                while not stop.is_set():
                    res = write_perf_map_entry(addr, 16, name)
                    if res != 0:
                        errors.append(res)
                        break
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(i,))
            for i in range(num_workers)
        ]
        started_threads = []
        passed_barrier = False
        try:
            for t in threads:
                t.start()
                started_threads.append(t)
            barrier.wait(timeout=support.SHORT_TIMEOUT)
            passed_barrier = True
            for _ in range(50):
                perf_map_state_teardown()
        finally:
            stop.set()
            if not passed_barrier:
                barrier.abort()
            for t in started_threads:
                t.join()

        self.assertEqual(errors, [])
        self.assertEqual(write_perf_map_entry(0x4567, 16, "after_race"), 0)
        with open(f"/tmp/perf-{os.getpid()}.map") as f:
            self.assertIn("4567 10 after_race", f.read())
