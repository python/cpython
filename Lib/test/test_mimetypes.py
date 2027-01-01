import io
import mimetypes
import os
import shlex
import sys
import unittest.mock
from platform import win32_edition
from test import support
from test.support import cpython_only, force_not_colorized, os_helper, requires_subprocess
from test.support.import_helper import ensure_lazy_imports
from test.support.script_helper import assert_python_ok, assert_python_failure

try:
    import _winapi
except ImportError:
    _winapi = None


def setUpModule():
    global knownfiles
    knownfiles = mimetypes.knownfiles

    # Tell it we don't know about external files:
    mimetypes.knownfiles = []
    mimetypes.inited = False
    mimetypes._default_mime_types()


def tearDownModule():
    # Restore knownfiles to its initial state
    mimetypes.knownfiles = knownfiles


class MimeTypesModuleTestCase(unittest.TestCase):
    def setUp(self):
        mimetypes.inited = False
        mimetypes._default_mime_types()
        mimetypes._db = None

    def test_read_mime_types(self):
        eq = self.assertEqual

        # Unreadable file returns None
        self.assertIsNone(mimetypes.read_mime_types("non-existent"))

        with os_helper.temp_dir() as directory:
            data = "x-application/x-unittest pyunit\n"
            file = os.path.join(directory, "sample.mimetype")
            with open(file, 'w', encoding="utf-8") as f:
                f.write(data)
            mime_dict = mimetypes.read_mime_types(file)
            eq(mime_dict[".pyunit"], "x-application/x-unittest")

            data = "x-application/x-unittest2 pyunit2\n"
            file = os.path.join(directory, "sample2.mimetype")
            with open(file, 'w', encoding="utf-8") as f:
                f.write(data)
            mime_dict = mimetypes.read_mime_types(os_helper.FakePath(file))
            eq(mime_dict[".pyunit2"], "x-application/x-unittest2")

        # bpo-41048: read_mime_types should read the rule file with 'utf-8' encoding.
        # Not with locale encoding. _bootlocale has been imported because io.open(...)
        # uses it.
        data = "application/no-mans-land  Fran\u00E7ais"
        filename = "filename"
        fp = io.StringIO(data)
        with unittest.mock.patch.object(mimetypes, 'open',
                                        return_value=fp) as mock_open:
            mime_dict = mimetypes.read_mime_types(filename)
            mock_open.assert_called_with(filename, encoding='utf-8',
                                         errors='surrogateescape')
        eq(mime_dict[".Français"], "application/no-mans-land")

    def test_read_mime_types_invalid_utf8_comment(self):
        with os_helper.temp_dir() as directory:
            data = (b"# non-UTF-8 comment: \x83\n"
                    b"x-application/x-unittest pyunit\n")
            file = os.path.join(directory, "sample.mimetype")
            with open(file, "wb") as f:
                f.write(data)

            mime_dict = mimetypes.read_mime_types(file)
            self.assertEqual(
                mime_dict[".pyunit"], "x-application/x-unittest")

            db = mimetypes.MimeTypes()
            db.read(file)
            self.assertEqual(
                db.guess_file_type("sample.pyunit")[0],
                "x-application/x-unittest")

            mimetypes.init(files=[file])
            self.assertEqual(
                mimetypes.guess_file_type("sample.pyunit")[0],
                "x-application/x-unittest")

    def test_read_mime_types_invalid_utf8_type(self):
        # A non-UTF-8 byte in a type or extension (not only in a comment) is
        # preserved via surrogateescape, so the mapping is not corrupted.
        with os_helper.temp_dir() as directory:
            data = (b"x-application/x-unittest pyunit\n"
                    b"application/bad\x83 badext\x83\n")
            file = os.path.join(directory, "sample.mimetype")
            with open(file, "wb") as f:
                f.write(data)

            bad_type = b"application/bad\x83".decode("utf-8", "surrogateescape")
            bad_ext = b".badext\x83".decode("utf-8", "surrogateescape")

            mime_dict = mimetypes.read_mime_types(file)
            self.assertEqual(mime_dict[".pyunit"], "x-application/x-unittest")
            self.assertEqual(mime_dict[bad_ext], bad_type)

    def test_init_reinitializes(self):
        # Issue 4936: make sure an init starts clean
        # First, put some poison into the types table
        mimetypes.add_type('foo/bar', '.foobar')
        self.assertEqual(mimetypes.guess_extension('foo/bar'), '.foobar')
        # Reinitialize
        mimetypes.init()
        # Poison should be gone.
        self.assertEqual(mimetypes.guess_extension('foo/bar'), None)

    @unittest.skipIf(sys.platform.startswith("win"), "Non-Windows only")
    def test_guess_known_extensions(self):
        # Issue 37529
        # The test fails on Windows because Windows adds mime types from the Registry
        # and that creates some duplicates.
        from mimetypes import types_map
        for v in types_map.values():
            self.assertIsNotNone(mimetypes.guess_extension(v))

    def test_preferred_extension(self):
        def check_extensions():
            for mime_type, ext in (
                ("application/epub+zip", ".epub"),
                ("application/octet-stream", ".bin"),
                ("application/dicom", ".dcm"),
                ("application/gzip", ".gz"),
                ("application/ogg", ".ogx"),
                ("application/pdf", ".pdf"),
                ("application/postscript", ".ps"),
                ("application/rtf", ".rtf"),
                ("application/sql", ".sql"),
                ("application/texinfo", ".texi"),
                ("application/toml", ".toml"),
                ("application/vnd.apple.mpegurl", ".m3u"),
                ("application/vnd.ms-excel", ".xls"),
                ("application/vnd.ms-fontobject", ".eot"),
                ("application/vnd.ms-powerpoint", ".ppt"),
                ("application/vnd.oasis.opendocument.graphics", ".odg"),
                ("application/vnd.oasis.opendocument.presentation", ".odp"),
                ("application/vnd.oasis.opendocument.spreadsheet", ".ods"),
                ("application/vnd.oasis.opendocument.text", ".odt"),
                ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
                ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
                ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
                ("application/vnd.rar", ".rar"),
                ("application/vnd.sqlite3", ".sqlite3"),
                ("application/x-7z-compressed", ".7z"),
                ("application/x-debian-package", ".deb"),
                ("application/x-httpd-php", ".php"),
                ("application/x-rpm", ".rpm"),
                ("application/x-troff", ".roff"),
                ("application/xml", ".xsl"),
                ("application/yaml", ".yaml"),
                ("audio/flac", ".flac"),
                ("audio/matroska", ".mka"),
                ("audio/mp4", ".m4a"),
                ("audio/mpeg", ".mp3"),
                ("audio/ogg", ".ogg"),
                ("audio/vnd.wave", ".wav"),
                ("audio/webm", ".weba"),
                ("font/otf", ".otf"),
                ("font/ttf", ".ttf"),
                ("font/woff", ".woff"),
                ("font/woff2", ".woff2"),
                ("image/avif", ".avif"),
                ("image/emf", ".emf"),
                ("image/fits", ".fits"),
                ("image/g3fax", ".g3"),
                ("image/jp2", ".jp2"),
                ("image/jpeg", ".jpg"),
                ("image/jpm", ".jpm"),
                ("image/jxl", ".jxl"),
                ("image/t38", ".t38"),
                ("image/tiff", ".tiff"),
                ("image/tiff-fx", ".tfx"),
                ("image/webp", ".webp"),
                ("image/wmf", ".wmf"),
                ("message/rfc822", ".eml"),
                ("model/gltf+json", ".gltf"),
                ("model/gltf-binary", ".glb"),
                ("model/stl", ".stl"),
                ("text/html", ".html"),
                ("text/plain", ".txt"),
                ("text/x-rst", ".rst"),
                ("video/matroska", ".mkv"),
                ("video/matroska-3d", ".mk3d"),
                ("video/mpeg", ".mpeg"),
                ("video/ogg", ".ogv"),
                ("video/quicktime", ".mov"),
                ("video/vnd.avi", ".avi"),
                ("video/x-m4v", ".m4v"),
                ("video/x-ms-wmv", ".wmv"),
            ):
                with self.subTest(mime_type=mime_type, ext=ext):
                    self.assertEqual(mimetypes.guess_extension(mime_type), ext)

        check_extensions()
        mimetypes.init()
        check_extensions()

    def test_guess_file_type(self):
        def check_file_type():
            for mime_type, ext in (
                ("application/yaml", ".yaml"),
                ("application/yaml", ".yml"),
                ("audio/mpeg", ".mp2"),
                ("audio/mpeg", ".mp3"),
                ("video/mpeg", ".m1v"),
                ("video/mpeg", ".mpe"),
                ("video/mpeg", ".mpeg"),
                ("video/mpeg", ".mpg"),
            ):
                with self.subTest(mime_type=mime_type, ext=ext):
                    result, _ = mimetypes.guess_file_type(f"filename{ext}")
                    self.assertEqual(result, mime_type)

        check_file_type()
        mimetypes.init()
        check_file_type()

    def test_init_stability(self):
        mimetypes.init()

        suffix_map = mimetypes.suffix_map
        encodings_map = mimetypes.encodings_map
        types_map = mimetypes.types_map
        common_types = mimetypes.common_types

        mimetypes.init()
        self.assertIsNot(suffix_map, mimetypes.suffix_map)
        self.assertIsNot(encodings_map, mimetypes.encodings_map)
        self.assertIsNot(types_map, mimetypes.types_map)
        self.assertIsNot(common_types, mimetypes.common_types)
        self.assertEqual(suffix_map, mimetypes.suffix_map)
        self.assertEqual(encodings_map, mimetypes.encodings_map)
        self.assertEqual(types_map, mimetypes.types_map)
        self.assertEqual(common_types, mimetypes.common_types)

    def test_init_files(self):
        guess_file_type = mimetypes.guess_file_type
        self.assertEqual(guess_file_type("file.test2")[0], None)

        filename = support.findfile("mime.types2")
        mimetypes.init([filename])
        self.assertEqual(guess_file_type("file.test2")[0], "testing/test2")

        mimetypes.init()
        self.assertEqual(guess_file_type("file.test2")[0], None)

    def test_init_knownfiles(self):
        guess_file_type = mimetypes.guess_file_type
        self.assertEqual(guess_file_type("file.test2")[0], None)

        filename = support.findfile("mime.types2")
        mimetypes.knownfiles = [filename, "non-existent"]
        self.addCleanup(mimetypes.knownfiles.clear)

        mimetypes.init()
        self.assertEqual(guess_file_type("file.test2")[0], "testing/test2")

        mimetypes.init(use_system_defaults=False)
        self.assertEqual(guess_file_type("file.test2")[0], None)

    def test_init_files_without_system_defaults(self):
        guess_file_type = mimetypes.guess_file_type
        mimetypes.knownfiles = [support.findfile("mime.types2")]
        self.addCleanup(mimetypes.knownfiles.clear)

        with os_helper.temp_dir() as directory:
            filename = os.path.join(directory, "sample.mimetype")
            with open(filename, "w", encoding="utf-8") as f:
                f.write("x-application/x-unittest pyunit\n")

            mimetypes.init([filename], use_system_defaults=False)
            self.assertEqual(guess_file_type("file.pyunit")[0],
                             "x-application/x-unittest")
            self.assertEqual(guess_file_type("file.test2")[0], None)

            mimetypes._db = None
            mimetypes.init([filename])
            self.assertEqual(guess_file_type("file.pyunit")[0],
                             "x-application/x-unittest")
            self.assertEqual(guess_file_type("file.test2")[0], "testing/test2")

    @unittest.skipIf(sys.platform == "win32", "non-Windows only")
    def test_default_knownfiles(self):
        self.assertIn("/etc/mime.types", knownfiles)

    def test_added_types_are_used(self):
        mimetypes.add_type('testing/default-type', '')
        mime_type, _ = mimetypes.guess_file_type('')
        self.assertEqual(mime_type, 'testing/default-type')

        mime_type, _ = mimetypes.guess_file_type('test.myext')
        self.assertEqual(mime_type, None)

        mimetypes.add_type('testing/type', '.myext')
        mime_type, _ = mimetypes.guess_file_type('test.myext')
        self.assertEqual(mime_type, 'testing/type')

    def test_add_type_with_undotted_extension_not_supported(self):
        msg = "Extension 'undotted' must start with '.'"
        with self.assertRaisesRegex(ValueError, msg):
            mimetypes.add_type("testing/type", "undotted")
        with self.assertRaisesRegex(ValueError, msg):
            mimetypes.add_type("", "undotted")


class MimeTypesClassTestCase(unittest.TestCase):
    def setUp(self):
        self.db = mimetypes.MimeTypes()

    def test_init_files(self):
        guess_file_type = self.db.guess_file_type
        self.assertEqual(guess_file_type("file.test2")[0], None)

        filename = support.findfile("mime.types2")
        db = mimetypes.MimeTypes([filename])
        guess_file_type = db.guess_file_type
        self.assertEqual(guess_file_type("file.test2")[0], "testing/test2")

    def test_init_knownfiles(self):
        filename = support.findfile("mime.types2")
        mimetypes.knownfiles = [filename, "non-existent"]
        self.addCleanup(mimetypes.knownfiles.clear)

        db = mimetypes.MimeTypes()
        guess_file_type = db.guess_file_type
        self.assertEqual(guess_file_type("file.test2")[0], None)

        db = mimetypes.MimeTypes(use_system_defaults=True)
        guess_file_type = db.guess_file_type
        self.assertEqual(guess_file_type("file.test2")[0], "testing/test2")

    def test_case_sensitivity(self):
        eq = self.assertEqual
        eq(self.db.guess_file_type("foobar.html"), ("text/html", None))
        eq(self.db.guess_type("scheme:foobar.html"), ("text/html", None))
        eq(self.db.guess_file_type("foobar.HTML"), ("text/html", None))
        eq(self.db.guess_type("scheme:foobar.HTML"), ("text/html", None))
        eq(self.db.guess_file_type("foobar.tgz"), ("application/x-tar", "gzip"))
        eq(self.db.guess_type("scheme:foobar.tgz"), ("application/x-tar", "gzip"))
        eq(self.db.guess_file_type("foobar.TGZ"), ("application/x-tar", "gzip"))
        eq(self.db.guess_type("scheme:foobar.TGZ"), ("application/x-tar", "gzip"))
        eq(self.db.guess_file_type("foobar.tar.Z"), ("application/x-tar", "compress"))
        eq(self.db.guess_type("scheme:foobar.tar.Z"), ("application/x-tar", "compress"))
        eq(self.db.guess_file_type("foobar.tar.z"), (None, None))
        eq(self.db.guess_type("scheme:foobar.tar.z"), (None, None))

    def test_suffix_map_case_sensitive_preferred(self):
        self.db.suffix_map[".TEST-SUFFIX"] = ".tar.gz"
        self.db.suffix_map[".test-suffix"] = ".tar.xz"
        self.assertEqual(
            self.db.guess_file_type("example.TEST-SUFFIX"),
            ("application/x-tar", "gzip"),
        )
        self.assertEqual(
            self.db.guess_file_type("example.test-suffix"),
            ("application/x-tar", "xz"),
        )

    def test_added_types_case_sensitive_preferred(self):
        self.db.add_type("text/x-test-uppercase-r", ".R")
        self.db.add_type("text/x-test-lowercase-r", ".r")
        self.assertEqual(
            self.db.guess_file_type("example.R"),
            ("text/x-test-uppercase-r", None),
        )
        self.assertEqual(
            self.db.guess_file_type("example.r"),
            ("text/x-test-lowercase-r", None),
        )
        self.db.add_type("text/x-test-uppercase-non-strict",
                         ".NON-STRICT-EXT", strict=False)
        self.db.add_type("text/x-test-lowercase-non-strict",
                         ".non-strict-ext", strict=False)
        self.assertEqual(
            self.db.guess_file_type("example.NON-STRICT-EXT"),
            (None, None),
        )
        self.assertEqual(
            self.db.guess_file_type("example.non-strict-ext"),
            (None, None),
        )
        self.assertEqual(
            self.db.guess_file_type("example.NON-STRICT-EXT", strict=False),
            ("text/x-test-uppercase-non-strict", None),
        )
        self.assertEqual(
            self.db.guess_file_type("example.non-strict-ext", strict=False),
            ("text/x-test-lowercase-non-strict", None),
        )

    def test_default_data(self):
        eq = self.assertEqual
        eq(self.db.guess_file_type("foo.html"), ("text/html", None))
        eq(self.db.guess_file_type("foo.HTML"), ("text/html", None))
        eq(self.db.guess_file_type("foo.tgz"), ("application/x-tar", "gzip"))
        eq(self.db.guess_file_type("foo.tar.gz"), ("application/x-tar", "gzip"))
        eq(self.db.guess_file_type("foo.tar.Z"), ("application/x-tar", "compress"))
        eq(self.db.guess_file_type("foo.tar.bz2"), ("application/x-tar", "bzip2"))
        eq(self.db.guess_file_type("foo.tar.xz"), ("application/x-tar", "xz"))
        eq(self.db.guess_file_type("foo.vcf"), ("text/vcard", None))
        eq(self.db.guess_file_type("foo.vcard"), ("text/vcard", None))
        eq(self.db.guess_extension("text/vcard"), ".vcf")
        eq(self.db.guess_file_type("foo.gml"), ("application/gml+xml", None))
        eq(self.db.guess_file_type("foo.ent"),
           ("application/xml-external-parsed-entity", None))
        eq(self.db.guess_file_type("foo.appcache"), ("text/cache-manifest", None))
        eq(self.db.guess_file_type("foo.manifest"), (None, None))

    def test_data_urls(self):
        eq = self.assertEqual
        guess_type = self.db.guess_type
        eq(guess_type("data:invalidDataWithoutComma"), (None, None))
        eq(guess_type("data:,thisIsTextPlain"), ("text/plain", None))
        eq(guess_type("data:;base64,thisIsTextPlain"), ("text/plain", None))
        eq(guess_type("data:text/x-foo,thisIsTextXFoo"), ("text/x-foo", None))

    def test_file_parsing(self):
        eq = self.assertEqual
        sio = io.StringIO("x-application/x-unittest pyunit\n")
        self.db.readfp(sio)
        eq(self.db.guess_file_type("foo.pyunit"),
           ("x-application/x-unittest", None))
        eq(self.db.guess_extension("x-application/x-unittest"), ".pyunit")

    def test_non_standard_types(self):
        eq = self.assertEqual
        # First try strict
        eq(self.db.guess_file_type('foo.xul', strict=True), (None, None))
        # And then non-strict
        eq(self.db.guess_file_type('foo.xul', strict=False), ('text/xul', None))
        eq(self.db.guess_file_type('foo.XUL', strict=False), ('text/xul', None))
        eq(self.db.guess_file_type('foo.invalid', strict=False), (None, None))
        eq(self.db.guess_extension('image/jpeg', strict=False), '.jpg')
        eq(self.db.guess_extension('image/JPEG', strict=False), '.jpg')
        eq(self.db.guess_file_type('foo.vcf', strict=False), ('text/vcard', None))
        eq(self.db.guess_extension('text/x-vcard', strict=False), '.vcf')

    def test_filename_with_url_delimiters(self):
        # bpo-38449: URL delimiters cases should be handled also.
        # They would have different mime types if interpreted as URL as
        # compared to when interpreted as filename because of the semicolon.
        eq = self.assertEqual
        gzip_expected = ('application/x-tar', 'gzip')
        for name in (
                ';1.tar.gz',
                '?1.tar.gz',
                '#1.tar.gz',
                '#1#.tar.gz',
                ';1#.tar.gz',
                ';&1=123;?.tar.gz',
                '?k1=v1&k2=v2.tar.gz',
            ):
            for prefix in ('', '/', '\\',
                           'c:', 'c:/', 'c:\\', 'c:/d/', 'c:\\d\\',
                           '//share/server/', '\\\\share\\server\\'):
                path = prefix + name
                with self.subTest(path=path):
                    eq(self.db.guess_file_type(path), gzip_expected)
                    with self.assertWarns(DeprecationWarning):
                        eq(self.db.guess_type(path), gzip_expected)
            expected = (None, None) if os.name == 'nt' else gzip_expected
            for prefix in ('//', '\\\\', '//share/', '\\\\share\\'):
                path = prefix + name
                with self.subTest(path=path):
                    eq(self.db.guess_file_type(path), expected)
                    with self.assertWarns(DeprecationWarning):
                        eq(self.db.guess_type(path), expected)
        eq(self.db.guess_file_type(r" \"\`;b&b&c |.tar.gz"), gzip_expected)
        with self.assertWarns(DeprecationWarning):
            eq(self.db.guess_type(r" \"\`;b&b&c |.tar.gz"), gzip_expected)

        eq(self.db.guess_file_type(r'foo/.tar.gz'), (None, 'gzip'))
        with self.assertWarns(DeprecationWarning):
            eq(self.db.guess_type(r'foo/.tar.gz'), (None, 'gzip'))
        expected = (None, 'gzip') if os.name == 'nt' else gzip_expected
        eq(self.db.guess_file_type(r'foo\.tar.gz'), expected)
        with self.assertWarns(DeprecationWarning):
            eq(self.db.guess_type(r'foo\.tar.gz'), expected)
        eq(self.db.guess_type(r'scheme:foo\.tar.gz'), gzip_expected)

    def test_url(self):
        result = self.db.guess_type('http://host.html')
        msg = 'URL only has a host name, not a file'
        self.assertSequenceEqual(result, (None, None), msg)
        result = self.db.guess_type('http://example.com/host.html')
        msg = 'Should be text/html'
        self.assertSequenceEqual(result, ('text/html', None), msg)
        result = self.db.guess_type('http://example.com/host.html#x.tar')
        self.assertSequenceEqual(result, ('text/html', None))
        result = self.db.guess_type('http://example.com/host.html?q=x.tar')
        self.assertSequenceEqual(result, ('text/html', None))

    def test_file_url(self):
        result = self.db.guess_type('file:///a/b/c/file.txt')
        self.assertSequenceEqual(result, ('text/plain', None))
        # a local path URL which looks a bit like a netloc
        result = self.db.guess_type('file:///host.html')
        self.assertSequenceEqual(result, ('text/html', None))

    def test_guess_all_types(self):
        # First try strict.  Use a set here for testing the results because if
        # test_urllib2 is run before test_mimetypes, global state is modified
        # such that the 'all' set will have more items in it.
        all = self.db.guess_all_extensions('text/plain', strict=True)
        self.assertTrue(set(all) >= {'.bat', '.c', '.h', '.ksh', '.pl', '.txt'})
        self.assertEqual(len(set(all)), len(all))  # no duplicates
        # And now non-strict
        all = self.db.guess_all_extensions('image/jpeg', strict=False)
        self.assertEqual(all, ['.jpg', '.jpe', '.jpeg'])
        # And now for no hits
        all = self.db.guess_all_extensions('image/jpg', strict=True)
        self.assertEqual(all, [])
        # And now for type existing in both strict and non-strict mappings.
        self.db.add_type('test-type', '.strict-ext')
        self.db.add_type('test-type', '.non-strict-ext', strict=False)
        all = self.db.guess_all_extensions('test-type', strict=False)
        self.assertEqual(all, ['.strict-ext', '.non-strict-ext'])
        all = self.db.guess_all_extensions('test-type')
        self.assertEqual(all, ['.strict-ext'])
        # Test that changing the result list does not affect the global state
        all.append('.no-such-ext')
        all = self.db.guess_all_extensions('test-type')
        self.assertNotIn('.no-such-ext', all)

    def test_encoding(self):
        filename = support.findfile("mime.types")
        mimes = mimetypes.MimeTypes([filename])
        exts = mimes.guess_all_extensions('application/vnd.geocube+xml',
                                          strict=True)
        self.assertEqual(exts, ['.g3', '.g\xb3'])

    def test_path_like_ob(self):
        filename = "LICENSE.txt"
        filepath = os_helper.FakePath(filename)
        filepath_with_abs_dir = os_helper.FakePath('/dir/'+filename)
        filepath_relative = os_helper.FakePath('../dir/'+filename)
        path_dir = os_helper.FakePath('./')

        expected = self.db.guess_file_type(filename)

        self.assertEqual(self.db.guess_file_type(filepath), expected)
        with self.assertWarns(DeprecationWarning):
            self.assertEqual(self.db.guess_type(filepath), expected)
        self.assertEqual(self.db.guess_file_type(
            filepath_with_abs_dir), expected)
        with self.assertWarns(DeprecationWarning):
            self.assertEqual(self.db.guess_type(
                filepath_with_abs_dir), expected)
        self.assertEqual(self.db.guess_file_type(filepath_relative), expected)
        with self.assertWarns(DeprecationWarning):
            self.assertEqual(self.db.guess_type(filepath_relative), expected)

        self.assertEqual(self.db.guess_file_type(path_dir), (None, None))
        with self.assertWarns(DeprecationWarning):
            self.assertEqual(self.db.guess_type(path_dir), (None, None))

    def test_bytes_path(self):
        self.assertEqual(self.db.guess_file_type(b'foo.html'),
                         self.db.guess_file_type('foo.html'))
        self.assertEqual(self.db.guess_file_type(b'foo.tar.gz'),
                         self.db.guess_file_type('foo.tar.gz'))
        self.assertEqual(self.db.guess_file_type(b'foo.tgz'),
                         self.db.guess_file_type('foo.tgz'))

    def test_keywords_args_api(self):
        self.assertEqual(self.db.guess_file_type(
            path="foo.html", strict=True), ("text/html", None))
        self.assertEqual(self.db.guess_type(
            url="scheme:foo.html", strict=True), ("text/html", None))
        self.assertEqual(self.db.guess_all_extensions(
            type='image/jpeg', strict=True), ['.jpg', '.jpe', '.jpeg'])


@unittest.skipUnless(sys.platform.startswith("win"), "Windows only")
class Win32MimeTypesTestCase(unittest.TestCase):
    def setUp(self):
        # ensure all entries actually come from the Windows registry
        self.original_types_map = mimetypes.types_map.copy()
        mimetypes.types_map.clear()
        mimetypes.init()
        self.db = mimetypes.MimeTypes()

    def tearDown(self):
        # restore default settings
        mimetypes.types_map.clear()
        mimetypes.types_map.update(self.original_types_map)

    @unittest.skipIf(win32_edition() in ('NanoServer', 'WindowsCoreHeadless', 'IoTEdgeOS'),
                                         "MIME types registry keys unavailable")
    def test_registry_parsing(self):
        # the original, minimum contents of the MIME database in the
        # Windows registry is undocumented AFAIK.
        # Use file types that should *always* exist:
        eq = self.assertEqual
        eq(self.db.guess_file_type("foo.txt"), ("text/plain", None))
        eq(self.db.guess_file_type("image.jpg"), ("image/jpeg", None))
        eq(self.db.guess_file_type("image.png"), ("image/png", None))

    def test_default_knownfiles(self):
        self.assertEqual(knownfiles, [])

    @unittest.skipIf(not hasattr(_winapi, "_mimetypes_read_windows_registry"),
                     "read_windows_registry accelerator unavailable")
    def test_registry_accelerator(self):
        from_accel = {}
        from_reg = {}
        _winapi._mimetypes_read_windows_registry(
            lambda v, k: from_accel.setdefault(k, set()).add(v)
        )
        mimetypes.MimeTypes._read_windows_registry(
            lambda v, k: from_reg.setdefault(k, set()).add(v)
        )
        self.assertEqual(list(from_reg), list(from_accel))
        for k in from_reg:
            self.assertEqual(from_reg[k], from_accel[k])


class MiscTestCase(unittest.TestCase):
    def test__all__(self):
        support.check__all__(self, mimetypes)

    @cpython_only
    def test_lazy_import(self):
        ensure_lazy_imports(
            "mimetypes",
            {"os", "posixpath", "urllib.parse", "argparse", "warnings"},
        )


class CommandLineTest(unittest.TestCase):
    @force_not_colorized
    def test_parse_args(self):
        args, help_text = mimetypes._parse_args("-h")
        self.assertTrue(help_text.startswith("usage: "))

        args, help_text = mimetypes._parse_args("--invalid")
        self.assertTrue(help_text.startswith("usage: "))

        args, _ = mimetypes._parse_args(shlex.split("-l -e image/jpeg"))
        self.assertTrue(args.extension)
        self.assertTrue(args.lenient)
        self.assertEqual(args.type, ["image/jpeg"])

        args, _ = mimetypes._parse_args(shlex.split("-e image/jpeg"))
        self.assertTrue(args.extension)
        self.assertFalse(args.lenient)
        self.assertEqual(args.type, ["image/jpeg"])

        args, _ = mimetypes._parse_args(shlex.split("-l foo.webp"))
        self.assertFalse(args.extension)
        self.assertTrue(args.lenient)
        self.assertEqual(args.type, ["foo.webp"])

        args, _ = mimetypes._parse_args(shlex.split("foo.pic"))
        self.assertFalse(args.extension)
        self.assertFalse(args.lenient)
        self.assertEqual(args.type, ["foo.pic"])

    def test_multiple_inputs(self):
        result = "\n".join(mimetypes._main(shlex.split("foo.pdf foo.png")))
        self.assertEqual(
            result,
            "type: application/pdf encoding: None\n"
            "type: image/png encoding: None"
        )

    def test_multiple_inputs_error(self):
        result = "\n".join(mimetypes._main(shlex.split("foo.pdf foo.bar_ext")))
        self.assertEqual(
            result,
            "type: application/pdf encoding: None\n"
            "error: media type unknown for foo.bar_ext"
        )


    def test_invocation(self):
        for command, expected in [
            ("-e image/jpeg", ".jpg"),
            ("-l foo.webp", "type: image/webp encoding: None"),
        ]:
            result = "\n".join(mimetypes._main(shlex.split(command)))
            self.assertEqual(result, expected)

    def test_invocation_error(self):
        for command, expected in [
            ("-e image/jpg", "error: unknown type image/jpg"),
            ("foo.bar_ext", "error: media type unknown for foo.bar_ext"),
        ]:
            with self.subTest(command=command):
                result = "\n".join(mimetypes._main(shlex.split(command)))
                self.assertEqual(result, expected)


@requires_subprocess()
class CommandLineSubprocessTest(unittest.TestCase):
    def test_help(self):
        rc, stdout, stderr = assert_python_ok('-m', 'mimetypes', '--help')
        self.assertIn(b'mimetypes', stdout)
        self.assertIn(b'--extension', stdout)
        self.assertIn(b'--lenient', stdout)

    def test_type_lookup(self):
        rc, stdout, stderr = assert_python_ok('-m', 'mimetypes', 'foo.pdf')
        self.assertEqual(stdout.strip(), b'type: application/pdf encoding: None')
        self.assertEqual(stderr, b'')

    def test_type_lookup_unknown(self):
        rc, stdout, stderr = assert_python_failure('-m', 'mimetypes', 'foo.unknownext12345')
        self.assertEqual(stdout.strip(), b'error: media type unknown for foo.unknownext12345')
        self.assertEqual(stderr, b'')

    def test_extension_flag(self):
        rc, stdout, stderr = assert_python_ok('-m', 'mimetypes', '-e', 'image/jpeg')
        self.assertEqual(stdout.strip(), b'.jpg')
        self.assertEqual(stderr, b'')

    def test_extension_flag_unknown(self):
        rc, stdout, stderr = assert_python_failure('-m', 'mimetypes', '-e', 'image/unknowntype12345')
        self.assertEqual(stdout.strip(), b'error: unknown type image/unknowntype12345')
        self.assertEqual(stderr, b'')

    def test_lenient_flag(self):
        rc, stdout, stderr = assert_python_ok('-m', 'mimetypes', '-e', '--lenient', 'text/xul')
        self.assertIn(b'.xul', stdout)
        self.assertEqual(stderr, b'')

    def test_multiple_inputs(self):
        rc, stdout, stderr = assert_python_ok('-m', 'mimetypes', 'foo.pdf', 'foo.png')
        self.assertIn(b'type: application/pdf encoding: None', stdout)
        self.assertIn(b'type: image/png encoding: None', stdout)
        self.assertEqual(stderr, b'')

    def test_multiple_inputs_with_error(self):
        rc, stdout, stderr = assert_python_failure(
            '-m', 'mimetypes', 'foo.pdf', 'foo.unknownext12345'
        )
        self.assertIn(b'type: application/pdf encoding: None', stdout)
        self.assertIn(b'error: media type unknown for foo.unknownext12345', stdout)
        self.assertEqual(stderr, b'')

    @force_not_colorized
    def test_unknown_flag(self):
        rc, stdout, stderr = assert_python_failure('-m', 'mimetypes', '--unknown-flag', 'foo.pdf')
        self.assertEqual(stdout, b'')
        self.assertIn(b'error: unrecognized arguments: --unknown-flag', stderr)


if __name__ == "__main__":
    unittest.main()
