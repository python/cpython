import mimetypes
import os
import threading
import unittest

from test.support import os_helper, threading_helper


@threading_helper.requires_working_threading()
class TestMimeTypesFreeThreading(unittest.TestCase):
    def setUp(self):
        self._orig_knownfiles = mimetypes.knownfiles[:]
        self.addCleanup(self._restore_mimetypes)

    def _restore_mimetypes(self):
        mimetypes.knownfiles = self._orig_knownfiles
        mimetypes.inited = False
        mimetypes._default_mime_types()
        mimetypes._db = None
        mimetypes.init()

    @threading_helper.reap_threads
    def test_concurrent_lazy_init_and_add_type(self):
        with os_helper.temp_dir() as temp_dir:
            mime_file = os.path.join(temp_dir, "sample.mime.types")
            with open(mime_file, "w", encoding="utf-8") as fp:
                for i in range(100):
                    fp.write(f"application/x-file-{i} fileext{i}\n")

            mimetypes.knownfiles = [mime_file]
            errors = []

            for _ in range(10):
                mimetypes.inited = False
                mimetypes._default_mime_types()
                mimetypes._db = None

                num_writers = 4
                num_readers = 4
                barrier = threading.Barrier(num_writers + num_readers)

                def writer(idx):
                    barrier.wait()
                    try:
                        mimetypes.add_type(
                            f"application/x-custom-{idx}", f".custom{idx}"
                        )
                    except Exception as exc:
                        errors.append(exc)

                def reader():
                    barrier.wait()
                    try:
                        self.assertEqual(
                            mimetypes.guess_file_type("index.html"),
                            ("text/html", None),
                        )
                        db = mimetypes.MimeTypes()
                        self.assertEqual(
                            db.guess_file_type("index.html"),
                            ("text/html", None),
                        )
                    except Exception as exc:
                        errors.append(exc)

                threads = [
                    *(threading.Thread(target=writer, args=(i,)) for i in range(num_writers)),
                    *(threading.Thread(target=reader) for _ in range(num_readers)),
                ]
                with threading_helper.start_threads(threads):
                    pass

                self.assertEqual(errors, [])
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
        mimetypes.knownfiles = []
        mimetypes.init()
        num_threads = 8
        barrier = threading.Barrier(num_threads)
        errors = []

        def worker():
            barrier.wait()
            try:
                for i in range(50):
                    mimetypes.add_type("application/x-shared", f".sh{i}", strict=True)
                    mimetypes.add_type("application/x-shared", f".sh_ns{i}", strict=False)
                    if i % 5 == 0:
                        exts = mimetypes.guess_all_extensions(
                            "application/x-shared", strict=False
                        )
                        self.assertEqual(len(exts), len(set(exts)))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(num_threads)]
        with threading_helper.start_threads(threads):
            pass

        self.assertEqual(errors, [])
        all_exts = mimetypes.guess_all_extensions("application/x-shared", strict=False)
        self.assertEqual(len(all_exts), len(set(all_exts)))
        self.assertEqual(len(all_exts), 100)

    @threading_helper.reap_threads
    def test_concurrent_reinit_and_lookups(self):
        mimetypes.knownfiles = []
        mimetypes.init()

        num_readers = 6
        num_reinit = 2
        barrier = threading.Barrier(num_readers + num_reinit)
        stop = threading.Event()
        errors = []

        def reader():
            barrier.wait()
            try:
                for _ in range(300):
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
            except Exception as exc:
                errors.append(exc)
            finally:
                stop.set()

        def reinitializer():
            barrier.wait()
            try:
                i = 0
                while not stop.is_set():
                    mimetypes.init()
                    mimetypes.add_type(f"application/x-temp-{i}", f".tmp{i}")
                    i += 1
            except Exception as exc:
                errors.append(exc)

        threads = [
            *(threading.Thread(target=reader) for _ in range(num_readers)),
            *(threading.Thread(target=reinitializer) for _ in range(num_reinit)),
        ]
        with threading_helper.start_threads(threads):
            pass

        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
