from test.test_json import PyTest, CTest
from io import StringIO

class TestEncodeTo:
    def test_iterencode(self):
        class MyJSONEncoder(self.json.JSONEncoder):
            def iterencode(self, o):
                for chunk in super().iterencode(o):
                    yield chunk.upper()

        enc = MyJSONEncoder()
        fp = StringIO()
        enc.encode_to("foo", fp)
        self.assertEqual(fp.getvalue(), '"FOO"')

    def test_none(self):
        class EvilWriter:
            write = None

        enc = self.json.JSONEncoder()
        with self.assertRaises(TypeError):
            enc.encode_to(0, EvilWriter())

class TestPyEncodeTo(TestEncodeTo, PyTest): pass
class TestCEncodeTo(TestEncodeTo, CTest): pass
