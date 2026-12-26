import functools
import mimetypes
import os
import signal
import threading
import unittest
import unittest.mock

from test import support
from test.support import os_helper, threading_helper, warnings_helper


@threading_helper.requires_working_threading()
class TestMimeTypesFreeThreading(unittest.TestCase):

    def setUp(self):
        self._orig_knownfiles = mimetypes.knownfiles[:]
        self._orig_inited = mimetypes.inited
        self.addCleanup(self._restore_mimetypes)

    def _restore_mimetypes(self):
        mimetypes.knownfiles = self._orig_knownfiles
        mimetypes.inited = False
        mimetypes._default_mime_types()
        mimetypes._db = None
        if self._orig_inited:
            mimetypes.init()

    @threading_helper.reap_threads
    def test_concurrent_lazy_init_and_add_type(self):
        # Concurrent first-time add_type() and lookup calls must not overwrite
        # _db or lose custom registrations, nor expose inited=True early.
        with os_helper.temp_dir() as temp_dir:
            mime_file = os.path.join(temp_dir, "sample.mime.types")
            with open(mime_file, "w", encoding="utf-8") as fp:
                for i in range(100):
                    fp.write(f"application/x-file-{i} fileext{i}\n")

            mimetypes.knownfiles = [mime_file]
            num_writers = 4
            num_readers = 4

            def writer(idx):
                mimetypes.add_type(
                    f"application/x-custom-{idx}", f".custom{idx}"
                )

            def reader():
                self.assertEqual(
                    mimetypes.guess_file_type("index.html"),
                    ("text/html", None),
                )
                db = mimetypes.MimeTypes()
                self.assertEqual(
                    db.guess_file_type("index.html"),
                    ("text/html", None),
                )

            for _ in range(10):
                mimetypes.inited = False
                mimetypes._default_mime_types()
                mimetypes._db = None

                workers = [
                    functools.partial(writer, i) for i in range(num_writers)
                ]
                workers.extend([reader] * num_readers)
                threading_helper.run_concurrently(workers)

                self.assertTrue(mimetypes.inited)
                self.assertEqual(
                    mimetypes.guess_file_type("doc.fileext0"),
                    ("application/x-file-0", None),
                )
                for i in range(num_writers):
                    self.assertEqual(
                        mimetypes.guess_file_type(f"sample.custom{i}"),
                        (f"application/x-custom-{i}", None),
                    )

    @threading_helper.reap_threads
    def test_concurrent_add_type_no_duplicates(self):
        # Concurrent module-level add_type() calls for the same MIME type must
        # not insert duplicate extensions into the inverse mapping.
        mimetypes.knownfiles = []
        mimetypes.init()

        def worker():
            for i in range(50):
                mimetypes.add_type(
                    "application/x-shared", f".sh{i}", strict=True
                )
                mimetypes.add_type(
                    "application/x-shared", f".sh_ns{i}", strict=False
                )
                if i % 5 == 0:
                    exts = mimetypes.guess_all_extensions(
                        "application/x-shared", strict=False
                    )
                    self.assertEqual(len(exts), len(set(exts)))

        threading_helper.run_concurrently(worker, nthreads=8)

        all_exts = mimetypes.guess_all_extensions(
            "application/x-shared", strict=False
        )
        self.assertEqual(len(all_exts), len(set(all_exts)))
        self.assertEqual(len(all_exts), 100)

    @threading_helper.reap_threads
    def test_concurrent_reinit_and_lookups(self):
        # Lock-free lookups must stay consistent while other threads
        # repeatedly re-run init() and register new types.
        mimetypes.knownfiles = []
        mimetypes.init()

        num_readers = 6
        num_writers = 2
        writers_left = num_writers
        writers_lock = threading.Lock()
        done = threading.Event()

        def reader():
            while not done.is_set():
                self.assertEqual(
                    mimetypes.guess_file_type("page.html"),
                    ("text/html", None),
                )
                self.assertEqual(
                    mimetypes.guess_type("https://example.com/doc.pdf"),
                    ("application/pdf", None),
                )
                self.assertEqual(
                    mimetypes.guess_extension("application/pdf"),
                    ".pdf",
                )

        def writer():
            nonlocal writers_left
            try:
                for i in range(10):
                    mimetypes.init()
                    mimetypes.add_type(f"application/x-temp-{i}", f".tmp{i}")
            finally:
                with writers_lock:
                    writers_left -= 1
                    if writers_left == 0:
                        done.set()

        workers = [reader] * num_readers
        workers.extend([writer] * num_writers)
        threading_helper.run_concurrently(workers)

    @warnings_helper.ignore_fork_in_thread_deprecation_warnings()
    @support.requires_fork()
    @unittest.skipIf(
        support.HAVE_ASAN_FORK_BUG,
        "libasan has a pthread_create() deadlock related to thread+fork",
    )
    @unittest.skipIf(
        support.check_sanitizer(thread=True),
        "TSan does not support threads after fork",
    )
    @threading_helper.reap_threads
    def test_fork_during_init(self):
        # Forking while another thread holds _lock inside init() must not
        # leave _lock held or _in_init set in the child process.
        with os_helper.temp_dir() as temp_dir:
            mime_file = os.path.join(temp_dir, "sample.mime.types")
            with open(mime_file, "w", encoding="utf-8") as fp:
                fp.write("application/x-from-file forkfile\n")

            mimetypes.knownfiles = [mime_file]
            mimetypes.inited = False
            mimetypes._default_mime_types()
            mimetypes._db = None

            parent_pid = os.getpid()
            ready_to_fork = threading.Event()
            release_parent = threading.Event()
            orig_read = mimetypes.MimeTypes.read

            def blocking_read(db_self, filename, strict=True):
                if os.getpid() == parent_pid:
                    ready_to_fork.set()
                    release_parent.wait()
                return orig_read(db_self, filename, strict)

            with unittest.mock.patch.object(
                mimetypes.MimeTypes, "read", blocking_read
            ):
                t = threading.Thread(target=mimetypes.init)
                t.start()
                try:
                    self.assertTrue(ready_to_fork.wait(timeout=10.0))
                    pid = os.fork()
                    if pid == 0:
                        try:
                            if hasattr(signal, "alarm"):
                                signal.alarm(10)
                            db = mimetypes.MimeTypes()
                            if (
                                not mimetypes.inited
                                or db.guess_file_type("index.html")[0]
                                != "text/html"
                            ):
                                os._exit(2)
                            if (
                                mimetypes.guess_file_type("a.forkfile")[0]
                                != "application/x-from-file"
                            ):
                                os._exit(3)
                            mimetypes.add_type(
                                "application/x-child", ".childext"
                            )
                            if (
                                mimetypes.guess_file_type("a.childext")[0]
                                != "application/x-child"
                            ):
                                os._exit(4)
                            os._exit(0)
                        except BaseException:
                            os._exit(1)
                finally:
                    release_parent.set()
                    t.join()

                support.wait_process(pid, exitcode=0)


if __name__ == "__main__":
    unittest.main()
