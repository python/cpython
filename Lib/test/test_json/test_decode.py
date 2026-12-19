import decimal
import unittest.mock
from io import StringIO
from collections import OrderedDict
from test.test_json import PyTest, CTest
from test import support


class TestDecode:
    def test_decimal(self):
        rval = self.loads('1.1', parse_float=decimal.Decimal)
        self.assertIsInstance(rval, decimal.Decimal)
        self.assertEqual(rval, decimal.Decimal('1.1'))

    def test_float(self):
        rval = self.loads('1', parse_int=float)
        self.assertIsInstance(rval, float)
        self.assertEqual(rval, 1.0)

    def test_nonascii_digits_rejected(self):
        # JSON specifies only ascii digits, see gh-125687
        for num in ["1\uff10", "0.\uff10", "0e\uff10"]:
            with self.assertRaises(self.JSONDecodeError):
                self.loads(num)

    def test_bytes(self):
        self.assertEqual(self.loads(b"1"), 1)

    def test_parse_constant(self):
        for constant, expected in [
            ("Infinity", "INFINITY"),
            ("-Infinity", "-INFINITY"),
            ("NaN", "NAN"),
        ]:
            self.assertEqual(
                self.loads(constant, parse_constant=str.upper), expected
            )

    def test_constant_invalid_case(self):
        for constant in [
            "nan", "NAN", "naN", "infinity", "INFINITY", "inFiniTy"
        ]:
            with self.assertRaises(self.JSONDecodeError):
                self.loads(constant)

    def test_empty_objects(self):
        self.assertEqual(self.loads('{}'), {})
        self.assertEqual(self.loads('[]'), [])
        self.assertEqual(self.loads('""'), "")

    def test_object_hook(self):
        s = '{"a":{"b":{}}}'

        expected_result = {"a":{"b":{"x":1}, "x":1}, "x":1}
        expected_hook_arguments = [
            {}, {"b": {"x":1}}, {"a": {"b": {"x":1}, "x":1}}
        ]

        hook_arguments = []

        def hook(x):
            hook_arguments.append(x)
            return {**x, "x":1}

        result = self.loads(s, object_hook=hook)

        self.assertEqual(result, expected_result)
        self.assertEqual(hook_arguments, expected_hook_arguments)


    def test_object_pairs_hook(self):
        s = '{"xkd":1, "kcw":2, "art":3, "hxm":4, "qrt":5, "pad":6, "hoy":7}'
        p = [("xkd", 1), ("kcw", 2), ("art", 3), ("hxm", 4),
             ("qrt", 5), ("pad", 6), ("hoy", 7)]
        self.assertEqual(self.loads(s), eval(s))
        self.assertEqual(self.loads(s, object_pairs_hook=lambda x: x), p)
        self.assertEqual(self.json.load(StringIO(s),
                                        object_pairs_hook=lambda x: x), p)
        od = self.loads(s, object_pairs_hook=OrderedDict)
        self.assertEqual(od, OrderedDict(p))
        self.assertEqual(type(od), OrderedDict)
        # the object_pairs_hook takes priority over the object_hook
        self.assertEqual(self.loads(s, object_pairs_hook=OrderedDict,
                                    object_hook=lambda x: None),
                         OrderedDict(p))
        # check that empty object literals work (see #17368)
        self.assertEqual(self.loads('{}', object_pairs_hook=OrderedDict),
                         OrderedDict())
        self.assertEqual(self.loads('{"empty": {}}',
                                    object_pairs_hook=OrderedDict),
                         OrderedDict([('empty', OrderedDict())]))

    def test_array_hook(self):
        s = '[1, 2, 3]'
        t = self.loads(s, array_hook=tuple)
        self.assertEqual(t, (1, 2, 3))
        self.assertEqual(type(t), tuple)

        # Nested array in inner structure with object_hook
        s = '{"xkd": [[1], [2], [3]]}'
        p = frozendict(xkd=((1,), (2,), (3,)))
        data = self.loads(s, object_hook=frozendict, array_hook=tuple)
        self.assertEqual(data, p)
        self.assertEqual(type(data), frozendict)
        self.assertEqual(type(data["xkd"]), tuple)
        for item in data["xkd"]:
            self.assertEqual(type(item), tuple)

        self.assertEqual(self.loads('[]', array_hook=tuple), ())

    def test_load_array_hook(self):
        # json.load must forward array_hook to loads
        fp = StringIO('[10, 20, 30]')
        result = self.json.load(fp, array_hook=tuple)
        self.assertEqual(result, (10, 20, 30))
        self.assertEqual(type(result), tuple)

    def test_decoder_optimizations(self):
        # Several optimizations were made that skip over calls to
        # the whitespace regex, so this test is designed to try and
        # exercise the uncommon cases. The array cases are already covered.
        rval = self.loads('{   "key"    :    "value"    ,  "k":"v"    }')
        self.assertEqual(rval, {"key":"value", "k":"v"})

    def check_keys_reuse(self, source, loads):
        rval = loads(source)
        (a, b), (c, d) = sorted(rval[0]), sorted(rval[1])
        self.assertIs(a, c)
        self.assertIs(b, d)

    def test_keys_reuse(self):
        s = '[{"a_key": 1, "b_\xe9": 2}, {"a_key": 3, "b_\xe9": 4}]'
        self.check_keys_reuse(s, self.loads)
        decoder = self.json.decoder.JSONDecoder()
        self.check_keys_reuse(s, decoder.decode)
        self.assertFalse(decoder.memo)

    def test_extra_data(self):
        s = '[1, 2, 3]5'
        msg = 'Extra data'
        self.assertRaisesRegex(self.JSONDecodeError, msg, self.loads, s)

    def test_invalid_escape(self):
        s = '["abc\\y"]'
        msg = 'escape'
        self.assertRaisesRegex(self.JSONDecodeError, msg, self.loads, s)

    def test_invalid_input_type(self):
        msg = 'the JSON object must be str'
        for value in [1, 3.14, [], {}, None]:
            self.assertRaisesRegex(TypeError, msg, self.loads, value)

    def test_string_with_utf8_bom(self):
        # see #18958
        bom_json = "[1,2,3]".encode('utf-8-sig').decode('utf-8')
        with self.assertRaises(self.JSONDecodeError) as cm:
            self.loads(bom_json)
        self.assertIn('BOM', str(cm.exception))
        with self.assertRaises(self.JSONDecodeError) as cm:
            self.json.load(StringIO(bom_json))
        self.assertIn('BOM', str(cm.exception))
        # make sure that the BOM is not detected in the middle of a string
        bom = ''.encode('utf-8-sig').decode('utf-8')
        bom_in_str = f'"{bom}"'
        self.assertEqual(self.loads(bom_in_str), '\ufeff')
        self.assertEqual(self.json.load(StringIO(bom_in_str)), '\ufeff')

    def test_negative_index(self):
        d = self.json.JSONDecoder()
        self.assertRaises(ValueError, d.raw_decode, 'a'*42, -50000)
        for doc, idx in (('1', -1), ('[1]', -1), ('[1]', -3), ('"a"', -3)):
            with self.subTest(doc=doc, idx=idx):
                with self.assertRaisesRegex(ValueError,
                                            'idx cannot be negative'):
                    d.raw_decode(doc, idx)

    def test_unterminated_string(self):
        d = self.json.JSONDecoder()
        self.assertRaises(self.JSONDecodeError, d.raw_decode, '"\\')

    def test_limit_int(self):
        maxdigits = 5000
        with support.adjust_int_max_str_digits(maxdigits):
            self.loads('1' * maxdigits)
            with self.assertRaises(ValueError):
                self.loads('1' * (maxdigits + 1))

    def test_int_boundaries(self):
        # Values around the signed/unsigned 64-bit limits and the
        # 19-vs-20 digit fast-path threshold of the C accelerator.
        for s in ['0', '-0',
                  '9223372036854775807',    # LLONG_MAX
                  '9223372036854775808',     # LLONG_MAX + 1
                  '-9223372036854775808',    # LLONG_MIN
                  '-9223372036854775809',    # LLONG_MIN - 1
                  '9999999999999999999',     # largest 19-digit
                  '-9999999999999999999',
                  '18446744073709551615',    # ULLONG_MAX (20 digits)
                  '18446744073709551616',    # ULLONG_MAX + 1
                  '10000000000000000000',    # smallest 20-digit
                  '-10000000000000000000']:
            with self.subTest(s=s):
                self.assertEqual(self.loads(s), int(s))

    def test_long_float(self):
        # A float longer than the C accelerator's stack buffer.
        s = '0.' + '1' * 200
        self.assertEqual(self.loads(s), float(s))

    def test_explicit_cls_skips_json_decoder_default(self):
        class CustomDecoder:
            pass

        with unittest.mock.patch.object(
                CustomDecoder, 'decode', create=True) as mock_decode:
            self.loads('{}', cls=CustomDecoder)
        mock_decode.assert_called_once()


class TestPyDecode(TestDecode, PyTest): pass
class TestCDecode(TestDecode, CTest): pass
