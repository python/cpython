import codecs
import contextlib
import io
import threading
import unittest

from test.support import threading_helper

threading_helper.requires_working_threading(module=True)


# The tests can run in several threads at the same time (--parallel-threads).
# Adding or removing a codec search function while other threads look up
# codecs made TextIOWrapper() fail with IndexError, and a new codec name for
# each test would stay in the codec cache.  So there is one codec, registered
# once, and TextIOWrapper() gives each test its own decoder object, with the
# state of the test, through _local.
CODEC_NAME = "test_free_threading_textio"
_local = threading.local()


class Chunk(str):
    # A decoded string that calls state["on_release"], once, when it is
    # deallocated.
    def __del__(self):
        state = self.state
        function, state["on_release"] = state["on_release"], None
        if function is not None:
            function()


class Decoder(codecs.IncrementalDecoder):
    # Latin-1, but bytes are only decoded in groups of `unit` bytes (and the
    # rest at the end of the stream), so that tell() returns a cookie that
    # makes seek() decode a chunk again and skip characters of it.
    # state["on_decode"] is called, once, at the start of the next decode().
    def __init__(self, errors="strict"):
        super().__init__(errors)
        self.state = _local.state
        self.unit = _local.unit
        self.pending = b""

    def decode(self, input, final=False):
        function, self.state["on_decode"] = self.state["on_decode"], None
        if function is not None:
            function()
        data = self.pending + input
        size = len(data) if final else len(data) - len(data) % self.unit
        self.pending = data[size:]
        chunk = Chunk(data[:size].decode("latin-1"))
        chunk.state = self.state
        return chunk

    def reset(self):
        self.pending = b""

    def getstate(self):
        return (self.pending, 0)

    def setstate(self, state):
        self.pending = state[0]


def _search(name):
    if name != CODEC_NAME:
        return None
    return codecs.CodecInfo(codecs.latin_1_encode, codecs.latin_1_decode,
                            name=CODEC_NAME, incrementaldecoder=Decoder)


# Not unregistered: regrtest -R runs the tests again in the same process.
codecs.register(_search)


class TestTextIOWrapper(unittest.TestCase):
    # These tests make the release of the previous decoded string block, and
    # let another thread use the TextIOWrapper in the meantime.  In the
    # free-threaded build, a thread that blocks gives up its critical sections,
    # for example when it releases a string that was created by another thread.
    # Here the release blocks in __del__, which does not depend on timing.

    @contextlib.contextmanager
    def open_text(self, data, chunk_size=8, unit=1, newline="\n"):
        """Return (TextIOWrapper, state).

        The decoder returns str objects that call state["on_release"], once,
        when they are deallocated.  state["on_decode"] is called, once, at the
        start of the next decode().
        """
        state = {"on_release": None, "on_decode": None}
        raw = io.BufferedReader(io.BytesIO(data))
        _local.state, _local.unit = state, unit
        try:
            tw = io.TextIOWrapper(raw, encoding=CODEC_NAME, newline=newline)
        finally:
            del _local.state, _local.unit
        tw._CHUNK_SIZE = chunk_size
        yield tw, state

    def call_in_thread(self, results, function, *args):
        """Call function(*args) in another thread and wait for it.

        The result, or the exception, is appended to results.
        """
        def run():
            try:
                results.append(function(*args))
            except BaseException as exc:
                results.append(exc)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join()

    def test_read_release_of_decoded_chars(self):
        # read_chunk() replaces the string of the previous chunk, and the
        # release of that string blocks.  Another thread must see the new
        # chunk from its start.
        with self.open_text(b"abcdefghxy") as (tw, state):
            # Use up the 8 characters of the first chunk.  The second chunk
            # has only 2 characters.
            self.assertEqual(tw.read(7), "abcdefg")
            self.assertEqual(tw.read(1), "h")

            other = []
            state["on_release"] = lambda: self.call_in_thread(other, tw.read, 1)
            self.assertEqual(tw.read(1), "y")
            self.assertEqual(other, ["x"])

    def test_readline_release_of_decoded_chars(self):
        # readline() has used up the string of a chunk and drops it, and the
        # release of that string blocks.  Another thread reads from the next
        # chunk meanwhile, and readline() must not reset that thread's
        # position in the chunk afterwards.
        with self.open_text(b"abcdefghxy\nz") as (tw, state):
            self.assertEqual(tw.read(8), "abcdefgh")

            other = []
            state["on_release"] = lambda: self.call_in_thread(other, tw.read, 1)
            self.assertEqual(tw.readline(), "y\n")
            self.assertEqual(other, ["x"])
            self.assertEqual(tw.readline(), "z")

    def test_readline_use_of_decoded_chars(self):
        # The readline() of another thread must not see the new, short chunk
        # together with the position in the old, long chunk.
        with self.open_text(b"abcdefghxy\nz") as (tw, state):
            self.assertEqual(tw.read(8), "abcdefgh")

            other = []
            state["on_release"] = lambda: self.call_in_thread(other, tw.readline)
            self.assertEqual(tw.read(1), "z")
            self.assertEqual(other, ["xy\n"])
            self.assertEqual(tw.read(), "")

    def test_readline_split_newline(self):
        # A chunk ends with "\r", which readline() keeps because "\n" can
        # follow.  Another thread reads from the next chunk while the first one
        # is released, and readline() must only use the rest of that chunk.
        for size, first, rest in [
            (1, "\n", "abc\rxyz"),       # a part of the chunk
            (4, "\nxyz", "abc\r"),       # the whole chunk
        ]:
            with (self.subTest(size=size),
                  self.open_text(b"abc\r\nxyz", chunk_size=4,
                                 newline="\r\n") as (tw, state)):
                other = []
                state["on_release"] = lambda: self.call_in_thread(other, tw.read, size)
                self.assertEqual(tw.readline(), rest)
                self.assertEqual(other, [first])
                self.assertEqual(tw.readline(), "")

    def test_seek_release_of_decoded_chars(self):
        # seek() installs the decoded string of the chunk it replays and
        # skips some characters.  Releasing the previous string blocks.  The
        # position must be set before, so that another thread sees the
        # position that seek() was asked for.
        with self.open_text(b"abcdefghxy", unit=8) as (tw, state):
            # The cookie says: decode the 8 bytes from the start again and
            # skip 3 characters.
            self.assertEqual(tw.read(3), "abc")
            cookie = tw.tell()

            # A read while seek() decodes (here from the decoder) stores a
            # string that seek() has to release.
            other = []
            after = []

            def read_during_decode():
                other.append(tw.read(1))
                state["on_release"] = lambda: self.call_in_thread(after, tw.read, 1)

            state["on_decode"] = read_during_decode
            self.assertEqual(tw.seek(cookie), cookie)
            self.assertEqual(other, ["x"])
            self.assertEqual(after, ["d"])
            self.assertEqual(tw.read(1), "e")

    def test_seek_clear_of_decoded_chars(self):
        # Another thread reads the rest of the stream while seek() releases
        # the previous string, and seek() must not use decoded_chars after
        # that.
        with self.open_text(b"abcdefghxy", unit=8) as (tw, state):
            self.assertEqual(tw.read(3), "abc")
            cookie = tw.tell()

            other = []
            after = []

            def read_during_decode():
                other.append(tw.read(1))
                state["on_release"] = lambda: self.call_in_thread(after, tw.read)

            state["on_decode"] = read_during_decode
            self.assertEqual(tw.seek(cookie), cookie)
            self.assertEqual(other, ["x"])
            self.assertEqual(after, ["defgh"])
            self.assertEqual(tw.read(), "")


if __name__ == "__main__":
    unittest.main()
