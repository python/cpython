# XXX TypeErrors on calling handlers, or on bad return values from a
# handler, are obscure and unhelpful.

import abc
import functools
import os
import re
import sys
import sysconfig
import textwrap
import unittest
import traceback
from io import BytesIO
from test import support
from test.support import import_helper, os_helper
from test.support import sortdict
from unittest import mock
from xml.parsers import expat
from xml.parsers.expat import errors


class SetAttributeTest(unittest.TestCase):
    def setUp(self):
        self.parser = expat.ParserCreate(namespace_separator='!')

    def test_buffer_text(self):
        self.assertIs(self.parser.buffer_text, False)
        for x in 0, 1, 2, 0:
            self.parser.buffer_text = x
            self.assertIs(self.parser.buffer_text, bool(x))

    def test_namespace_prefixes(self):
        self.assertIs(self.parser.namespace_prefixes, False)
        for x in 0, 1, 2, 0:
            self.parser.namespace_prefixes = x
            self.assertIs(self.parser.namespace_prefixes, bool(x))

    def test_ordered_attributes(self):
        self.assertIs(self.parser.ordered_attributes, False)
        for x in 0, 1, 2, 0:
            self.parser.ordered_attributes = x
            self.assertIs(self.parser.ordered_attributes, bool(x))

    def test_specified_attributes(self):
        self.assertIs(self.parser.specified_attributes, False)
        for x in 0, 1, 2, 0:
            self.parser.specified_attributes = x
            self.assertIs(self.parser.specified_attributes, bool(x))

    def test_invalid_attributes(self):
        with self.assertRaises(AttributeError):
            self.parser.returns_unicode = 1
        with self.assertRaises(AttributeError):
            self.parser.returns_unicode

        # Issue #25019
        self.assertRaises(TypeError, setattr, self.parser, range(0xF), 0)
        self.assertRaises(TypeError, self.parser.__setattr__, range(0xF), 0)
        self.assertRaises(TypeError, getattr, self.parser, range(0xF))


data = b'''\
<?xml version="1.0" encoding="iso-8859-1" standalone="no"?>
<?xml-stylesheet href="stylesheet.css"?>
<!-- comment data -->
<!DOCTYPE quotations SYSTEM "quotations.dtd" [
<!ELEMENT root ANY>
<!ATTLIST root attr1 CDATA #REQUIRED attr2 CDATA #IMPLIED>
<!NOTATION notation SYSTEM "notation.jpeg">
<!ENTITY acirc "&#226;">
<!ENTITY external_entity SYSTEM "entity.file">
<!ENTITY unparsed_entity SYSTEM "entity.file" NDATA notation>
%unparsed_entity;
]>

<root attr1="value1" attr2="value2&#8000;">
<myns:subelement xmlns:myns="http://www.python.org/namespace">
     Contents of subelements
</myns:subelement>
<sub2><![CDATA[contents of CDATA section]]></sub2>
&external_entity;
&skipped_entity;
\xb5
</root>
'''


# Produce UTF-8 output
class ParseTest(unittest.TestCase):
    class Outputter:
        def __init__(self):
            self.out = []

        def StartElementHandler(self, name, attrs):
            self.out.append('Start element: ' + repr(name) + ' ' +
                            sortdict(attrs))

        def EndElementHandler(self, name):
            self.out.append('End element: ' + repr(name))

        def CharacterDataHandler(self, data):
            data = data.strip()
            if data:
                self.out.append('Character data: ' + repr(data))

        def ProcessingInstructionHandler(self, target, data):
            self.out.append('PI: ' + repr(target) + ' ' + repr(data))

        def StartNamespaceDeclHandler(self, prefix, uri):
            self.out.append('NS decl: ' + repr(prefix) + ' ' + repr(uri))

        def EndNamespaceDeclHandler(self, prefix):
            self.out.append('End of NS decl: ' + repr(prefix))

        def StartCdataSectionHandler(self):
            self.out.append('Start of CDATA section')

        def EndCdataSectionHandler(self):
            self.out.append('End of CDATA section')

        def CommentHandler(self, text):
            self.out.append('Comment: ' + repr(text))

        def NotationDeclHandler(self, *args):
            name, base, sysid, pubid = args
            self.out.append('Notation declared: %s' %(args,))

        def UnparsedEntityDeclHandler(self, *args):
            entityName, base, systemId, publicId, notationName = args
            self.out.append('Unparsed entity decl: %s' %(args,))

        def NotStandaloneHandler(self):
            self.out.append('Not standalone')
            return 1

        def ExternalEntityRefHandler(self, *args):
            context, base, sysId, pubId = args
            self.out.append('External entity ref: %s' %(args[1:],))
            return 1

        def StartDoctypeDeclHandler(self, *args):
            self.out.append(('Start doctype', args))
            return 1

        def EndDoctypeDeclHandler(self):
            self.out.append("End doctype")
            return 1

        def EntityDeclHandler(self, *args):
            self.out.append(('Entity declaration', args))
            return 1

        def XmlDeclHandler(self, *args):
            self.out.append(('XML declaration', args))
            return 1

        def ElementDeclHandler(self, *args):
            self.out.append(('Element declaration', args))
            return 1

        def AttlistDeclHandler(self, *args):
            self.out.append(('Attribute list declaration', args))
            return 1

        def SkippedEntityHandler(self, *args):
            self.out.append(("Skipped entity", args))
            return 1

        def DefaultHandler(self, userData):
            pass

        def DefaultHandlerExpand(self, userData):
            pass

    handler_names = [
        'StartElementHandler', 'EndElementHandler', 'CharacterDataHandler',
        'ProcessingInstructionHandler', 'UnparsedEntityDeclHandler',
        'NotationDeclHandler', 'StartNamespaceDeclHandler',
        'EndNamespaceDeclHandler', 'CommentHandler',
        'StartCdataSectionHandler', 'EndCdataSectionHandler', 'DefaultHandler',
        'DefaultHandlerExpand', 'NotStandaloneHandler',
        'ExternalEntityRefHandler', 'StartDoctypeDeclHandler',
        'EndDoctypeDeclHandler', 'EntityDeclHandler', 'XmlDeclHandler',
        'ElementDeclHandler', 'AttlistDeclHandler', 'SkippedEntityHandler',
        ]

    def _hookup_callbacks(self, parser, handler):
        """
        Set each of the callbacks defined on handler and named in
        self.handler_names on the given parser.
        """
        for name in self.handler_names:
            setattr(parser, name, getattr(handler, name))

    def _verify_parse_output(self, operations):
        expected_operations = [
            ('XML declaration', ('1.0', 'iso-8859-1', 0)),
            'PI: \'xml-stylesheet\' \'href="stylesheet.css"\'',
            "Comment: ' comment data '",
            "Not standalone",
            ("Start doctype", ('quotations', 'quotations.dtd', None, 1)),
            ('Element declaration', ('root', (2, 0, None, ()))),
            ('Attribute list declaration', ('root', 'attr1', 'CDATA', None,
                1)),
            ('Attribute list declaration', ('root', 'attr2', 'CDATA', None,
                0)),
            "Notation declared: ('notation', None, 'notation.jpeg', None)",
            ('Entity declaration', ('acirc', 0, '\xe2', None, None, None, None)),
            ('Entity declaration', ('external_entity', 0, None, None,
                'entity.file', None, None)),
            "Unparsed entity decl: ('unparsed_entity', None, 'entity.file', None, 'notation')",
            "Not standalone",
            "End doctype",
            "Start element: 'root' {'attr1': 'value1', 'attr2': 'value2\u1f40'}",
            "NS decl: 'myns' 'http://www.python.org/namespace'",
            "Start element: 'http://www.python.org/namespace!subelement' {}",
            "Character data: 'Contents of subelements'",
            "End element: 'http://www.python.org/namespace!subelement'",
            "End of NS decl: 'myns'",
            "Start element: 'sub2' {}",
            'Start of CDATA section',
            "Character data: 'contents of CDATA section'",
            'End of CDATA section',
            "End element: 'sub2'",
            "External entity ref: (None, 'entity.file', None)",
            ('Skipped entity', ('skipped_entity', 0)),
            "Character data: '\xb5'",
            "End element: 'root'",
        ]
        self.assertEqual(operations, expected_operations)

    def test_parse_bytes(self):
        out = self.Outputter()
        parser = expat.ParserCreate(namespace_separator='!')
        self._hookup_callbacks(parser, out)

        parser.Parse(data, True)

        operations = out.out
        self._verify_parse_output(operations)
        # Issue #6697.
        self.assertRaises(AttributeError, getattr, parser, '\uD800')

    def test_parse_str(self):
        out = self.Outputter()
        parser = expat.ParserCreate(namespace_separator='!')
        self._hookup_callbacks(parser, out)

        parser.Parse(data.decode('iso-8859-1'), True)

        operations = out.out
        self._verify_parse_output(operations)

    def test_parse_file(self):
        # Try parsing a file
        out = self.Outputter()
        parser = expat.ParserCreate(namespace_separator='!')
        self._hookup_callbacks(parser, out)
        file = BytesIO(data)

        parser.ParseFile(file)

        operations = out.out
        self._verify_parse_output(operations)

    def test_parse_again(self):
        parser = expat.ParserCreate()
        file = BytesIO(data)
        parser.ParseFile(file)
        # Issue 6676: ensure a meaningful exception is raised when attempting
        # to parse more than one XML document per xmlparser instance,
        # a limitation of the Expat library.
        with self.assertRaises(expat.error) as cm:
            parser.ParseFile(file)
        self.assertEqual(expat.ErrorString(cm.exception.code),
                          expat.errors.XML_ERROR_FINISHED)

    @support.subTests("encoding", ("utf-8", "utf-16"))
    def test_parse_reentrancy_with_encoding(self, encoding):
        # See https://github.com/python/cpython/issues/146169.
        parser = expat.ParserCreate(encoding=encoding)

        def CharacterDataHandler(data):
            return parser.Parse(data, False)
        CharacterDataHandler = mock.Mock(wraps=CharacterDataHandler)
        parser.CharacterDataHandler = CharacterDataHandler

        payload = "<a>x".encode(encoding)
        msg = re.escape("cannot call Parse() from within a handler")
        with self.assertRaisesRegex(RuntimeError, msg):
            for i in range(len(payload)):
                parser.Parse(payload[i:i+1], i == len(payload) - 1)
        CharacterDataHandler.assert_called_once_with("x")

    @support.subTests("encoding", ("utf-8", "utf-16"))
    def test_parse_file_reentrancy_with_encoding(self, encoding):
        # See https://github.com/python/cpython/issues/146169.
        parser = expat.ParserCreate(encoding=encoding)

        def CharacterDataHandler(data):
            return parser.ParseFile(BytesIO(data.encode(encoding)))
        CharacterDataHandler = mock.Mock(wraps=CharacterDataHandler)
        parser.CharacterDataHandler = CharacterDataHandler

        payload = "<a>x".encode(encoding)
        payload_buffer = BytesIO(payload)
        msg = re.escape("cannot call ParseFile() from within a handler")
        with self.assertRaisesRegex(RuntimeError, msg):
            parser.ParseFile(payload_buffer)
        CharacterDataHandler.assert_called_once_with("x")

    def test_parse_file_reentrant_read(self):
        # gh-163186: file.read() calling Parse() on the same parser must not
        # invalidate the buffer that ParseFile() copies the data into.
        parser = expat.ParserCreate()
        attrs = []
        parser.StartElementHandler = lambda name, a: attrs.append(a)
        chunks = [b"B" * 1024 + b"'/>", b""]

        class File:
            def read(self, size):
                if len(chunks) == 2:
                    # A long unfinished tag makes Expat grow its buffer.
                    parser.Parse(b"<root attr='" + b"A" * 10000, False)
                return chunks.pop(0)

        parser.ParseFile(File())
        self.assertEqual(attrs, [{"attr": "A" * 10000 + "B" * 1024}])

    @support.subTests("encoding", ("utf-8", "utf-16"))
    def test_parse_reentrancy_allowed_for_external_parser(self, encoding):
        parser = expat.ParserCreate(encoding=encoding)
        subparser = parser.ExternalEntityParserCreate(None, encoding)
        payload_extstr = '<!ENTITY ext SYSTEM "entity.file">'

        def ExternalEntityRefHandler(*args):
            subparser.Parse(payload_extstr, True)
            # return a nonzero integer to indicate that parsing continues
            return 1
        ExternalEntityRefHandler = mock.Mock(wraps=ExternalEntityRefHandler)
        parser.ExternalEntityRefHandler = ExternalEntityRefHandler

        payload = textwrap.dedent(f"""\
            <?xml version="1.0" standalone="no"?>
            <!DOCTYPE quotations SYSTEM "quotations.dtd" [{payload_extstr}]>
            <root>&ext;</root>
        """).encode(encoding)

        # Check that external parsers be called from parent's handlers.
        for i in range(len(payload)):
            parser.Parse(payload[i:i+1], i == len(payload) - 1)
        external_ref_args = ('ext', None, 'entity.file', None)
        ExternalEntityRefHandler.assert_called_once_with(*external_ref_args)

    @support.subTests("encoding", ("utf-8", "utf-16"))
    def test_parse_file_reentrancy_allowed_for_external_parser(self, encoding):
        parser = expat.ParserCreate(encoding=encoding)
        subparser = parser.ExternalEntityParserCreate(None, encoding)
        payload_extstr = '<!ENTITY ext SYSTEM "entity.file">'

        def ExternalEntityRefHandler(*args):
            subparser.ParseFile(BytesIO(payload_extstr.encode(encoding)))
            # return a nonzero integer to indicate that parsing continues
            return 1
        ExternalEntityRefHandler = mock.Mock(wraps=ExternalEntityRefHandler)
        parser.ExternalEntityRefHandler = ExternalEntityRefHandler

        payload = textwrap.dedent(f"""\
            <?xml version="1.0" standalone="no"?>
            <!DOCTYPE quotations SYSTEM "quotations.dtd" [{payload_extstr}]>
            <root>&ext;</root>
        """).encode(encoding)

        # Check that external parsers be called from parent's handlers.
        parser.ParseFile(BytesIO(payload))
        external_ref_args = ('ext', None, 'entity.file', None)
        ExternalEntityRefHandler.assert_called_once_with(*external_ref_args)

    @support.subTests('encoding', [
        # built-in Expat encodings
        'iso-8859-1', 'utf-8', 'utf-16', 'utf-16be', 'utf-16le',
        # 8-bit Python encodings
        'iso8859-1', 'iso8859-2', 'iso8859-3', 'iso8859-4', 'iso8859-5',
        'iso8859-6', 'iso8859-7', 'iso8859-8', 'iso8859-9', 'iso8859-10',
        'iso8859-13', 'iso8859-14', 'iso8859-15', 'iso8859-16',
        'cp437', 'cp720', 'cp737', 'cp775', 'cp850', 'cp852',
        'cp855', 'cp856', 'cp857', 'cp858', 'cp860', 'cp861', 'cp862',
        'cp863', 'cp865', 'cp866', 'cp869', 'cp874', 'cp1006', 'cp1125',
        'cp1250', 'cp1251', 'cp1252', 'cp1253', 'cp1254', 'cp1255',
        'cp1256', 'cp1257', 'cp1258',
        'mac-cyrillic', 'mac-greek', 'mac-iceland', 'mac-latin2',
        'mac-roman', 'mac-turkish',
        'koi8-r', 'koi8-t', 'koi8-u', 'kz1048', 'ptcp154',
        # multi-byte Python encodings
        "cp932", "cp949", "cp950",
        "Big5","EUC-JP", "GB2312", "GBK", "johab", "Shift_JIS",
        'UTF8', 'utf-8-sig',
        "Big5-HKSCS", "EUC_JIS-2004", "EUC_JISX0213",
        "Shift_JIS-2004", "Shift_JISX0213",
    ])
    def test_supported_encodings(self, encoding):
        out = self.Outputter()
        parser = expat.ParserCreate()
        self._hookup_callbacks(parser, out)
        c = 'éπя\u05d0\u060c€'.encode(encoding, 'ignore').decode(encoding)[0]
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                f'<root>{c}</root>').encode(encoding)
        parser.Parse(data, True)
        self.assertEqual(out.out, [
            ('XML declaration', ('1.0', encoding, -1)),
            "Start element: 'root' {}",
            f'Character data: {c!r}',
            "End element: 'root'",
        ])

    @support.subTests('encoding', [
        'UTF-8', 'utf-8', 'utf8', 'utf-16', 'utf-16le', 'utf-16be',
        'koi8-u', 'cp1125', 'cp1251', 'iso8859-5', 'mac-cyrillic',
    ])
    def test_supported_encodings2(self, encoding):
        out = self.Outputter()
        parser = expat.ParserCreate()
        self._hookup_callbacks(parser, out)
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                '<!-- коментар -->'
                '<корінь атрибут="значення">зміст</корінь>').encode(encoding)
        parser.Parse(data, True)
        self.assertEqual(out.out, [
            ('XML declaration', ('1.0', encoding, -1)),
            "Comment: ' коментар '",
            "Start element: 'корінь' {'атрибут': 'значення'}",
            "Character data: 'зміст'",
            "End element: 'корінь'",
        ])

    @support.subTests('encoding', [
        'utf-8', 'utf-16', 'utf-16be', 'utf-16le',
    ])
    def test_supported_non_bmp(self, encoding):
        out = self.Outputter()
        parser = expat.ParserCreate()
        self._hookup_callbacks(parser, out)
        c = '\U00020e6d\U00028e36'
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                f'<root>{c}</root>').encode(encoding)
        parser.Parse(data, True)
        self.assertEqual(out.out, [
            ('XML declaration', ('1.0', encoding, -1)),
            "Start element: 'root' {}",
            f'Character data: {c!r}',
            "End element: 'root'",
        ])

    @support.subTests('encoding', [
        'UTF8', 'utf-8-sig',
        "Big5-HKSCS", "EUC_JIS-2004", "EUC_JISX0213",
        "Shift_JIS-2004", "Shift_JISX0213",
    ])
    def test_unsupported_non_bmp(self, encoding):
        parser = expat.ParserCreate()
        c = '\U00020e6d\U00028e36'
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                f'<root>{c}</root>').encode(encoding)
        with self.assertRaises(expat.ExpatError):
            parser.Parse(data, True)

    @support.subTests('encoding', [
        'UTF-7',
        "unicode-escape", "raw-unicode-escape",
        "EUC-KR",
        "GB18030",
        "HZ-GB-2312",
        "ISO-2022-JP", "ISO-2022-JP-1", "ISO-2022-JP-2004",
        "ISO-2022-JP-2", "ISO-2022-JP-3", "ISO-2022-JP-EXT",
        "ISO-2022-KR",
    ])
    def test_unsupported_encodings(self, encoding):
        parser = expat.ParserCreate()
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                '<root></root>').encode(encoding)
        with self.assertRaises(ValueError):
            parser.Parse(data, True)

        parser = expat.ParserCreate()
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                '<root></root>').encode()
        with self.assertRaises(ValueError):
            parser.Parse(data, True)

    @support.subTests('encoding', [
        'cp037', 'cp273', 'cp424', 'cp500', 'cp864', 'cp875',
        'cp1026', 'cp1140',
        'mac_arabic', 'mac_farsi',
    ])
    def test_incompatible_encodings(self, encoding):
        parser = expat.ParserCreate()
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                '<root></root>').encode(encoding)
        with self.assertRaises(expat.ExpatError):
            parser.Parse(data, True)

        parser = expat.ParserCreate()
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                '<root></root>').encode()
        with self.assertRaisesRegex(expat.ExpatError, 'unknown encoding'):
            parser.Parse(data, True)

    @support.subTests('encoding', [
        'hex_codec', 'rot_13',
    ])
    def test_non_text_encodings(self, encoding):
        parser = expat.ParserCreate()
        data = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
                '<root></root>').encode()
        with self.assertRaises(LookupError):
            parser.Parse(data, True)

    def test_undefined_encoding(self):
        parser = expat.ParserCreate()
        data = b'<?xml version="1.0" encoding="undefined"?>\n<root></root>'
        with self.assertRaises(UnicodeError):
            parser.Parse(data, True)

    def test_unknown_encoding(self):
        parser = expat.ParserCreate()
        data = b'<?xml version="1.0" encoding="xyz"?>\n<root></root>'
        with self.assertRaises(LookupError):
            parser.Parse(data, True)

    @support.subTests('sample,exception', [
        (b'<x> \xa1</x>', UnicodeDecodeError),  # crashed
        (b'<x> \xa1</x', UnicodeDecodeError),  # crashed
        (b'<x> \xa1', expat.ExpatError),
    ])
    def test_multibyte_encoding_errors(self, sample, exception):
        parser = expat.ParserCreate()
        data = b'<?xml version="1.0" encoding="EUC-JP"?>\n' + sample
        with self.assertRaises(exception):
            parser.Parse(data, True)

class NamespaceSeparatorTest(unittest.TestCase):
    def test_legal(self):
        # Tests that make sure we get errors when the namespace_separator value
        # is illegal, and that we don't for good values:
        expat.ParserCreate()
        expat.ParserCreate(namespace_separator=None)
        expat.ParserCreate(namespace_separator=' ')

    def test_illegal(self):
        with self.assertRaisesRegex(TypeError,
                r"ParserCreate\(\) argument (2|'namespace_separator') "
                r"must be str or None, not int"):
            expat.ParserCreate(namespace_separator=42)

        try:
            expat.ParserCreate(namespace_separator='too long')
            self.fail()
        except ValueError as e:
            self.assertEqual(str(e),
                'namespace_separator must be at most one character, omitted, or None')

    def test_zero_length(self):
        # ParserCreate() needs to accept a namespace_separator of zero length
        # to satisfy the requirements of RDF applications that are required
        # to simply glue together the namespace URI and the localname.  Though
        # considered a wart of the RDF specifications, it needs to be supported.
        #
        # See XML-SIG mailing list thread starting with
        # http://mail.python.org/pipermail/xml-sig/2001-April/005202.html
        #
        expat.ParserCreate(namespace_separator='') # too short


class InterningTest(unittest.TestCase):
    def test(self):
        # Test the interning machinery.
        p = expat.ParserCreate()
        L = []
        def collector(name, *args):
            L.append(name)
        p.StartElementHandler = collector
        p.EndElementHandler = collector
        p.Parse(b"<e> <e/> <e></e> </e>", True)
        tag = L[0]
        self.assertEqual(len(L), 6)
        for entry in L:
            # L should have the same string repeated over and over.
            self.assertTrue(tag is entry)

    def test_issue9402(self):
        # create an ExternalEntityParserCreate with buffer text
        class ExternalOutputter:
            def __init__(self, parser):
                self.parser = parser
                self.parser_result = None

            def ExternalEntityRefHandler(self, context, base, sysId, pubId):
                external_parser = self.parser.ExternalEntityParserCreate("")
                self.parser_result = external_parser.Parse(b"", True)
                return 1

        parser = expat.ParserCreate(namespace_separator='!')
        parser.buffer_text = 1
        out = ExternalOutputter(parser)
        parser.ExternalEntityRefHandler = out.ExternalEntityRefHandler
        parser.Parse(data, True)
        self.assertEqual(out.parser_result, 1)


class BufferTextTest(unittest.TestCase):
    def setUp(self):
        self.stuff = []
        self.parser = expat.ParserCreate()
        self.parser.buffer_text = 1
        self.parser.CharacterDataHandler = self.CharacterDataHandler

    def check(self, expected, label):
        self.assertEqual(self.stuff, expected,
                "%s\nstuff    = %r\nexpected = %r"
                % (label, self.stuff, map(str, expected)))

    def CharacterDataHandler(self, text):
        self.stuff.append(text)

    def StartElementHandler(self, name, attrs):
        self.stuff.append("<%s>" % name)
        bt = attrs.get("buffer-text")
        if bt == "yes":
            self.parser.buffer_text = 1
        elif bt == "no":
            self.parser.buffer_text = 0

    def EndElementHandler(self, name):
        self.stuff.append("</%s>" % name)

    def CommentHandler(self, data):
        self.stuff.append("<!--%s-->" % data)

    def setHandlers(self, handlers=[]):
        for name in handlers:
            setattr(self.parser, name, getattr(self, name))

    def test_default_to_disabled(self):
        parser = expat.ParserCreate()
        self.assertFalse(parser.buffer_text)

    def test_buffering_enabled(self):
        # Make sure buffering is turned on
        self.assertTrue(self.parser.buffer_text)
        self.parser.Parse(b"<a>1<b/>2<c/>3</a>", True)
        self.assertEqual(self.stuff, ['123'],
                         "buffered text not properly collapsed")

    def test1(self):
        # XXX This test exposes more detail of Expat's text chunking than we
        # XXX like, but it tests what we need to concisely.
        self.setHandlers(["StartElementHandler"])
        self.parser.Parse(b"<a>1<b buffer-text='no'/>2\n3<c buffer-text='yes'/>4\n5</a>", True)
        self.assertEqual(self.stuff,
                         ["<a>", "1", "<b>", "2", "\n", "3", "<c>", "4\n5"],
                         "buffering control not reacting as expected")

    def test2(self):
        self.parser.Parse(b"<a>1<b/>&lt;2&gt;<c/>&#32;\n&#x20;3</a>", True)
        self.assertEqual(self.stuff, ["1<2> \n 3"],
                         "buffered text not properly collapsed")

    def test3(self):
        self.setHandlers(["StartElementHandler"])
        self.parser.Parse(b"<a>1<b/>2<c/>3</a>", True)
        self.assertEqual(self.stuff, ["<a>", "1", "<b>", "2", "<c>", "3"],
                         "buffered text not properly split")

    def test4(self):
        self.setHandlers(["StartElementHandler", "EndElementHandler"])
        self.parser.CharacterDataHandler = None
        self.parser.Parse(b"<a>1<b/>2<c/>3</a>", True)
        self.assertEqual(self.stuff,
                         ["<a>", "<b>", "</b>", "<c>", "</c>", "</a>"])

    def test5(self):
        self.setHandlers(["StartElementHandler", "EndElementHandler"])
        self.parser.Parse(b"<a>1<b></b>2<c/>3</a>", True)
        self.assertEqual(self.stuff,
            ["<a>", "1", "<b>", "</b>", "2", "<c>", "</c>", "3", "</a>"])

    def test6(self):
        self.setHandlers(["CommentHandler", "EndElementHandler",
                    "StartElementHandler"])
        self.parser.Parse(b"<a>1<b/>2<c></c>345</a> ", True)
        self.assertEqual(self.stuff,
            ["<a>", "1", "<b>", "</b>", "2", "<c>", "</c>", "345", "</a>"],
            "buffered text not properly split")

    def test7(self):
        self.setHandlers(["CommentHandler", "EndElementHandler",
                    "StartElementHandler"])
        self.parser.Parse(b"<a>1<b/>2<c></c>3<!--abc-->4<!--def-->5</a> ", True)
        self.assertEqual(self.stuff,
                         ["<a>", "1", "<b>", "</b>", "2", "<c>", "</c>", "3",
                          "<!--abc-->", "4", "<!--def-->", "5", "</a>"],
                         "buffered text not properly split")

    def test_change_character_data_handler_in_callback(self):
        # Test that xmlparse_handler_setter() properly handles
        # the special case "parser.CharacterDataHandler = None".
        def handler(*args):
            parser.CharacterDataHandler = None

        handler_wrapper = mock.Mock(wraps=handler)
        parser = expat.ParserCreate()
        parser.CharacterDataHandler = handler_wrapper
        parser.Parse(b"<a>1<b/>2<c></c>3<!--abc-->4<!--def-->5</a> ", True)
        handler_wrapper.assert_called_once()
        self.assertIsNone(parser.CharacterDataHandler)


# Test handling of exception from callback:
class HandlerExceptionTest(unittest.TestCase):
    def StartElementHandler(self, name, attrs):
        raise RuntimeError(f'StartElementHandler: <{name}>')

    def check_traceback_entry(self, entry, filename, funcname):
        self.assertEqual(os.path.basename(entry.filename), filename)
        self.assertEqual(entry.name, funcname)

    @support.cpython_only
    def test_exception(self):
        # gh-66652: test _PyTraceback_Add() used by pyexpat.c to inject frames

        # Change the current directory to the Python source code directory
        # if it is available.
        src_dir = sysconfig.get_config_var('abs_builddir')
        if src_dir:
            have_source = os.path.isdir(src_dir)
        else:
            have_source = False
        if have_source:
            with os_helper.change_cwd(src_dir):
                self._test_exception(have_source)
        else:
            self._test_exception(have_source)

    def _test_exception(self, have_source):
        # Use path relative to the current directory which should be the Python
        # source code directory (if it is available).
        PYEXPAT_C = os.path.join('Modules', 'pyexpat.c')

        parser = expat.ParserCreate()
        parser.StartElementHandler = self.StartElementHandler
        try:
            parser.Parse(b"<a><b><c/></b></a>", True)

            self.fail("the parser did not raise RuntimeError")
        except RuntimeError as exc:
            self.assertEqual(exc.args[0], 'StartElementHandler: <a>', exc)
            entries = traceback.extract_tb(exc.__traceback__)

        self.assertEqual(len(entries), 3, entries)
        self.check_traceback_entry(entries[0],
                                   "test_pyexpat.py", "_test_exception")
        self.check_traceback_entry(entries[1],
                                   os.path.basename(PYEXPAT_C),
                                   "StartElement")
        self.check_traceback_entry(entries[2],
                                   "test_pyexpat.py", "StartElementHandler")

        # Check that the traceback contains the relevant line in
        # Modules/pyexpat.c. Skip the test if Modules/pyexpat.c is not
        # available.
        if have_source and os.path.exists(PYEXPAT_C):
            self.assertIn('call_with_frame("StartElement"',
                          entries[1].line)

    def test_invalid_NotStandalone(self):
        parser = expat.ParserCreate()
        parser.NotStandaloneHandler = mock.Mock(return_value="bad value")
        parser.ElementDeclHandler = lambda _1, _2: None

        payload = b"""\
<!DOCTYPE quotations SYSTEM "quotations.dtd" [<!ELEMENT root ANY>]><root/>
"""
        with self.assertRaises(TypeError) as cm:
            parser.Parse(payload, True)
        parser.NotStandaloneHandler.assert_called_once()

        notes = ["invalid 'NotStandalone' event handler return value"]
        self.assertEqual(cm.exception.__notes__, notes)

    def test_invalid_ExternalEntityRefHandler(self):
        parser = expat.ParserCreate()
        parser.UseForeignDTD()
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_ALWAYS)
        parser.ExternalEntityRefHandler = mock.Mock(return_value=None)

        with self.assertRaises(TypeError) as cm:
            parser.Parse(b"<?xml version='1.0'?><element/>", True)
        parser.ExternalEntityRefHandler.assert_called_once()

        notes = ["invalid 'ExternalEntityRef' event handler return value"]
        self.assertEqual(cm.exception.__notes__, notes)


# Test Current* members:
class PositionTest(unittest.TestCase):
    def StartElementHandler(self, name, attrs):
        self.check_pos('s')

    def EndElementHandler(self, name):
        self.check_pos('e')

    def check_pos(self, event):
        pos = (event,
               self.parser.CurrentByteIndex,
               self.parser.CurrentLineNumber,
               self.parser.CurrentColumnNumber)
        self.assertTrue(self.upto < len(self.expected_list),
                        'too many parser events')
        expected = self.expected_list[self.upto]
        self.assertEqual(pos, expected,
                'Expected position %s, got position %s' %(pos, expected))
        self.upto += 1

    def test(self):
        self.parser = expat.ParserCreate()
        self.parser.StartElementHandler = self.StartElementHandler
        self.parser.EndElementHandler = self.EndElementHandler
        self.upto = 0
        self.expected_list = [('s', 0, 1, 0), ('s', 5, 2, 1), ('s', 11, 3, 2),
                              ('e', 15, 3, 6), ('e', 17, 4, 1), ('e', 22, 5, 0)]

        xml = b'<a>\n <b>\n  <c/>\n </b>\n</a>'
        self.parser.Parse(xml, True)


class sf1296433Test(unittest.TestCase):
    def test_parse_only_xml_data(self):
        # https://bugs.python.org/issue1296433
        #
        xml = "<?xml version='1.0' encoding='iso8859'?><s>%s</s>" % ('a' * 1025)
        # this one doesn't crash
        #xml = "<?xml version='1.0'?><s>%s</s>" % ('a' * 10000)

        class SpecificException(Exception):
            pass

        def handler(text):
            raise SpecificException

        parser = expat.ParserCreate()
        parser.CharacterDataHandler = handler

        self.assertRaises(SpecificException, parser.Parse, xml.encode('iso8859'))


class DefaultHandlerExceptionTest(unittest.TestCase):
    # In a document that is not UTF-8, Expat passes a long piece of text such
    # as this comment to the default handler in chunks of at most 1024 bytes,
    # re-reading the handler between chunks.  Clearing the handler from within
    # the callback, by raising or by setting it to None, must not crash.
    xml = ("<?xml version='1.0' encoding='iso8859'?><s><!--%s--></s>"
           % ('a' * 2000)).encode('iso8859')

    class SpecificException(Exception):
        pass

    def check(self, name):
        def handler(text):
            if text.startswith('<!--'):
                raise self.SpecificException

        parser = expat.ParserCreate()
        setattr(parser, name, handler)
        self.assertRaises(self.SpecificException, parser.Parse, self.xml, True)

    def test_DefaultHandler(self):
        self.check('DefaultHandler')

    def test_DefaultHandlerExpand(self):
        self.check('DefaultHandlerExpand')

    def check_unset_in_callback(self, name):
        parser = expat.ParserCreate()
        calls = []
        def handler(text):
            calls.append(text)
            if text.startswith('<!--'):
                setattr(parser, name, None)
        setattr(parser, name, handler)
        parser.Parse(self.xml, True)
        self.assertTrue(calls[-1].startswith('<!--'), calls)

    def test_unset_DefaultHandler_in_callback(self):
        self.check_unset_in_callback('DefaultHandler')

    def test_unset_DefaultHandlerExpand_in_callback(self):
        self.check_unset_in_callback('DefaultHandlerExpand')

    def check_unset_in_result_destructor(self, name):
        # The handler's result is released after the handler has returned,
        # but while Expat is still passing the comment to the default handler.
        parser = expat.ParserCreate()
        class Result:
            def __del__(self):
                setattr(parser, name, None)
        calls = []
        def handler(text):
            calls.append(text)
            if text.startswith('<!--'):
                return Result()
        setattr(parser, name, handler)
        parser.Parse(self.xml, True)
        self.assertTrue(calls[-1].startswith('<!--'), calls)

    def test_unset_DefaultHandler_in_result_destructor(self):
        self.check_unset_in_result_destructor('DefaultHandler')

    def test_unset_DefaultHandlerExpand_in_result_destructor(self):
        self.check_unset_in_result_destructor('DefaultHandlerExpand')

    def test_unset_DefaultHandler_in_CharacterDataHandler_result(self):
        # With buffer_text, the CharacterDataHandler is called, and its
        # result released, just before the default handler is called.
        parser = expat.ParserCreate()
        class Result:
            def __del__(self):
                parser.DefaultHandler = None
        parser.buffer_text = True
        parser.CharacterDataHandler = lambda text: Result()
        parser.DefaultHandler = lambda text: None
        xml = ("<?xml version='1.0' encoding='iso8859'?><s>a<!--%s--></s>"
               % ('a' * 2000)).encode('iso8859')
        parser.Parse(xml, True)

    def test_CharacterDataHandler_with_buffer_text(self):
        # With buffer_text, buffered character data is passed to the
        # CharacterDataHandler just before the default handler is called;
        # an exception there clears the handlers while Expat is still
        # passing the comment to the default handler.
        def handler(text):
            raise self.SpecificException

        parser = expat.ParserCreate()
        parser.buffer_text = True
        parser.CharacterDataHandler = handler
        parser.DefaultHandler = lambda text: None
        xml = ("<?xml version='1.0' encoding='iso8859'?><s>a<!--%s--></s>"
               % ('a' * 2000)).encode('iso8859')
        self.assertRaises(self.SpecificException, parser.Parse, xml, True)


class ChardataBufferTest(unittest.TestCase):
    """
    test setting of chardata buffer size
    """

    def test_1025_bytes(self):
        self.assertEqual(self.small_buffer_test(1025), 2)

    def test_1000_bytes(self):
        self.assertEqual(self.small_buffer_test(1000), 1)

    def test_wrong_size(self):
        parser = expat.ParserCreate()
        parser.buffer_text = 1
        with self.assertRaises(ValueError):
            parser.buffer_size = -1
        with self.assertRaises(ValueError):
            parser.buffer_size = 0
        with self.assertRaises((ValueError, OverflowError)):
            parser.buffer_size = sys.maxsize + 1
        with self.assertRaises(TypeError):
            parser.buffer_size = 512.0

    def test_unchanged_size(self):
        xml1 = b"<?xml version='1.0' encoding='iso8859'?><s>" + b'a' * 512
        xml2 = b'a'*512 + b'</s>'
        parser = expat.ParserCreate()
        parser.CharacterDataHandler = self.counting_handler
        parser.buffer_size = 512
        parser.buffer_text = 1

        # Feed 512 bytes of character data: the handler should be called
        # once.
        self.n = 0
        parser.Parse(xml1)
        self.assertEqual(self.n, 1)

        # Reassign to buffer_size, but assign the same size.
        parser.buffer_size = parser.buffer_size
        self.assertEqual(self.n, 1)

        # Try parsing rest of the document
        parser.Parse(xml2)
        self.assertEqual(self.n, 2)


    def test_disabling_buffer(self):
        xml1 = b"<?xml version='1.0' encoding='iso8859'?><a>" + b'a' * 512
        xml2 = b'b' * 1024
        xml3 = b'c' * 1024 + b'</a>'
        parser = expat.ParserCreate()
        parser.CharacterDataHandler = self.counting_handler
        parser.buffer_text = 1
        parser.buffer_size = 1024
        self.assertEqual(parser.buffer_size, 1024)

        # Parse one chunk of XML
        self.n = 0
        parser.Parse(xml1, False)
        self.assertEqual(parser.buffer_size, 1024)
        self.assertEqual(self.n, 1)

        # Turn off buffering and parse the next chunk.
        parser.buffer_text = 0
        self.assertFalse(parser.buffer_text)
        self.assertEqual(parser.buffer_size, 1024)
        for i in range(10):
            parser.Parse(xml2, False)
        self.assertEqual(self.n, 11)

        parser.buffer_text = 1
        self.assertTrue(parser.buffer_text)
        self.assertEqual(parser.buffer_size, 1024)
        parser.Parse(xml3, True)
        self.assertEqual(self.n, 12)

    def test_disable_buffer_in_character_handler(self):
        parser = expat.ParserCreate()
        parser.buffer_size = 2
        parser.buffer_text = True
        seen = []

        def consume(text):
            seen.append(text)
            if len(seen) == 1:
                parser.buffer_text = False

        parser.CharacterDataHandler = consume
        parser.Parse(b'<r>a&#65;bc</r>', True)
        self.assertEqual(''.join(seen), 'aAbc')

    def test_clear_element_handler_during_flush(self):
        parser = expat.ParserCreate()
        parser.buffer_text = True
        elements = []

        def consume(text):
            parser.StartElementHandler = None

        parser.CharacterDataHandler = consume
        parser.StartElementHandler = lambda name, attrs: elements.append(name)
        parser.Parse(b'<r>abc<s/></r>', True)
        self.assertEqual(elements, ['r'])

    def counting_handler(self, text):
        self.n += 1

    def small_buffer_test(self, buffer_len):
        xml = b"<?xml version='1.0' encoding='iso8859'?><s>" + b'a' * buffer_len + b'</s>'
        parser = expat.ParserCreate()
        parser.CharacterDataHandler = self.counting_handler
        parser.buffer_size = 1024
        parser.buffer_text = 1

        self.n = 0
        parser.Parse(xml)
        return self.n

    def test_change_size_1(self):
        xml1 = b"<?xml version='1.0' encoding='iso8859'?><a><s>" + b'a' * 1024
        xml2 = b'aaa</s><s>' + b'a' * 1025 + b'</s></a>'
        parser = expat.ParserCreate()
        parser.CharacterDataHandler = self.counting_handler
        parser.buffer_text = 1
        parser.buffer_size = 1024
        self.assertEqual(parser.buffer_size, 1024)

        self.n = 0
        parser.Parse(xml1, False)
        parser.buffer_size *= 2
        self.assertEqual(parser.buffer_size, 2048)
        parser.Parse(xml2, True)
        self.assertEqual(self.n, 2)

    def test_change_size_2(self):
        xml1 = b"<?xml version='1.0' encoding='iso8859'?><a>a<s>" + b'a' * 1023
        xml2 = b'aaa</s><s>' + b'a' * 1025 + b'</s></a>'
        parser = expat.ParserCreate()
        parser.CharacterDataHandler = self.counting_handler
        parser.buffer_text = 1
        parser.buffer_size = 2048
        self.assertEqual(parser.buffer_size, 2048)

        self.n=0
        parser.Parse(xml1, False)
        parser.buffer_size = parser.buffer_size // 2
        self.assertEqual(parser.buffer_size, 1024)
        parser.Parse(xml2, True)
        self.assertEqual(self.n, 4)

    @support.requires_resource('cpu')
    @support.requires_resource('walltime')
    @support.bigmemtest(size=2**31, memuse=4, dry_run=False)
    def test_large_character_data_does_not_crash(self, size):
        # See https://github.com/python/cpython/issues/148441
        parser = expat.ParserCreate()
        parser.buffer_text = True
        parser.buffer_size = 2**31 - 1  # INT_MAX
        N = 2049 * (1 << 20) - 3  # Character data greater than INT_MAX
        self.assertGreater(N, parser.buffer_size)
        parser.CharacterDataHandler = lambda text: None
        xml_data = b"<r>" + b"A" * N + b"</r>"
        self.assertEqual(parser.Parse(xml_data, True), 1)

class ElementDeclHandlerTest(unittest.TestCase):
    def test_trigger_leak(self):
        # Unfixed, this test would leak the memory of the so-called
        # "content model" in function ``my_ElementDeclHandler`` of pyexpat.
        # See https://github.com/python/cpython/issues/140593.
        data = textwrap.dedent('''\
            <!DOCTYPE quotations SYSTEM "quotations.dtd" [
                <!ELEMENT root ANY>
            ]>
            <root/>
        ''').encode('UTF-8')

        parser = expat.ParserCreate()
        parser.NotStandaloneHandler = lambda: 1.234  # arbitrary float
        parser.ElementDeclHandler = lambda _1, _2: None
        self.assertRaises(TypeError, parser.Parse, data, True)

    @support.run_with_limited_c_stack(800_000)
    @support.skip_emscripten_stack_overflow()
    @support.skip_wasi_stack_overflow()
    def test_deeply_nested_content_model(self):
        # This should raise a RecursionError and not crash.
        # See https://github.com/python/cpython/issues/145986.
        N = 800_000
        data = (
            b'<!DOCTYPE root [\n<!ELEMENT root '
            + b'(a, ' * N + b'a' + b')' * N
            + b'>\n]>\n<root/>\n'
        )

        parser = expat.ParserCreate()
        parser.ElementDeclHandler = lambda _1, _2: None
        with support.infinite_recursion():
            with self.assertRaises(RecursionError):
                parser.Parse(data)

class MalformedInputTest(unittest.TestCase):
    def test1(self):
        xml = b"\0\r\n"
        parser = expat.ParserCreate()
        try:
            parser.Parse(xml, True)
            self.fail()
        except expat.ExpatError as e:
            self.assertEqual(str(e), 'unclosed token: line 2, column 0')

    def test2(self):
        # \xc2\x85 is UTF-8 encoded U+0085 (NEXT LINE)
        xml = b"<?xml version\xc2\x85='1.0'?>\r\n"
        parser = expat.ParserCreate()
        err_pattern = r'XML declaration not well-formed: line 1, column \d+'
        with self.assertRaisesRegex(expat.ExpatError, err_pattern):
            parser.Parse(xml, True)

class ErrorMessageTest(unittest.TestCase):
    def test_codes(self):
        # verify mapping of errors.codes and errors.messages
        self.assertEqual(errors.XML_ERROR_SYNTAX,
                         errors.messages[errors.codes[errors.XML_ERROR_SYNTAX]])

    def test_expaterror(self):
        xml = b'<'
        parser = expat.ParserCreate()
        try:
            parser.Parse(xml, True)
            self.fail()
        except expat.ExpatError as e:
            self.assertEqual(e.code,
                             errors.codes[errors.XML_ERROR_UNCLOSED_TOKEN])


class ForeignDTDTests(unittest.TestCase):
    """
    Tests for the UseForeignDTD method of expat parser objects.
    """
    def test_use_foreign_dtd(self):
        """
        If UseForeignDTD is passed True and a document without an external
        entity reference is parsed, ExternalEntityRefHandler is first called
        with None for the public and system ids.
        """
        handler_call_args = []
        def resolve_entity(context, base, system_id, public_id):
            handler_call_args.append((public_id, system_id))
            return 1

        parser = expat.ParserCreate()
        parser.UseForeignDTD(True)
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_ALWAYS)
        parser.ExternalEntityRefHandler = resolve_entity
        parser.Parse(b"<?xml version='1.0'?><element/>")
        self.assertEqual(handler_call_args, [(None, None)])

        # test UseForeignDTD() is equal to UseForeignDTD(True)
        handler_call_args[:] = []

        parser = expat.ParserCreate()
        parser.UseForeignDTD()
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_ALWAYS)
        parser.ExternalEntityRefHandler = resolve_entity
        parser.Parse(b"<?xml version='1.0'?><element/>")
        self.assertEqual(handler_call_args, [(None, None)])

    def test_ignore_use_foreign_dtd(self):
        """
        If UseForeignDTD is passed True and a document with an external
        entity reference is parsed, ExternalEntityRefHandler is called with
        the public and system ids from the document.
        """
        handler_call_args = []
        def resolve_entity(context, base, system_id, public_id):
            handler_call_args.append((public_id, system_id))
            return 1

        parser = expat.ParserCreate()
        parser.UseForeignDTD(True)
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_ALWAYS)
        parser.ExternalEntityRefHandler = resolve_entity
        parser.Parse(
            b"<?xml version='1.0'?><!DOCTYPE foo PUBLIC 'bar' 'baz'><element/>")
        self.assertEqual(handler_call_args, [("bar", "baz")])


class ParentParserLifetimeTest(unittest.TestCase):
    """
    Subparsers make use of their parent XML_Parser inside of Expat.
    As a result, parent parsers need to outlive subparsers.

    See https://github.com/python/cpython/issues/139400.
    """

    def test_parent_parser_outlives_its_subparsers__single(self):
        parser = expat.ParserCreate()
        subparser = parser.ExternalEntityParserCreate(None)

        # Now try to cause garbage collection of the parent parser
        # while it's still being referenced by a related subparser.
        del parser

    def test_parent_parser_outlives_its_subparsers__multiple(self):
        parser = expat.ParserCreate()
        subparser_one = parser.ExternalEntityParserCreate(None)
        subparser_two = parser.ExternalEntityParserCreate(None)

        # Now try to cause garbage collection of the parent parser
        # while it's still being referenced by a related subparser.
        del parser

    def test_parent_parser_outlives_its_subparsers__chain(self):
        parser = expat.ParserCreate()
        subparser = parser.ExternalEntityParserCreate(None)
        subsubparser = subparser.ExternalEntityParserCreate(None)

        # Now try to cause garbage collection of the parent parsers
        # while they are still being referenced by a related subparser.
        del parser
        del subparser

    # gh-155485: GetReparseDeferralEnabled always returns False with Expat <2.6.0.
    @unittest.skipIf(not expat.ParserCreate().GetReparseDeferralEnabled(),
                     "requires Python compiled with Expat >= 2.6.0")
    def test_subparser_inherits_reparse_deferral(self):
        for enabled in (True, False):
            parser = expat.ParserCreate()
            parser.SetReparseDeferralEnabled(enabled)
            subparser = parser.ExternalEntityParserCreate(None)
            self.assertEqual(subparser.GetReparseDeferralEnabled(), enabled)


class ExternalEntityParserCreateErrorTest(unittest.TestCase):
    """ExternalEntityParserCreate error paths should not crash or leak
    refcounts on the parent parser.

    See https://github.com/python/cpython/issues/144984.
    """

    @classmethod
    def setUpClass(cls):
        cls.testcapi = import_helper.import_module('_testcapi')

    @support.nomemtest
    def test_error_path_no_crash(self):
        # When an allocation inside ExternalEntityParserCreate fails,
        # the partially-initialized subparser is deallocated.  This
        # must not dereference NULL handlers or double-decrement the
        # parent parser's refcount.
        parser = expat.ParserCreate()
        parser.buffer_text = True
        rc_before = sys.getrefcount(parser)

        with self.assertRaises(MemoryError):
            with support.inject_memory_error_cm(1, 10):
                parser.ExternalEntityParserCreate(None)

        rc_after = sys.getrefcount(parser)
        self.assertEqual(rc_after, rc_before)


class ReparseDeferralTest(unittest.TestCase):
    def test_getter_setter_round_trip(self):
        parser = expat.ParserCreate()
        enabled = (expat.version_info >= (2, 6, 0))

        self.assertIs(parser.GetReparseDeferralEnabled(), enabled)
        parser.SetReparseDeferralEnabled(False)
        self.assertIs(parser.GetReparseDeferralEnabled(), False)
        parser.SetReparseDeferralEnabled(True)
        self.assertIs(parser.GetReparseDeferralEnabled(), enabled)

    def test_reparse_deferral_enabled(self):
        if expat.version_info < (2, 6, 0):
            self.skipTest(f'Expat {expat.version_info} does not '
                          'support reparse deferral')

        started = []

        def start_element(name, _):
            started.append(name)

        parser = expat.ParserCreate()
        parser.StartElementHandler = start_element
        self.assertTrue(parser.GetReparseDeferralEnabled())

        for chunk in (b'<doc', b'/>'):
            parser.Parse(chunk, False)

        # The key test: Have handlers already fired?  Expecting: no.
        self.assertEqual(started, [])

        parser.Parse(b'', True)

        self.assertEqual(started, ['doc'])

    def test_reparse_deferral_disabled(self):
        started = []

        def start_element(name, _):
            started.append(name)

        parser = expat.ParserCreate()
        parser.StartElementHandler = start_element
        if expat.version_info >= (2, 6, 0):
            parser.SetReparseDeferralEnabled(False)
        self.assertFalse(parser.GetReparseDeferralEnabled())

        for chunk in (b'<doc', b'/>'):
            parser.Parse(chunk, False)

        # The key test: Have handlers already fired?  Expecting: yes.
        self.assertEqual(started, ['doc'])


class AttackProtectionTestBase(abc.ABC):
    """
    Base class for testing protections against XML payloads with
    disproportionate amplification.

    The protections being tested should detect and prevent attacks
    that leverage disproportionate amplification from small inputs.
    """

    @staticmethod
    def exponential_expansion_payload(*, nrows, ncols, text='.'):
        """Create a billion laughs attack payload.

        Be careful: the number of total items is pow(n, k), thereby
        requiring at least pow(ncols, nrows) * sizeof(text) memory!
        """
        template = textwrap.dedent(f"""\
            <?xml version="1.0"?>
            <!DOCTYPE doc [
                <!ENTITY row0 "{text}">
                <!ELEMENT doc (#PCDATA)>
            {{body}}
            ]>
            <doc>&row{nrows};</doc>
        """).rstrip()

        body = '\n'.join(
            f'<!ENTITY row{i + 1} "{f"&row{i};" * ncols}">'
            for i in range(nrows)
        )
        body = textwrap.indent(body, ' ' * 4)
        return template.format(body=body)

    def test_payload_generation(self):
        # self-test for exponential_expansion_payload()
        payload = self.exponential_expansion_payload(nrows=2, ncols=3)
        self.assertEqual(payload, textwrap.dedent("""\
            <?xml version="1.0"?>
            <!DOCTYPE doc [
                <!ENTITY row0 ".">
                <!ELEMENT doc (#PCDATA)>
                <!ENTITY row1 "&row0;&row0;&row0;">
                <!ENTITY row2 "&row1;&row1;&row1;">
            ]>
            <doc>&row2;</doc>
        """).rstrip())

    def assert_root_parser_failure(self, func, /, *args, **kwargs):
        """Check that func(*args, **kwargs) is invalid for a sub-parser."""
        msg = "parser must be a root parser"
        self.assertRaisesRegex(expat.ExpatError, msg, func, *args, **kwargs)

    @abc.abstractmethod
    def assert_rejected(self, func, /, *args, **kwargs):
        """Assert that func(*args, **kwargs) triggers the attack protection.

        Note: this method must ensure that the attack protection being tested
        is the one that is actually triggered at runtime, e.g., by matching
        the exact error message.
        """

    @abc.abstractmethod
    def set_activation_threshold(self, parser, threshold):
        """Set the activation threshold for the tested protection."""

    @abc.abstractmethod
    def set_maximum_amplification(self, parser, max_factor):
        """Set the maximum amplification factor for the tested protection."""

    @abc.abstractmethod
    def test_set_activation_threshold__threshold_reached(self):
        """Test when the activation threshold is exceeded."""

    @abc.abstractmethod
    def test_set_activation_threshold__threshold_not_reached(self):
        """Test when the activation threshold is not exceeded."""

    def test_set_activation_threshold__invalid_threshold_type(self):
        parser = expat.ParserCreate()
        setter = functools.partial(self.set_activation_threshold, parser)

        self.assertRaises(TypeError, setter, 1.0)
        self.assertRaises(TypeError, setter, -1.5)
        self.assertRaises(ValueError, setter, -5)

    def test_set_activation_threshold__invalid_threshold_range(self):
        _testcapi = import_helper.import_module("_testcapi")
        parser = expat.ParserCreate()
        setter = functools.partial(self.set_activation_threshold, parser)

        self.assertRaises(OverflowError, setter, _testcapi.ULLONG_MAX + 1)

    def test_set_activation_threshold__fail_for_subparser(self):
        parser = expat.ParserCreate()
        subparser = parser.ExternalEntityParserCreate(None)
        setter = functools.partial(self.set_activation_threshold, subparser)
        self.assert_root_parser_failure(setter, 12345)

    @abc.abstractmethod
    def test_set_maximum_amplification__amplification_exceeded(self):
        """Test when the amplification factor is exceeded."""

    @abc.abstractmethod
    def test_set_maximum_amplification__amplification_not_exceeded(self):
        """Test when the amplification factor is not exceeded."""

    def test_set_maximum_amplification__infinity(self):
        inf = float('inf')  # an 'inf' threshold is allowed by Expat
        parser = expat.ParserCreate()
        self.assertIsNone(self.set_maximum_amplification(parser, inf))

    def test_set_maximum_amplification__invalid_max_factor_type(self):
        parser = expat.ParserCreate()
        setter = functools.partial(self.set_maximum_amplification, parser)

        self.assertRaises(TypeError, setter, None)
        self.assertRaises(TypeError, setter, 'abc')

    def test_set_maximum_amplification__invalid_max_factor_range(self):
        parser = expat.ParserCreate()
        setter = functools.partial(self.set_maximum_amplification, parser)

        msg = re.escape("'max_factor' must be at least 1.0")
        self.assertRaisesRegex(expat.ExpatError, msg, setter, float('nan'))
        self.assertRaisesRegex(expat.ExpatError, msg, setter, 0.99)

    def test_set_maximum_amplification__fail_for_subparser(self):
        parser = expat.ParserCreate()
        subparser = parser.ExternalEntityParserCreate(None)
        setter = functools.partial(self.set_maximum_amplification, subparser)
        self.assert_root_parser_failure(setter, 123.45)


@unittest.skipIf(expat.version_info < (2, 4, 0), "requires Expat >= 2.4.0")
class ExpansionProtectionTest(AttackProtectionTestBase, unittest.TestCase):

    def assert_rejected(self, func, /, *args, **kwargs):
        """Check that func(*args, **kwargs) hits the allocation limit."""
        msg = (
            r"limit on input amplification factor \(from DTD and entities\) "
            r"breached: line \d+, column \d+"
        )
        self.assertRaisesRegex(expat.ExpatError, msg, func, *args, **kwargs)

    def set_activation_threshold(self, parser, threshold):
        return parser.SetBillionLaughsAttackProtectionActivationThreshold(threshold)

    def set_maximum_amplification(self, parser, max_factor):
        return parser.SetBillionLaughsAttackProtectionMaximumAmplification(max_factor)

    def test_set_activation_threshold__threshold_reached(self):
        parser = expat.ParserCreate()
        # Choose a threshold expected to be always reached.
        self.set_activation_threshold(parser, 3)
        # Check that the threshold is reached by choosing a small factor
        # and a payload whose peak amplification factor exceeds it.
        self.assertIsNone(self.set_maximum_amplification(parser, 1.0))
        payload = self.exponential_expansion_payload(ncols=10, nrows=4)
        self.assert_rejected(parser.Parse, payload, True)

    def test_set_activation_threshold__threshold_not_reached(self):
        parser = expat.ParserCreate()
        # Choose a threshold expected to be never reached.
        self.set_activation_threshold(parser, pow(10, 5))
        # Check that the threshold is reached by choosing a small factor
        # and a payload whose peak amplification factor exceeds it.
        self.assertIsNone(self.set_maximum_amplification(parser, 1.0))
        payload = self.exponential_expansion_payload(ncols=10, nrows=4)
        self.assertIsNotNone(parser.Parse(payload, True))

    def test_set_maximum_amplification__amplification_exceeded(self):
        parser = expat.ParserCreate()
        # Unconditionally enable maximum activation factor.
        self.set_activation_threshold(parser, 0)
        # Choose a max amplification factor expected to always be exceeded.
        self.assertIsNone(self.set_maximum_amplification(parser, 1.0))
        # Craft a payload for which the peak amplification factor is > 1.0.
        payload = self.exponential_expansion_payload(ncols=1, nrows=2)
        self.assert_rejected(parser.Parse, payload, True)

    def test_set_maximum_amplification__amplification_not_exceeded(self):
        parser = expat.ParserCreate()
        # Unconditionally enable maximum activation factor.
        self.set_activation_threshold(parser, 0)
        # Choose a max amplification factor expected to never be exceeded.
        self.assertIsNone(self.set_maximum_amplification(parser, 1e4))
        # Craft a payload for which the peak amplification factor is < 1e4.
        payload = self.exponential_expansion_payload(ncols=1, nrows=2)
        self.assertIsNotNone(parser.Parse(payload, True))


@unittest.skipIf(not hasattr(expat.XMLParserType,
                             "SetAllocTrackerMaximumAmplification"),
                 "requires Python compiled with Expat >= 2.7.2")
class MemoryProtectionTest(AttackProtectionTestBase, unittest.TestCase):

    # NOTE: with the default Expat configuration, the billion laughs protection
    # may hit before the allocation limiter if exponential_expansion_payload()
    # is not carefully parametrized. As such, the payloads should be chosen so
    # that either the allocation limiter is hit before other protections are
    # triggered or no protection at all is triggered.

    def assert_rejected(self, func, /, *args, **kwargs):
        """Check that func(*args, **kwargs) hits the allocation limit."""
        msg = r"out of memory: line \d+, column \d+"
        self.assertRaisesRegex(expat.ExpatError, msg, func, *args, **kwargs)

    def set_activation_threshold(self, parser, threshold):
        return parser.SetAllocTrackerActivationThreshold(threshold)

    def set_maximum_amplification(self, parser, max_factor):
        return parser.SetAllocTrackerMaximumAmplification(max_factor)

    def test_set_activation_threshold__threshold_reached(self):
        parser = expat.ParserCreate()
        # Choose a threshold expected to be always reached.
        self.set_activation_threshold(parser, 3)
        # Check that the threshold is reached by choosing a small factor
        # and a payload whose peak amplification factor exceeds it.
        self.assertIsNone(self.set_maximum_amplification(parser, 1.0))
        payload = self.exponential_expansion_payload(ncols=10, nrows=4)
        self.assert_rejected(parser.Parse, payload, True)

    def test_set_activation_threshold__threshold_not_reached(self):
        parser = expat.ParserCreate()
        # Choose a threshold expected to be never reached.
        self.set_activation_threshold(parser, pow(10, 5))
        # Check that the threshold is reached by choosing a small factor
        # and a payload whose peak amplification factor exceeds it.
        self.assertIsNone(self.set_maximum_amplification(parser, 1.0))
        payload = self.exponential_expansion_payload(ncols=10, nrows=4)
        self.assertIsNotNone(parser.Parse(payload, True))

    def test_set_maximum_amplification__amplification_exceeded(self):
        parser = expat.ParserCreate()
        # Unconditionally enable maximum activation factor.
        self.set_activation_threshold(parser, 0)
        # Choose a max amplification factor expected to always be exceeded.
        self.assertIsNone(self.set_maximum_amplification(parser, 1.0))
        # Craft a payload for which the peak amplification factor is > 1.0.
        payload = self.exponential_expansion_payload(ncols=1, nrows=2)
        self.assert_rejected(parser.Parse, payload, True)

    def test_set_maximum_amplification__amplification_not_exceeded(self):
        parser = expat.ParserCreate()
        # Unconditionally enable maximum activation factor.
        self.set_activation_threshold(parser, 0)
        # Choose a max amplification factor expected to never be exceeded.
        self.assertIsNone(self.set_maximum_amplification(parser, 1e4))
        # Craft a payload for which the peak amplification factor is < 1e4.
        payload = self.exponential_expansion_payload(ncols=1, nrows=2)
        self.assertIsNotNone(parser.Parse(payload, True))


class VersionTest(unittest.TestCase):

    def _test_version_info(self, v):
        self.assertIsInstance(v[:], tuple)
        self.assertEqual(len(v), 3)
        self.assertIsInstance(v[0], int)
        self.assertIsInstance(v[1], int)
        self.assertIsInstance(v[2], int)
        self.assertIsInstance(v.major, int)
        self.assertIsInstance(v.minor, int)
        self.assertIsInstance(v.micro, int)
        self.assertEqual(v[0], v.major)
        self.assertEqual(v[1], v.minor)
        self.assertEqual(v[2], v.micro)
        self.assertGreaterEqual(v.major, 2)
        self.assertGreaterEqual(v.minor, 0)
        self.assertGreaterEqual(v.micro, 0)

    def test_version_info(self):
        if support.verbose:
            print(f'EXPAT_VERSION = {expat.EXPAT_VERSION}', flush=True)
            print(f'VERSION_INFO = {expat.VERSION_INFO}', flush=True)
            print(f'version_info = {expat.version_info}', flush=True)
        self._test_version_info(expat.VERSION_INFO)
        self._test_version_info(expat.version_info)
        self.assertEqual(expat.EXPAT_VERSION, 'expat_%d.%d.%d' % expat.version_info)
        self.assertEqual(expat.VERSION_INFO[0], expat.version_info[0])


if __name__ == "__main__":
    unittest.main()
