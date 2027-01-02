import unittest

from test.support import import_helper, threading_helper
from test.support.threading_helper import run_concurrently

expat = import_helper.import_module("xml.parsers.expat")


NTHREADS = 10
CHUNK = b'<a x="1">text</a>' * 50


@threading_helper.requires_working_threading()
class TestPyExpat(unittest.TestCase):
    def check_shared_parser(self, parser, workers=()):
        parser.Parse(b'<root>', False)

        def parse():
            for _ in range(100):
                try:
                    parser.Parse(CHUNK, False)
                except RuntimeError:
                    # Another thread can be inside a handler.
                    pass

        run_concurrently(worker_func=[parse] * (NTHREADS - len(workers))
                                     + list(workers))
        parser.Parse(b'</root>', True)

    def test_shared_parser_without_handlers(self):
        parser = expat.ParserCreate()
        self.check_shared_parser(parser)

    def test_shared_parser(self):
        parser = expat.ParserCreate()
        count = 0

        def start(name, attrs):
            nonlocal count
            count += 1

        parser.StartElementHandler = start
        parser.CharacterDataHandler = lambda data: None
        self.check_shared_parser(parser)
        self.assertGreater(count, 0)

    def test_change_attributes(self):
        parser = expat.ParserCreate()

        def start(name, attrs):
            pass

        def chardata(data):
            pass

        def change():
            for i in range(100):
                parser.StartElementHandler = start if i % 2 else None
                parser.CharacterDataHandler = chardata if i % 3 else None
                parser.buffer_text = i % 2
                parser.buffer_size = 100 + i
                parser.ordered_attributes = i % 2
                parser.StartElementHandler
                parser.CurrentLineNumber
                parser.buffer_used

        self.check_shared_parser(parser, [change] * 2)


if __name__ == "__main__":
    unittest.main()
