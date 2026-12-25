from test.test_json import PyTest, CTest
from io import StringIO

class TestIterencode:
    def test_writerencode(self):
        class MyJSONEncoder(self.json.JSONEncoder):
            def iterencode(self, o):
                for chunk in super().iterencode(o):
                    yield chunk.upper()

        enc = MyJSONEncoder()
        fp = StringIO()
        enc.writerencode("foo", fp)
        self.assertEqual(fp.getvalue(), '"FOO"')

class TestPyIterencode(TestIterencode, PyTest): pass
class TestCIterencode(TestIterencode, CTest): pass
