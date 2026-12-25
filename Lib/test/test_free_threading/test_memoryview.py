import pickle
import threading
import unittest

from test.support import threading_helper

NTHREADS = 4


@threading_helper.requires_working_threading()
class TestMemoryViewRaces(unittest.TestCase):
    def ensure_exporter_free(self, buf):
        # Will raise BufferError if any memoryview still exports it.
        buf.append(0)
        del buf[-1]

    def test_concurrent_release(self):
        # Releasing one view from several threads must release its buffer once.
        buf = bytearray(1)
        view = memoryview(buf)
        done = threading.Event()

        def release_shared():
            while not done.is_set():
                view.release()

        def replace_shared():
            nonlocal view
            try:
                for _ in range(20_000):
                    view = memoryview(buf)
                    view.release()
            finally:
                done.set()

        threading_helper.run_concurrently(
            [replace_shared] + [release_shared] * (NTHREADS - 1))

        view.release()
        self.ensure_exporter_free(buf)

    def test_concurrent_slicing_keeps_export_count(self):
        # Every slice must be counted as an export of the shared buffer.
        buf = bytearray(64)
        view = memoryview(buf)
        slices = [[] for _ in range(NTHREADS)]

        def slice_shared(own):
            for _ in range(5_000):
                own.append(view[0:4])

        threading_helper.run_concurrently(
            [lambda own=own: slice_shared(own) for own in slices])

        with self.assertRaises(BufferError):
            buf.append(0)
        for own in slices:
            for part in own:
                self.assertEqual(part[0], 0)
                part.release()
        self.assertEqual(view[0], 0)
        view.release()
        self.ensure_exporter_free(buf)

    def test_release_races_with_buffer_exports(self):
        # A view must not be released while it is exported.
        buf = bytearray(1)
        view = memoryview(buf)
        done = threading.Event()

        def export_shared():
            while not done.is_set():
                mv = view
                try:
                    exported = pickle.PickleBuffer(mv)
                except ValueError:
                    continue  # already released
                try:
                    self.assertEqual(mv[0], 0)
                finally:
                    exported.release()

        def replace_shared():
            nonlocal view
            try:
                for _ in range(20_000):
                    view = memoryview(buf)
                    try:
                        view.release()
                    except BufferError:
                        pass
            finally:
                done.set()

        threading_helper.run_concurrently(
            [replace_shared] + [export_shared] * (NTHREADS - 1))

        view.release()
        self.ensure_exporter_free(buf)


if __name__ == "__main__":
    unittest.main()
