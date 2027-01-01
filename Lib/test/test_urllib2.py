import unittest
from test import support
from test.support import import_helper
from test.support import os_helper
from test.support import requires_subprocess
from test.support import warnings_helper
from test import test_urllib
from unittest import mock

import os
import io
import re
import hashlib
import ftplib
import socket
import array
import sys
import tempfile
import subprocess

import urllib.request
# The proxy bypass method imported below has logic specific to the
# corresponding system but is testable on all platforms.
from urllib.request import (HTTPDefaultErrorHandler, HTTPErrorProcessor,
                            Request, OpenerDirector, HTTPBasicAuthHandler,
                            HTTPPasswordMgrWithPriorAuth,
                            _parse_proxy, _proxy_bypass_winreg_override,
                            _proxy_bypass_macosx_sysconf, _rewind_auth_retry_body,
                            AbstractDigestAuthHandler)
from urllib.parse import urlsplit
import urllib.error
import http.client


support.requires_working_socket(module=True)

skip_libssl_fips_mode = unittest.skipIf(
    support.is_libssl_fips_mode(),
    "conservative skip due to OpenSSL FIPS mode possible algorithm nerfing",
)

# XXX
# Request
# CacheFTPHandler (hard to write)
# parse_keqv_list, parse_http_list, HTTPDigestAuthHandler


class TrivialTests(unittest.TestCase):

    def test___all__(self):
        # Verify which names are exposed
        for module in 'request', 'response', 'parse', 'error', 'robotparser':
            context = {}
            exec('from urllib.%s import *' % module, context)
            del context['__builtins__']
            for k, v in context.items():
                self.assertEqual(v.__module__, 'urllib.%s' % module,
                    "%r is exposed in 'urllib.%s' but defined in %r" %
                    (k, module, v.__module__))

    @support.cpython_only
    def test_lazy_import(self):
        import_helper.ensure_lazy_imports("urllib.request", {
            "contextlib", "hashlib", "http.client", "tempfile",
            "urllib.error", "urllib.parse", "urllib.response",
        })

    def test_trivial(self):
        # A couple trivial tests

        # clear _opener global variable
        self.addCleanup(urllib.request.urlcleanup)

        self.assertRaises(ValueError, urllib.request.urlopen, 'bogus url')

        # XXX Name hacking to get this to work on Windows.
        fname = os.path.abspath(urllib.request.__file__).replace(os.sep, '/')

        if os.name == 'nt':
            file_url = "file:///%s" % fname
        else:
            file_url = "file://%s" % fname

        with urllib.request.urlopen(file_url) as f:
            f.read()

    def test_parse_http_list(self):
        tests = [
            ('a,b,c', ['a', 'b', 'c']),
            ('path"o,l"og"i"cal, example', ['path"o,l"og"i"cal', 'example']),
            ('a, b, "c", "d", "e,f", g, h',
             ['a', 'b', '"c"', '"d"', '"e,f"', 'g', 'h']),
            ('a="b\\"c", d="e\\,f", g="h\\\\i"',
             ['a="b"c"', 'd="e,f"', 'g="h\\i"'])]
        for string, list in tests:
            self.assertEqual(urllib.request.parse_http_list(string), list)

    def test_URLError_reasonstr(self):
        err = urllib.error.URLError('reason')
        self.assertIn(err.reason, str(err))
        self.assertIsNone(err.errno)
        self.assertIsNone(err.strerror)

    def test_URLError_OSError_attributes(self):
        # gh-50720: errno and strerror are copied from a wrapped OSError.
        socket_error = socket.gaierror(-2, 'Name or service not known')

        class FailingHTTPConnection(MockHTTPClass):
            def request(self, *args, **kwargs):
                raise socket_error

        h = urllib.request.AbstractHTTPHandler()
        req = Request("http://example.com/")
        req.timeout = None

        with self.assertRaises(urllib.error.URLError) as cm:
            h.do_open(FailingHTTPConnection(), req)
        err = cm.exception
        self.assertIs(err.reason, socket_error)
        self.assertEqual(err.errno, -2)
        self.assertEqual(err.strerror, 'Name or service not known')

    @unittest.skipUnless(sys.platform == "win32", "Windows-specific test")
    def test_URLError_OSError_attributes_winerror(self):
        # gh-50720: OSError(errno, strerror, filename, winerror):
        # on Windows the constructor derives errno from winerror.
        os_error = OSError(0, "The system cannot find the path specified", None, 3)

        err = urllib.error.URLError(os_error)
        self.assertEqual(err.winerror, 3)
        self.assertEqual(err.strerror, os_error.strerror)


class RequestHdrsTests(unittest.TestCase):

    def test_request_headers_dict(self):
        """
        The Request.headers dictionary is not a documented interface.  It
        should stay that way, because the complete set of headers are only
        accessible through the .get_header(), .has_header(), .header_items()
        interface.  However, .headers pre-dates those methods, and so real code
        will be using the dictionary.

        The introduction in 2.4 of those methods was a mistake for the same
        reason: code that previously saw all (urllib2 user)-provided headers in
        .headers now sees only a subset.

        """
        url = "http://example.com"
        self.assertEqual(Request(url,
                                 headers={"Spam-eggs": "blah"}
                                 ).headers["Spam-eggs"], "blah")
        self.assertEqual(Request(url,
                                 headers={"spam-EggS": "blah"}
                                 ).headers["Spam-eggs"], "blah")

    def test_request_headers_methods(self):
        """
        Note the case normalization of header names here, to
        .capitalize()-case.  This should be preserved for
        backwards-compatibility.  (In the HTTP case, normalization to
        .title()-case is done by urllib2 before sending headers to
        http.client).

        Note that e.g. r.has_header("spam-EggS") is currently False, and
        r.get_header("spam-EggS") returns None, but that could be changed in
        future.

        Method r.remove_header should remove items both from r.headers and
        r.unredirected_hdrs dictionaries
        """
        url = "http://example.com"
        req = Request(url, headers={"Spam-eggs": "blah"})
        self.assertTrue(req.has_header("Spam-eggs"))
        self.assertEqual(req.header_items(), [('Spam-eggs', 'blah')])

        req.add_header("Foo-Bar", "baz")
        self.assertEqual(sorted(req.header_items()),
                         [('Foo-bar', 'baz'), ('Spam-eggs', 'blah')])
        self.assertFalse(req.has_header("Not-there"))
        self.assertIsNone(req.get_header("Not-there"))
        self.assertEqual(req.get_header("Not-there", "default"), "default")

        req.remove_header("Spam-eggs")
        self.assertFalse(req.has_header("Spam-eggs"))

        req.add_unredirected_header("Unredirected-spam", "Eggs")
        self.assertTrue(req.has_header("Unredirected-spam"))

        req.remove_header("Unredirected-spam")
        self.assertFalse(req.has_header("Unredirected-spam"))

    def test_password_manager(self):
        mgr = urllib.request.HTTPPasswordMgr()
        add = mgr.add_password
        find_user_pass = mgr.find_user_password

        add("Some Realm", "http://example.com/", "joe", "password")
        add("Some Realm", "http://example.com/ni", "ni", "ni")
        add("Some Realm", "http://c.example.com:3128", "3", "c")
        add("Some Realm", "d.example.com", "4", "d")
        add("Some Realm", "e.example.com:3128", "5", "e")

        # For the same realm, password set the highest path is the winner.
        self.assertEqual(find_user_pass("Some Realm", "example.com"),
                         ('joe', 'password'))
        self.assertEqual(find_user_pass("Some Realm", "http://example.com/ni"),
                         ('joe', 'password'))
        self.assertEqual(find_user_pass("Some Realm", "http://example.com"),
                         ('joe', 'password'))
        self.assertEqual(find_user_pass("Some Realm", "http://example.com/"),
                         ('joe', 'password'))
        self.assertEqual(find_user_pass("Some Realm",
                                        "http://example.com/spam"),
                         ('joe', 'password'))
        self.assertEqual(find_user_pass("Some Realm",
                                        "http://example.com/spam/spam"),
                         ('joe', 'password'))

        # You can have different passwords for different paths.

        add("c", "http://example.com/foo", "foo", "ni")
        add("c", "http://example.com/bar", "bar", "nini")
        add("c", "http://example.com/foo/bar", "foobar", "nibar")

        self.assertEqual(find_user_pass("c", "http://example.com/foo"),
                         ('foo', 'ni'))
        self.assertEqual(find_user_pass("c", "http://example.com/bar"),
                         ('bar', 'nini'))
        self.assertEqual(find_user_pass("c", "http://example.com/foo/"),
                         ('foo', 'ni'))
        self.assertEqual(find_user_pass("c", "http://example.com/foo/bar"),
                         ('foo', 'ni'))
        self.assertEqual(find_user_pass("c", "http://example.com/foo/baz"),
                         ('foo', 'ni'))
        self.assertEqual(find_user_pass("c", "http://example.com/foobar"),
                         (None, None))

        add("c", "http://example.com/baz/", "baz", "ninini")

        self.assertEqual(find_user_pass("c", "http://example.com/baz"),
                         (None, None))
        self.assertEqual(find_user_pass("c", "http://example.com/baz/"),
                         ('baz', 'ninini'))
        self.assertEqual(find_user_pass("c", "http://example.com/baz/bar"),
                         ('baz', 'ninini'))

        # For the same path, newer password should be considered.

        add("b", "http://example.com/", "first", "blah")
        add("b", "http://example.com/", "second", "spam")

        self.assertEqual(find_user_pass("b", "http://example.com/"),
                         ('second', 'spam'))

        # No special relationship between a.example.com and example.com:

        add("a", "http://example.com", "1", "a")
        self.assertEqual(find_user_pass("a", "http://example.com/"),
                         ('1', 'a'))

        self.assertEqual(find_user_pass("a", "http://a.example.com/"),
                         (None, None))

        # Ports:

        self.assertEqual(find_user_pass("Some Realm", "c.example.com"),
                         (None, None))
        self.assertEqual(find_user_pass("Some Realm", "c.example.com:3128"),
                         ('3', 'c'))
        self.assertEqual(
            find_user_pass("Some Realm", "http://c.example.com:3128"),
            ('3', 'c'))
        self.assertEqual(find_user_pass("Some Realm", "d.example.com"),
                         ('4', 'd'))
        self.assertEqual(find_user_pass("Some Realm", "e.example.com:3128"),
                         ('5', 'e'))

    def test_password_manager_default_port(self):
        """
        The point to note here is that we can't guess the default port if
        there's no scheme.  This applies to both add_password and
        find_user_password.
        """
        mgr = urllib.request.HTTPPasswordMgr()
        add = mgr.add_password
        find_user_pass = mgr.find_user_password
        add("f", "http://g.example.com:80", "10", "j")
        add("g", "http://h.example.com", "11", "k")
        add("h", "i.example.com:80", "12", "l")
        add("i", "j.example.com", "13", "m")
        self.assertEqual(find_user_pass("f", "g.example.com:100"),
                         (None, None))
        self.assertEqual(find_user_pass("f", "g.example.com:80"),
                         ('10', 'j'))
        self.assertEqual(find_user_pass("f", "g.example.com"),
                         (None, None))
        self.assertEqual(find_user_pass("f", "http://g.example.com:100"),
                         (None, None))
        self.assertEqual(find_user_pass("f", "http://g.example.com:80"),
                         ('10', 'j'))
        self.assertEqual(find_user_pass("f", "http://g.example.com"),
                         ('10', 'j'))
        self.assertEqual(find_user_pass("g", "h.example.com"), ('11', 'k'))
        self.assertEqual(find_user_pass("g", "h.example.com:80"), ('11', 'k'))
        self.assertEqual(find_user_pass("g", "http://h.example.com:80"),
                         ('11', 'k'))
        self.assertEqual(find_user_pass("h", "i.example.com"), (None, None))
        self.assertEqual(find_user_pass("h", "i.example.com:80"), ('12', 'l'))
        self.assertEqual(find_user_pass("h", "http://i.example.com:80"),
                         ('12', 'l'))
        self.assertEqual(find_user_pass("i", "j.example.com"), ('13', 'm'))
        self.assertEqual(find_user_pass("i", "j.example.com:80"),
                         (None, None))
        self.assertEqual(find_user_pass("i", "http://j.example.com"),
                         ('13', 'm'))
        self.assertEqual(find_user_pass("i", "http://j.example.com:80"),
                         (None, None))

    def test_password_manager_scheme(self):
        mgr = urllib.request.HTTPPasswordMgr()
        mgr.add_password(
            "realm", "https://example.com/", "user", "password")

        self.assertEqual(
            mgr.find_user_password("realm", "https://example.com/"),
            ("user", "password"))
        self.assertEqual(
            mgr.find_user_password("realm", "http://example.com/"),
            (None, None))
        # Support an authority without a scheme.
        self.assertEqual(
            mgr.find_user_password("realm", "example.com"),
            ("user", "password"))
        # An authority without a scheme continues to match any scheme.
        mgr.add_password(
            "realm", "schemeless.example.com", "user", "password")
        for scheme in "http", "https":
            with self.subTest(scheme=scheme):
                self.assertEqual(
                    mgr.find_user_password(
                        "realm", f"{scheme}://schemeless.example.com/"),
                    ("user", "password"))

        # A network-path reference also has no scheme.
        mgr.add_password(
            "realm", "//network-path.example.com/", "user", "password")
        self.assertEqual(
            mgr.find_user_password(
                "realm", "https://network-path.example.com/"),
            ("user", "password"))

    def test_password_manager_reduced_uri(self):
        mgr = urllib.request.HTTPPasswordMgr()

        self.assertEqual(
            mgr.reduce_uri("http://example.com/path"),
            ("example.com:80", "/path"))
        self.assertTrue(
            mgr.is_suburi(
                ("example.com", "/path"),
                ("example.com", "/path/subpath")))


class MockOpener:
    addheaders = []

    def open(self, req, data=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT):
        self.req, self.data, self.timeout = req, data, timeout

    def error(self, proto, *args):
        self.proto, self.args = proto, args


class MockFile:
    def read(self, count=None):
        pass

    def readline(self, count=None):
        pass

    def close(self):
        pass


class MockHeaders(dict):
    def getheaders(self, name):
        return list(self.values())


class MockResponse(io.StringIO):
    def __init__(self, code, msg, headers, data, url=None):
        io.StringIO.__init__(self, data)
        self.code, self.msg, self.headers, self.url = code, msg, headers, url

    def info(self):
        return self.headers

    def geturl(self):
        return self.url


class MockCookieJar:
    def add_cookie_header(self, request):
        self.ach_req = request

    def extract_cookies(self, response, request):
        self.ec_req, self.ec_r = request, response


class FakeMethod:
    def __init__(self, meth_name, action, handle):
        self.meth_name = meth_name
        self.handle = handle
        self.action = action

    def __call__(self, *args):
        return self.handle(self.meth_name, self.action, *args)


class MockHTTPResponse(io.IOBase):
    def __init__(self, fp, msg, status, reason):
        self.fp = fp
        self.msg = msg
        self.status = status
        self.reason = reason
        self.code = 200

    def read(self):
        return ''

    def info(self):
        return {}

    def geturl(self):
        return self.url


class MockHTTPClass:
    def __init__(self):
        self.level = 0
        self.req_headers = []
        self.data = None
        self.raise_on_endheaders = False
        self.sock = None
        self._tunnel_headers = {}

    def __call__(self, host, timeout=socket._GLOBAL_DEFAULT_TIMEOUT):
        self.host = host
        self.timeout = timeout
        return self

    def set_debuglevel(self, level):
        self.level = level

    def set_tunnel(self, host, port=None, headers=None):
        self._tunnel_host = host
        self._tunnel_port = port
        if headers:
            self._tunnel_headers = headers
        else:
            self._tunnel_headers.clear()

    def request(self, method, url, body=None, headers=None, *,
                encode_chunked=False):
        self.method = method
        self.selector = url
        if headers is not None:
            self.req_headers += headers.items()
        self.req_headers.sort()
        if body:
            self.data = body
        self.encode_chunked = encode_chunked
        if self.raise_on_endheaders:
            raise OSError()

    def getresponse(self):
        return MockHTTPResponse(MockFile(), {}, 200, "OK")

    def close(self):
        pass


class MockHandler:
    # useful for testing handler machinery
    # see add_ordered_mock_handlers() docstring
    handler_order = 500

    def __init__(self, methods):
        self._define_methods(methods)

    def _define_methods(self, methods):
        for spec in methods:
            if len(spec) == 2:
                name, action = spec
            else:
                name, action = spec, None
            meth = FakeMethod(name, action, self.handle)
            setattr(self.__class__, name, meth)

    def handle(self, fn_name, action, *args, **kwds):
        self.parent.calls.append((self, fn_name, args, kwds))
        if action is None:
            return None
        elif action == "return self":
            return self
        elif action == "return response":
            res = MockResponse(200, "OK", {}, "")
            return res
        elif action == "return request":
            return Request("http://blah/")
        elif action.startswith("error"):
            code = action[action.rfind(" ")+1:]
            try:
                code = int(code)
            except ValueError:
                pass
            res = MockResponse(200, "OK", {}, "")
            return self.parent.error("http", args[0], res, code, "", {})
        elif action == "raise":
            raise urllib.error.URLError("blah")
        assert False

    def close(self):
        pass

    def add_parent(self, parent):
        self.parent = parent
        self.parent.calls = []

    def __lt__(self, other):
        if not hasattr(other, "handler_order"):
            # No handler_order, leave in original order.  Yuck.
            return True
        return self.handler_order < other.handler_order


def add_ordered_mock_handlers(opener, meth_spec):
    """Create MockHandlers and add them to an OpenerDirector.

    meth_spec: list of lists of tuples and strings defining methods to define
    on handlers.  eg:

    [["http_error", "ftp_open"], ["http_open"]]

    defines methods .http_error() and .ftp_open() on one handler, and
    .http_open() on another.  These methods just record their arguments and
    return None.  Using a tuple instead of a string causes the method to
    perform some action (see MockHandler.handle()), eg:

    [["http_error"], [("http_open", "return request")]]

    defines .http_error() on one handler (which simply returns None), and
    .http_open() on another handler, which returns a Request object.

    """
    handlers = []
    count = 0
    for meths in meth_spec:
        class MockHandlerSubclass(MockHandler):
            pass

        h = MockHandlerSubclass(meths)
        h.handler_order += count
        h.add_parent(opener)
        count = count + 1
        handlers.append(h)
        opener.add_handler(h)
    return handlers


def build_test_opener(*handler_instances):
    opener = OpenerDirector()
    for h in handler_instances:
        opener.add_handler(h)
    return opener


class MockHTTPHandler(urllib.request.HTTPHandler):
    # Very simple mock HTTP handler with no special behavior other than using a mock HTTP connection

    def __init__(self, debuglevel=None):
        super(MockHTTPHandler, self).__init__(debuglevel=debuglevel)
        self.httpconn = MockHTTPClass()

    def http_open(self, req):
        return self.do_open(self.httpconn, req)


class MockHTTPHandlerRedirect(urllib.request.BaseHandler):
    # useful for testing redirections and auth
    # sends supplied headers and code as first response
    # sends 200 OK as second response
    def __init__(self, code, headers):
        self.code = code
        self.headers = headers
        self.reset()

    def reset(self):
        self._count = 0
        self.requests = []

    def http_open(self, req):
        import email, copy
        self.requests.append(copy.deepcopy(req))
        if self._count == 0:
            self._count = self._count + 1
            name = http.client.responses[self.code]
            msg = email.message_from_string(self.headers)
            return self.parent.error(
                "http", req, MockFile(), self.code, name, msg)
        else:
            self.req = req
            msg = email.message_from_string("\r\n\r\n")
            return MockResponse(200, "OK", msg, "", req.get_full_url())


class MockHTTPHandlerScripted(urllib.request.BaseHandler):
    # Answers each request with the next scripted (code, headers) pair and
    # logs what was sent.  Once the script is exhausted, answers 200 OK.
    def __init__(self, script=()):
        self.script = list(script)
        self.log = []

    def http_open(self, req):
        import email
        auth = (req.get_header('Authorization')
                or req.get_header('Proxy-authorization') or '')
        nonce = re.search(r'nonce="([^"]*)"', auth)
        nc = re.search(r'\bnc=(\w+)', auth)
        self.log.append((req.full_url, req.host,
                         nonce and nonce.group(1), nc and nc.group(1)))
        if self.script:
            code, headers = self.script.pop(0)
        else:
            code, headers = 200, ''
        msg = email.message_from_string(headers + '\r\n\r\n')
        if code == 200:
            return MockResponse(200, "OK", msg, "", req.get_full_url())
        return self.parent.error("http", req, MockFile(), code,
                                 http.client.responses[code], msg)

    https_open = http_open


if hasattr(http.client, 'HTTPSConnection'):
    class MockHTTPSHandler(urllib.request.HTTPSHandler):
        # Useful for testing the Proxy-Authorization request by verifying the
        # properties of httpcon

        def __init__(self, debuglevel=None, context=None, check_hostname=None):
            super(MockHTTPSHandler, self).__init__(debuglevel, context, check_hostname)
            self.httpconn = MockHTTPClass()

        def https_open(self, req):
            return self.do_open(self.httpconn, req)


class MockHTTPTunnelClass(MockHTTPClass):
    # Stands in for a proxy that requires authentication: CONNECT fails
    # with tunnel_code until the credentials arrive in the tunnel headers
    # (tunnel_code=None: no authentication).  The origin then answers
    # through the tunnel with origin_code.
    def __init__(self, tunnel_code=407, challenge='Basic realm="proxy"',
                 origin_code=200):
        super().__init__()
        self.tunnel_code = tunnel_code
        self.challenge = challenge
        self.origin_code = origin_code
        self.tunnel_requests = []

    def challenge_headers(self):
        return http.client.parse_headers(io.BytesIO(
            b'Proxy-Authenticate: %s\r\n\r\n' % self.challenge.encode()))

    def request(self, method, url, body=None, headers=None, *,
                encode_chunked=False):
        self.tunnel_requests.append(dict(self._tunnel_headers))
        if (self.tunnel_code is not None and
                "Proxy-Authorization" not in self._tunnel_headers):
            raise http.client.ProxyTunnelError(
                self.tunnel_code, http.client.responses[self.tunnel_code],
                self.challenge_headers())
        super().request(method, url, body, headers,
                        encode_chunked=encode_chunked)

    def getresponse(self):
        response = super().getresponse()
        response.code = self.origin_code
        if self.origin_code != 200:
            response.info = self.challenge_headers
        return response


class MockHTTPHandlerCheckAuth(urllib.request.BaseHandler):
    # useful for testing auth
    # sends supplied code response
    # checks if auth header is specified in request
    def __init__(self, code):
        self.code = code
        self.has_auth_header = False

    def reset(self):
        self.has_auth_header = False

    def http_open(self, req):
        if req.has_header('Authorization'):
            self.has_auth_header = True
        name = http.client.responses[self.code]
        return MockResponse(self.code, name, MockFile(), "", req.get_full_url())


class _AuthRetrySocket:
    def __init__(self, response, sent_requests):
        self._response = io.BytesIO(response)
        self._sent_requests = sent_requests
        self._closed = False

    def sendall(self, data):
        self._sent_requests.append(data)

    def makefile(self, mode='r', buffering=None, *, encoding=None, errors=None):
        return self

    def read(self, amt=-1):
        if self._closed:
            return b""
        return self._response.read(amt)

    def readline(self, length=-1):
        if self._closed:
            return b""
        return self._response.readline(length)

    def flush(self):
        self._response.flush()

    def close(self):
        self._closed = True

def _open_with_auth_retry(auth_handler, http_handler_cls, conn_cls, url, data):
    conn_cls.sent_requests.clear()
    conn_cls._request_count = 0
    opener = OpenerDirector()
    opener.add_handler(auth_handler)
    opener.add_handler(http_handler_cls())
    opener.add_handler(HTTPErrorProcessor())
    opener.add_handler(HTTPDefaultErrorHandler())
    opener.open(Request(url, data, method="POST"))
    return conn_cls.sent_requests

def _decode_chunked_http_body(raw):
    body = raw
    result = b""
    while body:
        size_line, sep, body = body.partition(b"\r\n")
        if not sep:
            break
        size = int(size_line.split(b";", 1)[0], 16)
        if size == 0:
            break
        result += body[:size]
        body = body[size+2:]
    return result

def _group_sent_by_request(sent):
    groups = []
    current = []
    for chunk in sent:
        if chunk.startswith(b"POST ") and current:
            groups.append(current)
            current = [chunk]
        else:
            current.append(chunk)

    if current:
        groups.append(current)
    return groups

def _body_from_request_chunks(chunks):
    return _body_from_sent_http_request(b"".join(chunks))

def _body_from_sent_http_request(raw):
    _, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        return b""
    header_block = raw[:raw.index(sep)].lower()
    if b"transfer-encoding: chunked" in header_block:
        return _decode_chunked_http_body(body)
    if b"content-length: 0" in header_block:
        return b""
    return body.split(b"\r\n", 1)[0]

def _make_auth_retry_http_connection(responses):
    class AuthRetryHTTPConnection(http.client.HTTPConnection):
        sent_requests = []
        _request_count = 0

        def connect(self):
            request_index = type(self)._request_count
            type(self)._request_count += 1
            response = responses[request_index]
            self.sock = _AuthRetrySocket(response, type(self).sent_requests)

    return AuthRetryHTTPConnection

def _make_auth_retry_http_handler(responses):
    conn_cls = _make_auth_retry_http_connection(responses)

    class AuthRetryHTTPHandler(urllib.request.HTTPHandler):
        def __init__(self):
            super().__init__()
            self.httpconn = conn_cls

        def http_open(self, req):
            return self.do_open(self.httpconn, req)

    return AuthRetryHTTPHandler, conn_cls


class MockPasswordManager:
    def add_password(self, realm, uri, user, password):
        self.realm = realm
        self.url = uri
        self.user = user
        self.password = password

    def find_user_password(self, realm, authuri):
        self.target_realm = realm
        self.target_url = authuri
        return self.user, self.password


class OpenerDirectorTests(unittest.TestCase):

    def test_add_non_handler(self):
        class NonHandler(object):
            pass
        self.assertRaises(TypeError,
                          OpenerDirector().add_handler, NonHandler())

    def test_no_protocol_methods(self):
        # test the case that methods starts with handler type without the protocol
        # like open*() or _open*().
        # These methods should be ignored

        o = OpenerDirector()
        meth_spec = [
            ["open"],
            ["_open"],
            ["error"]
        ]

        add_ordered_mock_handlers(o, meth_spec)

        self.assertEqual(len(o.handle_open), 0)
        self.assertEqual(len(o.handle_error), 0)

    def test_badly_named_methods(self):
        # test work-around for three methods that accidentally follow the
        # naming conventions for handler methods
        # (*_open() / *_request() / *_response())

        # These used to call the accidentally-named methods, causing a
        # TypeError in real code; here, returning self from these mock
        # methods would either cause no exception, or AttributeError.

        from urllib.error import URLError

        o = OpenerDirector()
        meth_spec = [
            [("do_open", "return self"), ("proxy_open", "return self")],
            [("redirect_request", "return self")],
            ]
        add_ordered_mock_handlers(o, meth_spec)
        o.add_handler(urllib.request.UnknownHandler())
        for scheme in "do", "proxy", "redirect":
            self.assertRaises(URLError, o.open, scheme+"://example.com/")

    def test_handled(self):
        # handler returning non-None means no more handlers will be called
        o = OpenerDirector()
        meth_spec = [
            ["http_open", "ftp_open", "http_error_302"],
            ["ftp_open"],
            [("http_open", "return self")],
            [("http_open", "return self")],
            ]
        handlers = add_ordered_mock_handlers(o, meth_spec)

        req = Request("http://example.com/")
        r = o.open(req)
        # Second .http_open() gets called, third doesn't, since second returned
        # non-None.  Handlers without .http_open() never get any methods called
        # on them.
        # In fact, second mock handler defining .http_open() returns self
        # (instead of response), which becomes the OpenerDirector's return
        # value.
        self.assertEqual(r, handlers[2])
        calls = [(handlers[0], "http_open"), (handlers[2], "http_open")]
        for expected, got in zip(calls, o.calls):
            handler, name, args, kwds = got
            self.assertEqual((handler, name), expected)
            self.assertEqual(args, (req,))

    def test_handler_order(self):
        o = OpenerDirector()
        handlers = []
        for meths, handler_order in [([("http_open", "return self")], 500),
                                     (["http_open"], 0)]:
            class MockHandlerSubclass(MockHandler):
                pass

            h = MockHandlerSubclass(meths)
            h.handler_order = handler_order
            handlers.append(h)
            o.add_handler(h)

        o.open("http://example.com/")
        # handlers called in reverse order, thanks to their sort order
        self.assertEqual(o.calls[0][0], handlers[1])
        self.assertEqual(o.calls[1][0], handlers[0])

    def test_raise(self):
        # raising URLError stops processing of request
        o = OpenerDirector()
        meth_spec = [
            [("http_open", "raise")],
            [("http_open", "return self")],
            ]
        handlers = add_ordered_mock_handlers(o, meth_spec)

        req = Request("http://example.com/")
        self.assertRaises(urllib.error.URLError, o.open, req)
        self.assertEqual(o.calls, [(handlers[0], "http_open", (req,), {})])

    def test_http_error(self):
        # XXX http_error_default
        # http errors are a special case
        o = OpenerDirector()
        meth_spec = [
            [("http_open", "error 302")],
            [("http_error_400", "raise"), "http_open"],
            [("http_error_302", "return response"), "http_error_303",
             "http_error"],
            [("http_error_302")],
            ]
        handlers = add_ordered_mock_handlers(o, meth_spec)
        req = Request("http://example.com/")
        o.open(req)
        assert len(o.calls) == 2
        calls = [(handlers[0], "http_open", (req,)),
                 (handlers[2], "http_error_302",
                  (req, support.ALWAYS_EQ, 302, "", {}))]
        for expected, got in zip(calls, o.calls):
            handler, method_name, args = expected
            self.assertEqual((handler, method_name), got[:2])
            self.assertEqual(args, got[2])

    def test_processors(self):
        # *_request / *_response methods get called appropriately
        o = OpenerDirector()
        meth_spec = [
            [("http_request", "return request"),
             ("http_response", "return response")],
            [("http_request", "return request"),
             ("http_response", "return response")],
            ]
        handlers = add_ordered_mock_handlers(o, meth_spec)

        req = Request("http://example.com/")
        o.open(req)
        # processor methods are called on *all* handlers that define them,
        # not just the first handler that handles the request
        calls = [
            (handlers[0], "http_request"), (handlers[1], "http_request"),
            (handlers[0], "http_response"), (handlers[1], "http_response")]

        for i, (handler, name, args, kwds) in enumerate(o.calls):
            if i < 2:
                # *_request
                self.assertEqual((handler, name), calls[i])
                self.assertEqual(len(args), 1)
                self.assertIsInstance(args[0], Request)
            else:
                # *_response
                self.assertEqual((handler, name), calls[i])
                self.assertEqual(len(args), 2)
                self.assertIsInstance(args[0], Request)
                # response from opener.open is None, because there's no
                # handler that defines http_open to handle it
                if args[1] is not None:
                    self.assertIsInstance(args[1], MockResponse)


class HandlerTests(unittest.TestCase):

    def test_ftp(self):
        class MockFTPWrapper:
            def __init__(self, data):
                self.data = data

            def retrfile(self, filename, filetype):
                self.filename, self.filetype = filename, filetype
                return io.StringIO(self.data), len(self.data)

            def close(self):
                pass

        class NullFTPHandler(urllib.request.FTPHandler):
            def __init__(self, data):
                self.data = data

            def connect_ftp(self, user, passwd, host, port, dirs,
                            timeout=socket._GLOBAL_DEFAULT_TIMEOUT):
                self.user, self.passwd = user, passwd
                self.host, self.port = host, port
                self.dirs = dirs
                self.ftpwrapper = MockFTPWrapper(self.data)
                return self.ftpwrapper

        data = "rheum rhaponicum"
        h = NullFTPHandler(data)
        h.parent = MockOpener()

        for url, host, port, user, passwd, type_, dirs, filename, mimetype in [
            ("ftp://localhost/foo/bar/baz.html",
             "localhost", ftplib.FTP_PORT, "", "", "I",
             ["foo", "bar"], "baz.html", "text/html"),
            ("ftp://parrot@localhost/foo/bar/baz.html",
             "localhost", ftplib.FTP_PORT, "parrot", "", "I",
             ["foo", "bar"], "baz.html", "text/html"),
            ("ftp://%25parrot@localhost/foo/bar/baz.html",
             "localhost", ftplib.FTP_PORT, "%parrot", "", "I",
             ["foo", "bar"], "baz.html", "text/html"),
            ("ftp://%2542parrot@localhost/foo/bar/baz.html",
             "localhost", ftplib.FTP_PORT, "%42parrot", "", "I",
             ["foo", "bar"], "baz.html", "text/html"),
            ("ftp://localhost:80/foo/bar/",
             "localhost", 80, "", "", "D",
             ["foo", "bar"], "", None),
            ("ftp://localhost/baz.gif;type=a",
             "localhost", ftplib.FTP_PORT, "", "", "A",
             [], "baz.gif", "image/gif"),
            ]:
            req = Request(url)
            req.timeout = None
            r = h.ftp_open(req)
            # ftp authentication not yet implemented by FTPHandler
            self.assertEqual(h.user, user)
            self.assertEqual(h.passwd, passwd)
            self.assertEqual(h.host, socket.gethostbyname(host))
            self.assertEqual(h.port, port)
            self.assertEqual(h.dirs, dirs)
            self.assertEqual(h.ftpwrapper.filename, filename)
            self.assertEqual(h.ftpwrapper.filetype, type_)
            headers = r.info()
            self.assertEqual(headers.get("Content-type"), mimetype)
            self.assertEqual(int(headers["Content-length"]), len(data))
            r.close()

    @support.requires_resource("network")
    def test_ftp_error(self):
        class ErrorFTPHandler(urllib.request.FTPHandler):
            def __init__(self, exception):
                self._exception = exception

            def connect_ftp(self, user, passwd, host, port, dirs,
                            timeout=socket._GLOBAL_DEFAULT_TIMEOUT):
                raise self._exception

        exception = ftplib.error_perm(
            "500 OOPS: cannot change directory:/nonexistent")
        h = ErrorFTPHandler(exception)
        urlopen = urllib.request.build_opener(h).open
        try:
            urlopen("ftp://www.pythontest.net/")
        except urllib.error.URLError as raised:
            self.assertEqual(raised.reason,
                             f"ftp error: {exception.args[0]}")
        else:
            self.fail("Did not raise ftplib exception")

    def test_file(self):
        import email.utils
        h = urllib.request.FileHandler()
        o = h.parent = MockOpener()

        TESTFN = os_helper.TESTFN
        towrite = b"hello, world\n"
        canonurl = urllib.request.pathname2url(os.path.abspath(TESTFN), add_scheme=True)
        parsed = urlsplit(canonurl)
        if parsed.netloc:
            raise unittest.SkipTest("non-local working directory")
        urls = [
            canonurl,
            parsed._replace(netloc='localhost').geturl(),
            parsed._replace(netloc=socket.gethostbyname('localhost')).geturl(),
            ]
        try:
            localaddr = socket.gethostbyname(socket.gethostname())
        except socket.gaierror:
            localaddr = ''
        if localaddr:
            urls.append(parsed._replace(netloc=localaddr).geturl())

        for url in urls:
            f = open(TESTFN, "wb")
            try:
                try:
                    f.write(towrite)
                finally:
                    f.close()

                r = h.file_open(Request(url))
                try:
                    data = r.read()
                    headers = r.info()
                    respurl = r.geturl()
                finally:
                    r.close()
                stats = os.stat(TESTFN)
                modified = email.utils.formatdate(stats.st_mtime, usegmt=True)
            finally:
                os.remove(TESTFN)
            self.assertEqual(data, towrite)
            self.assertEqual(headers["Content-type"], "text/plain")
            self.assertEqual(headers["Content-length"], "13")
            self.assertEqual(headers["Last-modified"], modified)
            self.assertEqual(respurl, canonurl)

        with open(TESTFN, "wb") as f:
            f.write(towrite)
        self.addCleanup(os.remove, TESTFN)
        for url in [
            parsed._replace(netloc='localhost:80').geturl(),
            "file:///file_does_not_exist.txt",
            "file://not-a-local-host.com//dir/file.txt",
            parsed._replace(
                netloc=socket.gethostbyname('localhost') + ':80').geturl(),
            parsed._replace(netloc='somerandomhost.ontheinternet.com').geturl(),
            ]:
            self.assertRaises(urllib.error.URLError, h.file_open, Request(url))

        h = urllib.request.FileHandler()
        o = h.parent = MockOpener()
        # XXXX why does // mean ftp (and /// mean not ftp!), and where
        #  is file: scheme specified?  I think this is really a bug, and
        #  what was intended was to distinguish between URLs like:
        # file:/blah.txt (a file)
        # file://localhost/blah.txt (a file)
        # file:///blah.txt (a file)
        # file://ftp.example.com/blah.txt (an ftp URL)
        for url, ftp in [
            ("file://ftp.example.com//foo.txt", False),
            ("file://ftp.example.com///foo.txt", False),
            ("file://ftp.example.com/foo.txt", False),
            ("file://somehost//foo/something.txt", False),
            ("file://localhost//foo/something.txt", False),
            ]:
            req = Request(url)
            try:
                h.file_open(req)
            except urllib.error.URLError:
                self.assertFalse(ftp)
            else:
                self.assertIs(o.req, req)
                self.assertEqual(req.type, "ftp")
            self.assertEqual(req.type == "ftp", ftp)

    def test_http(self):

        h = urllib.request.AbstractHTTPHandler()
        o = h.parent = MockOpener()

        url = "http://example.com/"
        for method, data in [("GET", None), ("POST", b"blah")]:
            req = Request(url, data, {"Foo": "bar"})
            req.timeout = None
            req.add_unredirected_header("Spam", "eggs")
            http = MockHTTPClass()
            r = h.do_open(http, req)

            # result attributes
            r.read; r.readline  # wrapped MockFile methods
            r.info; r.geturl  # addinfourl methods
            r.code, r.msg == 200, "OK"  # added from MockHTTPClass.getreply()
            hdrs = r.info()
            hdrs.get; hdrs.__contains__  # r.info() gives dict from .getreply()
            self.assertEqual(r.geturl(), url)

            self.assertEqual(http.host, "example.com")
            self.assertEqual(http.level, 0)
            self.assertEqual(http.method, method)
            self.assertEqual(http.selector, "/")
            self.assertEqual(http.req_headers,
                             [("Connection", "close"),
                              ("Foo", "bar"), ("Spam", "eggs")])
            self.assertEqual(http.data, data)

        # check OSError converted to URLError
        http.raise_on_endheaders = True
        self.assertRaises(urllib.error.URLError, h.do_open, http, req)

        # Check for TypeError on POST data which is str.
        req = Request("http://example.com/","badpost")
        self.assertRaises(TypeError, h.do_request_, req)

        # check adding of standard headers
        o.addheaders = [("Spam", "eggs")]
        for data in b"", None:  # POST, GET
            req = Request("http://example.com/", data)
            r = MockResponse(200, "OK", {}, "")
            newreq = h.do_request_(req)
            if data is None:  # GET
                self.assertNotIn("Content-length", req.unredirected_hdrs)
                self.assertNotIn("Content-type", req.unredirected_hdrs)
            else:  # POST
                self.assertEqual(req.unredirected_hdrs["Content-length"], "0")
                self.assertEqual(req.unredirected_hdrs["Content-type"],
                             "application/x-www-form-urlencoded")
            # XXX the details of Host could be better tested
            self.assertEqual(req.unredirected_hdrs["Host"], "example.com")
            self.assertEqual(req.unredirected_hdrs["Spam"], "eggs")

            # don't clobber existing headers
            req.add_unredirected_header("Content-length", "foo")
            req.add_unredirected_header("Content-type", "bar")
            req.add_unredirected_header("Host", "baz")
            req.add_unredirected_header("Spam", "foo")
            newreq = h.do_request_(req)
            self.assertEqual(req.unredirected_hdrs["Content-length"], "foo")
            self.assertEqual(req.unredirected_hdrs["Content-type"], "bar")
            self.assertEqual(req.unredirected_hdrs["Host"], "baz")
            self.assertEqual(req.unredirected_hdrs["Spam"], "foo")

    def test_http_header_priority(self):
        # gh-47005: regular headers set via add_header() must override
        # unredirected headers with the same name in do_open(), consistent
        # with get_header() and header_items().
        cases = [
            ("Content-Type", "application/json", "application/x-www-form-urlencoded"),
            ("Content-Length", "99", "0"),
            ("Host", "override.example.com", "internal.example.com"),
            ("Authorization", "Bearer user-token", "Basic stale="),
            ("Cookie", "a=1", "b=2"),
            ("User-Agent", "MyApp/1.0", "Python-urllib/test"),
        ]
        h = urllib.request.AbstractHTTPHandler()
        h.parent = MockOpener()

        for key, regular, unredirected in cases:
            req = Request("http://example.com/", headers={key: regular})
            req.timeout = None
            req.add_unredirected_header(key, unredirected)

            http = MockHTTPClass()
            h.do_open(http, req)

            sent_headers = dict(http.req_headers)
            self.assertEqual(sent_headers[key], regular)
            # key is capitalized by add_header() and add_unredirected_header() calls
            self.assertEqual(req.get_header(key.capitalize()), regular)
            self.assertEqual(dict(req.header_items())[key.capitalize()], regular)

    def test_http_body_file(self):
        # A regular file - chunked encoding is used unless Content Length is
        # already set.

        h = urllib.request.AbstractHTTPHandler()
        o = h.parent = MockOpener()

        file_obj = tempfile.NamedTemporaryFile(mode='w+b', delete=False)
        file_path = file_obj.name
        file_obj.close()
        self.addCleanup(os.unlink, file_path)

        with open(file_path, "rb") as f:
            req = Request("http://example.com/", f, {})
            newreq = h.do_request_(req)
            te = newreq.get_header('Transfer-encoding')
            self.assertEqual(te, "chunked")
            self.assertFalse(newreq.has_header('Content-length'))

        with open(file_path, "rb") as f:
            req = Request("http://example.com/", f, {"Content-Length": 30})
            newreq = h.do_request_(req)
            self.assertEqual(int(newreq.get_header('Content-length')), 30)
            self.assertFalse(newreq.has_header("Transfer-encoding"))

    def test_http_body_fileobj(self):
        # A file object - chunked encoding is used
        # unless Content Length is already set.
        # (Note that there are some subtle differences to a regular
        # file, that is why we are testing both cases.)

        h = urllib.request.AbstractHTTPHandler()
        o = h.parent = MockOpener()
        file_obj = io.BytesIO()

        req = Request("http://example.com/", file_obj, {})
        newreq = h.do_request_(req)
        self.assertEqual(newreq.get_header('Transfer-encoding'), 'chunked')
        self.assertFalse(newreq.has_header('Content-length'))

        headers = {"Content-Length": 30}
        req = Request("http://example.com/", file_obj, headers)
        newreq = h.do_request_(req)
        self.assertEqual(int(newreq.get_header('Content-length')), 30)
        self.assertFalse(newreq.has_header("Transfer-encoding"))

        file_obj.close()

    @requires_subprocess()
    def test_http_body_pipe(self):
        # A file reading from a pipe.
        # A pipe cannot be seek'ed.  There is no way to determine the
        # content length up front.  Thus, do_request_() should fall
        # back to Transfer-encoding chunked.

        h = urllib.request.AbstractHTTPHandler()
        o = h.parent = MockOpener()

        cmd = [sys.executable, "-c", r"pass"]
        for headers in {}, {"Content-Length": 30}:
            with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
                req = Request("http://example.com/", proc.stdout, headers)
                newreq = h.do_request_(req)
                if not headers:
                    self.assertEqual(newreq.get_header('Content-length'), None)
                    self.assertEqual(newreq.get_header('Transfer-encoding'),
                                     'chunked')
                else:
                    self.assertEqual(int(newreq.get_header('Content-length')),
                                     30)

    def test_http_body_iterable(self):
        # Generic iterable.  There is no way to determine the content
        # length up front.  Fall back to Transfer-encoding chunked.

        h = urllib.request.AbstractHTTPHandler()
        o = h.parent = MockOpener()

        def iterable_body():
            yield b"one"

        for headers in {}, {"Content-Length": 11}:
            req = Request("http://example.com/", iterable_body(), headers)
            newreq = h.do_request_(req)
            if not headers:
                self.assertEqual(newreq.get_header('Content-length'), None)
                self.assertEqual(newreq.get_header('Transfer-encoding'),
                                 'chunked')
            else:
                self.assertEqual(int(newreq.get_header('Content-length')), 11)

    def test_http_body_empty_seq(self):
        # Zero-length iterable body should be treated like any other iterable
        h = urllib.request.AbstractHTTPHandler()
        h.parent = MockOpener()
        req = h.do_request_(Request("http://example.com/", ()))
        self.assertEqual(req.get_header("Transfer-encoding"), "chunked")
        self.assertFalse(req.has_header("Content-length"))

    def test_http_body_array(self):
        # array.array Iterable - Content Length is calculated

        h = urllib.request.AbstractHTTPHandler()
        o = h.parent = MockOpener()

        iterable_array = array.array("I",[1,2,3,4])

        for headers in {}, {"Content-Length": 16}:
            req = Request("http://example.com/", iterable_array, headers)
            newreq = h.do_request_(req)
            self.assertEqual(int(newreq.get_header('Content-length')),16)

    def test_http_handler_global_debuglevel(self):
        with mock.patch.object(http.client.HTTPConnection, 'debuglevel', 6):
            o = OpenerDirector()
            h = MockHTTPHandler()
            o.add_handler(h)
            o.open("http://www.example.com")
            self.assertEqual(h._debuglevel, 6)

    def test_http_handler_local_debuglevel(self):
        o = OpenerDirector()
        h = MockHTTPHandler(debuglevel=5)
        o.add_handler(h)
        o.open("http://www.example.com")
        self.assertEqual(h._debuglevel, 5)

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    def test_https_handler_global_debuglevel(self):
        with mock.patch.object(http.client.HTTPSConnection, 'debuglevel', 7):
            o = OpenerDirector()
            h = MockHTTPSHandler()
            o.add_handler(h)
            o.open("https://www.example.com")
            self.assertEqual(h._debuglevel, 7)

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    def test_https_handler_local_debuglevel(self):
        o = OpenerDirector()
        h = MockHTTPSHandler(debuglevel=4)
        o.add_handler(h)
        o.open("https://www.example.com")
        self.assertEqual(h._debuglevel, 4)

    def test_http_doubleslash(self):
        # Checks the presence of any unnecessary double slash in url does not
        # break anything. Previously, a double slash directly after the host
        # could cause incorrect parsing.
        h = urllib.request.AbstractHTTPHandler()
        h.parent = MockOpener()

        data = b""
        ds_urls = [
            "http://example.com/foo/bar/baz.html",
            "http://example.com//foo/bar/baz.html",
            "http://example.com/foo//bar/baz.html",
            "http://example.com/foo/bar//baz.html"
            ]

        for ds_url in ds_urls:
            ds_req = Request(ds_url, data)

            # Check whether host is determined correctly if there is no proxy
            np_ds_req = h.do_request_(ds_req)
            self.assertEqual(np_ds_req.unredirected_hdrs["Host"], "example.com")

            # Check whether host is determined correctly if there is a proxy
            ds_req.set_proxy("someproxy:3128", None)
            p_ds_req = h.do_request_(ds_req)
            self.assertEqual(p_ds_req.unredirected_hdrs["Host"], "example.com")

    def test_full_url_setter(self):
        # Checks to ensure that components are set correctly after setting the
        # full_url of a Request object

        urls = [
            'http://example.com?foo=bar#baz',
            'http://example.com?foo=bar&spam=eggs#bash',
            'http://example.com',
        ]

        # testing a reusable request instance, but the url parameter is
        # required, so just use a dummy one to instantiate
        r = Request('http://example.com')
        for url in urls:
            r.full_url = url
            parsed = urlsplit(url)

            self.assertEqual(r.get_full_url(), url)
            # full_url setter uses splittag to split into components.
            # splittag sets the fragment as None while urlparse sets it to ''
            self.assertEqual(r.fragment or '', parsed.fragment)
            self.assertEqual(urlsplit(r.get_full_url()).query, parsed.query)

    def test_full_url_deleter(self):
        r = Request('http://www.example.com')
        del r.full_url
        self.assertIsNone(r.full_url)
        self.assertIsNone(r.fragment)
        self.assertEqual(r.selector, '')

    def test_fixpath_in_weirdurls(self):
        # Issue4493: urllib2 to supply '/' when to urls where path does not
        # start with'/'

        h = urllib.request.AbstractHTTPHandler()
        h.parent = MockOpener()

        weird_url = 'http://www.python.org?getspam'
        req = Request(weird_url)
        newreq = h.do_request_(req)
        self.assertEqual(newreq.host, 'www.python.org')
        self.assertEqual(newreq.selector, '/?getspam')

        url_without_path = 'http://www.python.org'
        req = Request(url_without_path)
        newreq = h.do_request_(req)
        self.assertEqual(newreq.host, 'www.python.org')
        self.assertEqual(newreq.selector, '')

    def test_errors(self):
        h = urllib.request.HTTPErrorProcessor()
        o = h.parent = MockOpener()

        url = "http://example.com/"
        req = Request(url)
        # all 2xx are passed through
        r = MockResponse(200, "OK", {}, "", url)
        newr = h.http_response(req, r)
        self.assertIs(r, newr)
        self.assertNotHasAttr(o, "proto")  # o.error not called
        r = MockResponse(202, "Accepted", {}, "", url)
        newr = h.http_response(req, r)
        self.assertIs(r, newr)
        self.assertNotHasAttr(o, "proto")  # o.error not called
        r = MockResponse(206, "Partial content", {}, "", url)
        newr = h.http_response(req, r)
        self.assertIs(r, newr)
        self.assertNotHasAttr(o, "proto")  # o.error not called
        # anything else calls o.error (and MockOpener returns None, here)
        r = MockResponse(502, "Bad gateway", {}, "", url)
        self.assertIsNone(h.http_response(req, r))
        self.assertEqual(o.proto, "http")  # o.error called
        self.assertEqual(o.args, (req, r, 502, "Bad gateway", {}))

    def test_cookies(self):
        cj = MockCookieJar()
        h = urllib.request.HTTPCookieProcessor(cj)
        h.parent = MockOpener()

        req = Request("http://example.com/")
        r = MockResponse(200, "OK", {}, "")
        newreq = h.http_request(req)
        self.assertIs(cj.ach_req, req)
        self.assertIs(cj.ach_req, newreq)
        self.assertEqual(req.origin_req_host, "example.com")
        self.assertFalse(req.unverifiable)
        newr = h.http_response(req, r)
        self.assertIs(cj.ec_req, req)
        self.assertIs(cj.ec_r, r)
        self.assertIs(r, newr)

    def test_redirect(self):
        from_url = "http://example.com/a.html"
        to_url = "http://example.com/b.html"
        h = urllib.request.HTTPRedirectHandler()
        o = h.parent = MockOpener()

        # ordinary redirect behaviour
        for code in 301, 302, 303, 307, 308:
            for data in None, "blah\nblah\n":
                method = getattr(h, "http_error_%s" % code)
                req = Request(from_url, data)
                req.timeout = socket._GLOBAL_DEFAULT_TIMEOUT
                req.add_header("Nonsense", "viking=withhold")
                if data is not None:
                    req.add_header("Content-Length", str(len(data)))
                req.add_unredirected_header("Spam", "spam")
                try:
                    method(req, MockFile(), code, "Blah",
                           MockHeaders({"location": to_url}))
                except urllib.error.HTTPError as err:
                    # 307 and 308 in response to POST require user OK
                    self.assertIn(code, (307, 308))
                    self.assertIsNotNone(data)
                    err.close()
                self.assertEqual(o.req.get_full_url(), to_url)
                try:
                    self.assertEqual(o.req.get_method(), "GET")
                except AttributeError:
                    self.assertFalse(o.req.data)

                # now it's a GET, there should not be headers regarding content
                # (possibly dragged from before being a POST)
                headers = [x.lower() for x in o.req.headers]
                self.assertNotIn("content-length", headers)
                self.assertNotIn("content-type", headers)

                self.assertEqual(o.req.headers["Nonsense"],
                                 "viking=withhold")
                self.assertNotIn("Spam", o.req.headers)
                self.assertNotIn("Spam", o.req.unredirected_hdrs)

        # loop detection
        req = Request(from_url)
        req.timeout = socket._GLOBAL_DEFAULT_TIMEOUT

        def redirect(h, req, url=to_url):
            h.http_error_302(req, MockFile(), 302, "Blah",
                             MockHeaders({"location": url}))
        # Note that the *original* request shares the same record of
        # redirections with the sub-requests caused by the redirections.

        # detect infinite loop redirect of a URL to itself
        req = Request(from_url, origin_req_host="example.com")
        count = 0
        req.timeout = socket._GLOBAL_DEFAULT_TIMEOUT
        try:
            while 1:
                redirect(h, req, "http://example.com/")
                count = count + 1
        except urllib.error.HTTPError as err:
            # don't stop until max_repeats, because cookies may introduce state
            self.assertEqual(count, urllib.request.HTTPRedirectHandler.max_repeats)
            err.close()

        # detect endless non-repeating chain of redirects
        req = Request(from_url, origin_req_host="example.com")
        count = 0
        req.timeout = socket._GLOBAL_DEFAULT_TIMEOUT
        try:
            while 1:
                redirect(h, req, "http://example.com/%d" % count)
                count = count + 1
        except urllib.error.HTTPError as err:
            self.assertEqual(count,
                             urllib.request.HTTPRedirectHandler.max_redirections)
            err.close()

    def test_invalid_redirect(self):
        from_url = "http://example.com/a.html"
        valid_schemes = ['http','https','ftp']
        invalid_schemes = ['file','imap','ldap']
        schemeless_url = "example.com/b.html"
        h = urllib.request.HTTPRedirectHandler()
        o = h.parent = MockOpener()
        req = Request(from_url)
        req.timeout = socket._GLOBAL_DEFAULT_TIMEOUT

        for scheme in invalid_schemes:
            invalid_url = scheme + '://' + schemeless_url
            with self.assertRaises(urllib.error.HTTPError) as cm:
                h.http_error_302(
                    req, MockFile(), 302, "Security Loophole",
                    MockHeaders({"location": invalid_url}))
            cm.exception.close()

        for scheme in valid_schemes:
            valid_url = scheme + '://' + schemeless_url
            h.http_error_302(req, MockFile(), 302, "That's fine",
                MockHeaders({"location": valid_url}))
            self.assertEqual(o.req.get_full_url(), valid_url)

    def test_relative_redirect(self):
        from_url = "http://example.com/a.html"
        relative_url = "/b.html"
        h = urllib.request.HTTPRedirectHandler()
        o = h.parent = MockOpener()
        req = Request(from_url)
        req.timeout = socket._GLOBAL_DEFAULT_TIMEOUT

        valid_url = urllib.parse.urljoin(from_url,relative_url)
        h.http_error_302(req, MockFile(), 302, "That's fine",
            MockHeaders({"location": valid_url}))
        self.assertEqual(o.req.get_full_url(), valid_url)

    def test_cookie_redirect(self):
        # cookies shouldn't leak into redirected requests
        from http.cookiejar import CookieJar
        from test.test_http_cookiejar import interact_netscape

        cj = CookieJar()
        interact_netscape(cj, "http://www.example.com/", "spam=eggs")
        hh = MockHTTPHandlerRedirect(302, "Location: http://www.cracker.com/\r\n\r\n")
        hdeh = urllib.request.HTTPDefaultErrorHandler()
        hrh = urllib.request.HTTPRedirectHandler()
        cp = urllib.request.HTTPCookieProcessor(cj)
        o = build_test_opener(hh, hdeh, hrh, cp)
        o.open("http://www.example.com/")
        self.assertFalse(hh.req.has_header("Cookie"))

    def test_redirect_fragment(self):
        redirected_url = 'http://www.example.com/index.html#OK\r\n\r\n'
        hh = MockHTTPHandlerRedirect(302, 'Location: ' + redirected_url)
        hdeh = urllib.request.HTTPDefaultErrorHandler()
        hrh = urllib.request.HTTPRedirectHandler()
        o = build_test_opener(hh, hdeh, hrh)
        fp = o.open('http://www.example.com')
        self.assertEqual(fp.geturl(), redirected_url.strip())

    def unset_proxy_env(self):
        # Keep the test independent from proxy-related environment settings.
        env = self.enterContext(os_helper.EnvironmentVarGuard())
        env.unset("http_proxy", "https_proxy", "all_proxy", "no_proxy",
                  "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")

    def test_redirect_no_path(self):
        # Issue 14132: Relative redirect strips original path
        self.unset_proxy_env()

        # clear _opener global variable
        self.addCleanup(urllib.request.urlcleanup)

        real_class = http.client.HTTPConnection
        response1 = b"HTTP/1.1 302 Found\r\nLocation: ?query\r\n\r\n"
        http.client.HTTPConnection = test_urllib.fakehttp(response1)
        self.addCleanup(setattr, http.client, "HTTPConnection", real_class)
        urls = iter(("/path", "/path?query"))
        def request(conn, method, url, *pos, **kw):
            self.assertEqual(url, next(urls))
            real_class.request(conn, method, url, *pos, **kw)
            # Change response for subsequent connection
            conn.__class__.fakedata = b"HTTP/1.1 200 OK\r\n\r\nHello!"
        http.client.HTTPConnection.request = request
        fp = urllib.request.urlopen("http://python.org/path")
        self.assertEqual(fp.geturl(), "http://python.org/path?query")

    def test_redirect_encoding(self):
        # Some characters in the redirect target may need special handling,
        # but most ASCII characters should be treated as already encoded
        class Handler(urllib.request.HTTPHandler):
            def http_open(self, req):
                result = self.do_open(self.connection, req)
                self.last_buf = self.connection.buf
                # Set up a normal response for the next request
                self.connection = test_urllib.fakehttp(
                    b'HTTP/1.1 200 OK\r\n'
                    b'Content-Length: 3\r\n'
                    b'\r\n'
                    b'123'
                )
                return result
        self.unset_proxy_env()
        handler = Handler()
        opener = urllib.request.build_opener(handler)
        tests = (
            (b'/p\xC3\xA5-dansk/', b'/p%C3%A5-dansk/'),
            (b'/spaced%20path/', b'/spaced%20path/'),
            (b'/spaced path/', b'/spaced%20path/'),
            (b'/?p\xC3\xA5-dansk', b'/?p%C3%A5-dansk'),
        )
        for [location, result] in tests:
            with self.subTest(repr(location)):
                handler.connection = test_urllib.fakehttp(
                    b'HTTP/1.1 302 Redirect\r\n'
                    b'Location: ' + location + b'\r\n'
                    b'\r\n'
                )
                response = opener.open('http://example.com/')
                expected = b'GET ' + result + b' '
                request = handler.last_buf
                self.assertStartsWith(request, expected)

    def test_redirect_head_request(self):
        from_url = "http://example.com/a.html"
        to_url = "http://example.com/b.html"
        h = urllib.request.HTTPRedirectHandler()
        req = Request(from_url, method="HEAD")
        fp = MockFile()
        new_req = h.redirect_request(req, fp, 302, "Found", {}, to_url)
        self.assertEqual(new_req.get_method(), "HEAD")

    def test_proxy(self):
        u = "proxy.example.com:3128"
        for d in dict(http=u), dict(HTTP=u):
            o = OpenerDirector()
            ph = urllib.request.ProxyHandler(d)
            o.add_handler(ph)
            meth_spec = [
                [("http_open", "return response")]
                ]
            handlers = add_ordered_mock_handlers(o, meth_spec)

            req = Request("http://acme.example.com/")
            self.assertEqual(req.host, "acme.example.com")
            o.open(req)
            self.assertEqual(req.host, u)
            self.assertEqual([(handlers[0], "http_open")],
                             [tup[0:2] for tup in o.calls])

    def test_proxy_no_proxy(self):
        env = self.enterContext(os_helper.EnvironmentVarGuard())
        env['no_proxy'] = 'python.org'
        o = OpenerDirector()
        ph = urllib.request.ProxyHandler(dict(http="proxy.example.com"))
        o.add_handler(ph)
        req = Request("http://www.perl.org/")
        self.assertEqual(req.host, "www.perl.org")
        o.open(req)
        self.assertEqual(req.host, "proxy.example.com")
        req = Request("http://www.python.org")
        self.assertEqual(req.host, "www.python.org")
        o.open(req)
        self.assertEqual(req.host, "www.python.org")

    def test_proxy_no_proxy_all(self):
        env = self.enterContext(os_helper.EnvironmentVarGuard())
        env['no_proxy'] = '*'
        o = OpenerDirector()
        ph = urllib.request.ProxyHandler(dict(http="proxy.example.com"))
        o.add_handler(ph)
        req = Request("http://www.python.org")
        self.assertEqual(req.host, "www.python.org")
        o.open(req)
        self.assertEqual(req.host, "www.python.org")

    def test_proxy_https(self):
        o = OpenerDirector()
        ph = urllib.request.ProxyHandler(dict(https="proxy.example.com:3128"))
        o.add_handler(ph)
        meth_spec = [
            [("https_open", "return response")]
        ]
        handlers = add_ordered_mock_handlers(o, meth_spec)

        req = Request("https://www.example.com/")
        self.assertEqual(req.host, "www.example.com")
        o.open(req)
        self.assertEqual(req.host, "proxy.example.com:3128")
        self.assertEqual([(handlers[0], "https_open")],
                         [tup[0:2] for tup in o.calls])

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    def test_proxy_https_proxy_authorization(self):
        o = OpenerDirector()
        ph = urllib.request.ProxyHandler(dict(https='proxy.example.com:3128'))
        o.add_handler(ph)
        https_handler = MockHTTPSHandler()
        o.add_handler(https_handler)
        req = Request("https://www.example.com/")
        req.add_header("Proxy-Authorization", "FooBar")
        req.add_header("User-Agent", "Grail")
        self.assertEqual(req.host, "www.example.com")
        self.assertIsNone(req._tunnel_host)
        o.open(req)
        # Verify Proxy-Authorization gets tunneled to request.
        # httpsconn req_headers do not have the Proxy-Authorization header but
        # the req will have.
        self.assertNotIn(("Proxy-Authorization", "FooBar"),
                         https_handler.httpconn.req_headers)
        self.assertIn(("User-Agent", "Grail"),
                      https_handler.httpconn.req_headers)
        self.assertIsNotNone(req._tunnel_host)
        self.assertEqual(req.host, "proxy.example.com:3128")
        self.assertEqual(req.get_header("Proxy-authorization"), "FooBar")

    def _open_through_tunnel(self, httpconn, password_mgr,
                             auth_handler=urllib.request.ProxyBasicAuthHandler,
                             url="https://www.example.com/path"):
        https_handler = MockHTTPSHandler()
        https_handler.httpconn = httpconn
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(dict(https="proxy.example.com:3128")),
            auth_handler(password_mgr),
            https_handler)
        return opener.open(url)

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    def test_proxy_https_basic_auth_handler(self):
        # gh-51540: a 407 from the proxy to CONNECT is passed to
        # ProxyBasicAuthHandler, which retries with credentials
        password_mgr = urllib.request.HTTPPasswordMgr()
        password_mgr.add_password("proxy", "proxy.example.com:3128",
                                  "user", "pass")
        httpconn = MockHTTPTunnelClass()
        response = self._open_through_tunnel(httpconn, password_mgr)
        self.assertEqual(response.code, 200)

        self.assertEqual(len(httpconn.tunnel_requests), 2)
        self.assertNotIn("Proxy-Authorization", httpconn.tunnel_requests[0])
        self.assertEqual(httpconn.tunnel_requests[1]["Proxy-Authorization"],
                         "Basic dXNlcjpwYXNz")
        # The credentials go to the proxy only, not to the origin.
        self.assertEqual(httpconn._tunnel_host, "www.example.com")
        self.assertEqual(httpconn.selector, "/path")
        self.assertNotIn("Proxy-Authorization",
                         dict(httpconn.req_headers))

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    @skip_libssl_fips_mode  # Uses MD5 algorithm in challenge
    def test_proxy_https_digest_auth_handler(self):
        # gh-51540: a 407 from the proxy to CONNECT is passed to
        # ProxyDigestAuthHandler, which retries with credentials
        password_mgr = urllib.request.HTTPPasswordMgr()
        password_mgr.add_password("proxy", "proxy.example.com:3128",
                                  "user", "pass")
        httpconn = MockHTTPTunnelClass(
            challenge='Digest realm="proxy", nonce="abcdef0123456789", '
                      'qop="auth"')
        response = self._open_through_tunnel(
            httpconn, password_mgr, urllib.request.ProxyDigestAuthHandler)
        self.assertEqual(response.code, 200)

        self.assertEqual(len(httpconn.tunnel_requests), 2)
        self.assertNotIn("Proxy-Authorization", httpconn.tunnel_requests[0])
        self.assertStartsWith(
            httpconn.tunnel_requests[1]["Proxy-Authorization"],
            'Digest username="user", realm="proxy", ')
        self.assertEqual(httpconn.selector, "/path")
        self.assertNotIn("Proxy-Authorization",
                         dict(httpconn.req_headers))

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    @skip_libssl_fips_mode  # Uses MD5 algorithm in challenge
    def test_proxy_https_digest_auth_connect(self):
        # Through an https tunnel, the digest covers the CONNECT request
        # (method CONNECT, request-target host:port), not the request
        # later sent to the origin
        def md5(text):
            return hashlib.md5(text.encode("ascii")).hexdigest()

        nonce = "abcdef0123456789"
        for url, target in [
            ("https://www.example.com/path", "www.example.com:443"),
            ("https://www.example.com:8443/path", "www.example.com:8443"),
        ]:
            with self.subTest(url=url):
                password_mgr = urllib.request.HTTPPasswordMgr()
                password_mgr.add_password("proxy", "proxy.example.com:3128",
                                          "user", "pass")
                httpconn = MockHTTPTunnelClass(
                    challenge='Digest realm="proxy", nonce="%s"' % nonce)
                self._open_through_tunnel(
                    httpconn, password_mgr,
                    urllib.request.ProxyDigestAuthHandler, url)

                expected = md5("%s:%s:%s" % (md5("user:proxy:pass"), nonce,
                                             md5("CONNECT:" + target)))
                auth = httpconn.tunnel_requests[1]["Proxy-Authorization"]
                self.assertIn('uri="%s"' % target, auth)
                self.assertIn('response="%s"' % expected, auth)
                self.assertEqual(httpconn.selector, "/path")

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    @skip_libssl_fips_mode  # Uses MD5 algorithm in challenge
    def test_proxy_https_digest_auth_reuse(self):
        # gh-52000: the second CONNECT carries the credentials up front,
        # with the same nonce and the next nonce count; the origin request
        # never sees them.
        password_mgr = urllib.request.HTTPPasswordMgr()
        password_mgr.add_password("proxy", "proxy.example.com:3128",
                                  "user", "pass")
        httpconn = MockHTTPTunnelClass(
            challenge='Digest realm="proxy", nonce="abc", qop="auth"')
        https_handler = MockHTTPSHandler()
        https_handler.httpconn = httpconn
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(dict(https="proxy.example.com:3128")),
            urllib.request.ProxyDigestAuthHandler(password_mgr),
            https_handler)
        opener.open("https://www.example.com/one").close()
        opener.open("https://other.example.com/two").close()

        tunnels = httpconn.tunnel_requests
        self.assertEqual(len(tunnels), 3)
        self.assertNotIn("Proxy-Authorization", tunnels[0])
        self.assertIn("nc=00000001", tunnels[1]["Proxy-Authorization"])
        auth = tunnels[2]["Proxy-Authorization"]
        self.assertIn('nonce="abc"', auth)
        self.assertIn("nc=00000002", auth)
        self.assertIn('uri="other.example.com:443"', auth)
        self.assertNotIn("Proxy-authorization",
                         {k.capitalize() for k, v in httpconn.req_headers})

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    def test_proxy_https_origin_407(self):
        # A 407 sent by the origin through the tunnel is retried like one
        # from the proxy, but the credentials only go on the CONNECT
        password_mgr = urllib.request.HTTPPasswordMgr()
        password_mgr.add_password("proxy", "proxy.example.com:3128",
                                  "user", "pass")
        httpconn = MockHTTPTunnelClass(tunnel_code=None, origin_code=407)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self._open_through_tunnel(httpconn, password_mgr)
        with cm.exception as err:
            self.assertEqual(err.code, 407)

        self.assertEqual(len(httpconn.tunnel_requests), 2)
        self.assertNotIn("Proxy-Authorization", httpconn.tunnel_requests[0])
        self.assertEqual(httpconn.tunnel_requests[1]["Proxy-Authorization"],
                         "Basic dXNlcjpwYXNz")
        # Neither request to the origin carried the credentials.
        self.assertNotIn("Proxy-Authorization",
                         dict(httpconn.req_headers))

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    def test_proxy_https_basic_auth_handler_no_password(self):
        password_mgr = urllib.request.HTTPPasswordMgr()
        httpconn = MockHTTPTunnelClass()
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self._open_through_tunnel(httpconn, password_mgr)
        with cm.exception as err:
            self.assertEqual(err.code, 407)
            self.assertEqual(err.reason, "Proxy Authentication Required")
            self.assertEqual(err.headers["Proxy-Authenticate"],
                             'Basic realm="proxy"')
            self.assertEqual(err.read(), b"")
        self.assertEqual(len(httpconn.tunnel_requests), 1)

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'HTTPSConnection required for HTTPS tests.')
    def test_proxy_https_tunnel_error(self):
        # Other failures to CONNECT are still raised as URLError
        password_mgr = urllib.request.HTTPPasswordMgr()
        password_mgr.add_password("proxy", "proxy.example.com:3128",
                                  "user", "pass")
        httpconn = MockHTTPTunnelClass(tunnel_code=403)
        with self.assertRaises(urllib.error.URLError) as cm:
            self._open_through_tunnel(httpconn, password_mgr)
        self.assertNotIsInstance(cm.exception, urllib.error.HTTPError)
        self.assertIsInstance(cm.exception.reason,
                              http.client.ProxyTunnelError)
        self.assertEqual(cm.exception.reason.code, 403)

    @unittest.skipUnless(os.name == "nt", "only relevant for Windows")
    def test_winreg_proxy_bypass(self):
        proxy_override = "www.example.com;*.example.net; 192.168.0.1"
        proxy_bypass = _proxy_bypass_winreg_override
        for host in ("www.example.com", "www.example.net", "192.168.0.1"):
            self.assertTrue(proxy_bypass(host, proxy_override),
                            "expected bypass of %s to be true" % host)

        for host in ("example.com", "www.example.org", "example.net",
                     "192.168.0.2"):
            self.assertFalse(proxy_bypass(host, proxy_override),
                             "expected bypass of %s to be False" % host)

        # check intranet address bypass
        proxy_override = "example.com; <local>"
        self.assertTrue(proxy_bypass("example.com", proxy_override),
                        "expected bypass of %s to be true" % host)
        self.assertFalse(proxy_bypass("example.net", proxy_override),
                         "expected bypass of %s to be False" % host)
        for host in ("test", "localhost"):
            self.assertTrue(proxy_bypass(host, proxy_override),
                            "expect <local> to bypass intranet address '%s'"
                            % host)

        # empty entries (e.g. a trailing ';') must not match every host
        for proxy_override in ("www.example.com;", ";", " ; ",
                               "www.example.com;;*.example.net"):
            self.assertFalse(proxy_bypass("www.python.org", proxy_override),
                             "expected empty entry in %r not to bypass"
                             % proxy_override)
        self.assertTrue(proxy_bypass("www.example.com", "www.example.com;"))

    @unittest.skipUnless(sys.platform == 'darwin', "only relevant for OSX")
    def test_osx_proxy_bypass(self):
        bypass = {
            'exclude_simple': False,
            'exceptions': ['foo.bar', '*.bar.com', '127.0.0.1', '10.10',
                           '10.0/16']
        }
        # Check hosts that should trigger the proxy bypass
        for host in ('foo.bar', 'www.bar.com', '127.0.0.1', '10.10.0.1',
                     '10.0.0.1'):
            self.assertTrue(_proxy_bypass_macosx_sysconf(host, bypass),
                            'expected bypass of %s to be True' % host)
        # Check hosts that should not trigger the proxy bypass
        for host in ('abc.foo.bar', 'bar.com', '127.0.0.2', '10.11.0.1',
                'notinbypass'):
            self.assertFalse(_proxy_bypass_macosx_sysconf(host, bypass),
                             'expected bypass of %s to be False' % host)

        # Check the exclude_simple flag
        bypass = {'exclude_simple': True, 'exceptions': []}
        self.assertTrue(_proxy_bypass_macosx_sysconf('test', bypass))

        # Check that invalid prefix lengths are ignored
        bypass = {
            'exclude_simple': False,
            'exceptions': [ '10.0.0.0/40', '172.19.10.0/24' ]
        }
        host = '172.19.10.5'
        self.assertTrue(_proxy_bypass_macosx_sysconf(host, bypass),
                        'expected bypass of %s to be True' % host)
        host = '10.0.1.5'
        self.assertFalse(_proxy_bypass_macosx_sysconf(host, bypass),
                        'expected bypass of %s to be False' % host)

    def check_basic_auth(self, headers, realm):
        with self.subTest(realm=realm, headers=headers):
            opener = OpenerDirector()
            password_manager = MockPasswordManager()
            auth_handler = urllib.request.HTTPBasicAuthHandler(password_manager)
            body = '\r\n'.join(headers) + '\r\n\r\n'
            http_handler = MockHTTPHandlerRedirect(401, body)
            opener.add_handler(auth_handler)
            opener.add_handler(http_handler)
            self._test_basic_auth(opener, auth_handler, "Authorization",
                                  realm, http_handler, password_manager,
                                  "http://acme.example.com/protected",
                                  "http://acme.example.com/protected")

    def test_basic_auth(self):
        realm = "realm2@example.com"
        realm2 = "realm2@example.com"
        basic = f'Basic realm="{realm}"'
        basic2 = f'Basic realm="{realm2}"'
        other_no_realm = 'Otherscheme xxx'
        digest = (f'Digest realm="{realm2}", '
                  f'qop="auth, auth-int", '
                  f'nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", '
                  f'opaque="5ccc069c403ebaf9f0171e9517f40e41"')
        for realm_str in (
            # test "quote" and 'quote'
            f'Basic realm="{realm}"',
            f"Basic realm='{realm}'",

            # charset is ignored
            f'Basic realm="{realm}", charset="UTF-8"',

            # Multiple challenges per header
            f'{basic}, {basic2}',
            f'{basic}, {other_no_realm}',
            f'{other_no_realm}, {basic}',
            f'{basic}, {digest}',
            f'{digest}, {basic}',
        ):
            headers = [f'WWW-Authenticate: {realm_str}']
            self.check_basic_auth(headers, realm)

        # no quote: expect a warning
        with warnings_helper.check_warnings(("Basic Auth Realm was unquoted",
                                     UserWarning)):
            headers = [f'WWW-Authenticate: Basic realm={realm}']
            self.check_basic_auth(headers, realm)

        # Multiple headers: one challenge per header.
        # Use the first Basic realm.
        for challenges in (
            [basic,  basic2],
            [basic,  digest],
            [digest, basic],
        ):
            headers = [f'WWW-Authenticate: {challenge}'
                       for challenge in challenges]
            self.check_basic_auth(headers, realm)

    def test_proxy_basic_auth(self):
        opener = OpenerDirector()
        ph = urllib.request.ProxyHandler(dict(http="proxy.example.com:3128"))
        opener.add_handler(ph)
        password_manager = MockPasswordManager()
        auth_handler = urllib.request.ProxyBasicAuthHandler(password_manager)
        realm = "ACME Networks"
        http_handler = MockHTTPHandlerRedirect(
            407, 'Proxy-Authenticate: Basic realm="%s"\r\n\r\n' % realm)
        opener.add_handler(auth_handler)
        opener.add_handler(http_handler)
        self._test_basic_auth(opener, auth_handler, "Proxy-authorization",
                              realm, http_handler, password_manager,
                              "http://acme.example.com:3128/protected",
                              "proxy.example.com:3128",
                              )

    @skip_libssl_fips_mode  # Uses MD5 algorithm in challenge
    def test_proxy_digest_auth(self):
        # gh-60299: ProxyDigestAuthHandler must look up credentials using
        # the proxy's authority
        opener = OpenerDirector()
        ph = urllib.request.ProxyHandler(dict(http="proxy.example.com:3128"))
        opener.add_handler(ph)
        password_manager = MockPasswordManager()
        digest_handler = urllib.request.ProxyDigestAuthHandler(password_manager)
        realm = "ACME Networks"
        http_handler = MockHTTPHandlerRedirect(
            407,
            'Proxy-Authenticate: Digest realm="%s", nonce="abcdef0123456789", '
            'qop="auth"\r\n\r\n' % realm)
        opener.add_handler(digest_handler)
        opener.add_handler(http_handler)

        user, password = "wile", "coyote"
        request_url = "http://acme.example.com/protected"
        proxy_authority = "proxy.example.com:3128"

        digest_handler.add_password(realm, proxy_authority, user, password)
        self.assertEqual(realm, password_manager.realm)
        self.assertEqual(proxy_authority, password_manager.url)

        opener.open(request_url)

        self.assertEqual(password_manager.target_realm, realm)
        self.assertEqual(password_manager.target_url, proxy_authority)

        self.assertEqual(len(http_handler.requests), 2)
        self.assertFalse(
            http_handler.requests[0].has_header("Proxy-authorization"))
        self.assertTrue(
            http_handler.requests[1].has_header("Proxy-authorization"))
        self.assertTrue(
            http_handler.requests[1]
            .get_header("Proxy-authorization").startswith("Digest "))

    def test_proxy_digest_auth_uri(self):
        # The digest-uri of a request sent through an HTTP proxy is the
        # absolute URL, matching the absolute-form request line
        opener = OpenerDirector()
        ph = urllib.request.ProxyHandler(dict(http="proxy.example.com:3128"))
        opener.add_handler(ph)
        password_manager = urllib.request.HTTPPasswordMgr()
        digest_handler = urllib.request.ProxyDigestAuthHandler(password_manager)
        realm = "ACME Networks"
        http_handler = MockHTTPHandlerRedirect(
            407,
            'Proxy-Authenticate: Digest realm="%s", nonce="abcdef0123456789", '
            'algorithm="SHA-256"\r\n\r\n' % realm)
        opener.add_handler(digest_handler)
        opener.add_handler(http_handler)

        request_url = "http://acme.example.com/protected"
        digest_handler.add_password(realm, "proxy.example.com:3128",
                                    "wile", "coyote")
        opener.open(request_url)

        self.assertEqual(len(http_handler.requests), 2)
        auth = http_handler.requests[1].get_header("Proxy-authorization")
        self.assertIn('uri="%s"' % request_url, auth)

    @skip_libssl_fips_mode  # Uses MD5 algorithm in challenge
    def test_digest_auth_uses_full_url(self):
        # The non-proxy case must keep using the full request URL (not
        # just the host) for the password lookup, so that sub-URI realm
        # matching (HTTPPasswordMgr.is_suburi) keeps working
        opener = OpenerDirector()
        password_manager = MockPasswordManager()
        digest_handler = urllib.request.HTTPDigestAuthHandler(password_manager)
        realm = "ACME Networks"
        request_url = "http://acme.example.com/protected"
        http_handler = MockHTTPHandlerRedirect(
            401,
            'WWW-Authenticate: Digest realm="%s", nonce="abcdef0123456789", '
            'qop="auth"\r\n\r\n' % realm)
        opener.add_handler(digest_handler)
        opener.add_handler(http_handler)

        digest_handler.add_password(realm, request_url, "wile", "coyote")
        opener.open(request_url)

        self.assertEqual(password_manager.target_realm, realm)
        self.assertEqual(password_manager.target_url, request_url)

    def test_digest_auth_empty_path(self):
        # gh-53089: the digest-uri must match the Request-URI, which is
        # '/' for a URL with an empty path
        password_manager = urllib.request.HTTPPasswordMgr()
        digest_handler = urllib.request.HTTPDigestAuthHandler(password_manager)
        realm = "ACME Networks"
        digest_handler.add_password(realm, "http://acme.example.com",
                                    "wile", "coyote")
        req = Request("http://acme.example.com")
        chal = {"realm": realm, "nonce": "abcdef0123456789",
                "algorithm": "SHA-256"}

        auth = digest_handler.get_authorization(req, chal)

        H, KD = digest_handler.get_algorithm_impls("SHA-256")
        respdig = KD(H("wile:%s:coyote" % realm),
                     "abcdef0123456789:%s" % H("GET:/"))
        self.assertIn('uri="/"', auth)
        self.assertIn('response="%s"' % respdig, auth)

    def test_proxy_auth_ignores_direct_407(self):
        # gh-158907: a direct HTTP origin that returns 407 must not receive
        # credentials registered for the same authority over HTTPS.
        realm = "test-realm"
        cases = [
            (urllib.request.ProxyBasicAuthHandler,
             'Basic realm="%s"' % realm),
            (urllib.request.ProxyDigestAuthHandler,
             'Digest realm="%s", nonce="abc", qop="auth"' % realm),
        ]
        for handler_class, challenge in cases:
            with self.subTest(handler=handler_class.__name__):
                opener = OpenerDirector()
                opener.add_handler(urllib.request.ProxyHandler({}))
                password_manager = urllib.request.HTTPPasswordMgr()
                auth_handler = handler_class(password_manager)
                http_handler = MockHTTPHandlerRedirect(
                    407, 'Proxy-Authenticate: %s\r\n\r\n' % challenge)
                opener.add_handler(auth_handler)
                opener.add_handler(http_handler)

                password_manager.add_password(
                    realm, "https://example.com/",
                    "victim-user", "victim-secret")
                opener.open("http://example.com/resource")

                self.assertEqual(len(http_handler.requests), 1)
                self.assertFalse(
                    http_handler.requests[0].has_header(
                        "Proxy-authorization"))

    def test_basic_and_digest_auth_handlers(self):
        # HTTPDigestAuthHandler raised an exception if it couldn't handle a 40*
        # response (https://bugs.python.org/issue1479302), where it should instead
        # return None to allow another handler (especially
        # HTTPBasicAuthHandler) to handle the response.

        # Also (https://bugs.python.org/issue14797027, RFC 2617 section 1.2), we must
        # try digest first (since it's the strongest auth scheme), so we record
        # order of calls here to check digest comes first:
        class RecordingOpenerDirector(OpenerDirector):
            def __init__(self):
                OpenerDirector.__init__(self)
                self.recorded = []

            def record(self, info):
                self.recorded.append(info)

        class TestDigestAuthHandler(urllib.request.HTTPDigestAuthHandler):
            def http_error_401(self, *args, **kwds):
                self.parent.record("digest")
                urllib.request.HTTPDigestAuthHandler.http_error_401(self,
                                                             *args, **kwds)

        class TestBasicAuthHandler(urllib.request.HTTPBasicAuthHandler):
            def http_error_401(self, *args, **kwds):
                self.parent.record("basic")
                urllib.request.HTTPBasicAuthHandler.http_error_401(self,
                                                            *args, **kwds)

        opener = RecordingOpenerDirector()
        password_manager = MockPasswordManager()
        digest_handler = TestDigestAuthHandler(password_manager)
        basic_handler = TestBasicAuthHandler(password_manager)
        realm = "ACME Networks"
        http_handler = MockHTTPHandlerRedirect(
            401, 'WWW-Authenticate: Basic realm="%s"\r\n\r\n' % realm)
        opener.add_handler(basic_handler)
        opener.add_handler(digest_handler)
        opener.add_handler(http_handler)

        # check basic auth isn't blocked by digest handler failing
        self._test_basic_auth(opener, basic_handler, "Authorization",
                              realm, http_handler, password_manager,
                              "http://acme.example.com/protected",
                              "http://acme.example.com/protected",
                              )
        # check digest was tried before basic (twice, because
        # _test_basic_auth called .open() twice)
        self.assertEqual(opener.recorded, ["digest", "basic"]*2)

    def test_unsupported_auth_digest_handler(self):
        opener = OpenerDirector()
        # While using DigestAuthHandler
        digest_auth_handler = urllib.request.HTTPDigestAuthHandler(None)
        http_handler = MockHTTPHandlerRedirect(
            401, 'WWW-Authenticate: Kerberos\r\n\r\n')
        opener.add_handler(digest_auth_handler)
        opener.add_handler(http_handler)
        self.assertRaises(ValueError, opener.open, "http://www.example.com")

    def check_digest_auth(self, headers, realm):
        with self.subTest(headers=headers):
            opener = OpenerDirector()
            password_manager = MockPasswordManager()
            auth_handler = urllib.request.HTTPDigestAuthHandler(
                password_manager)
            auth_handler.add_password(realm, "http://acme.example.com/",
                                      "wile", "coyote")
            body = '\r\n'.join(headers) + '\r\n\r\n'
            http_handler = MockHTTPHandlerRedirect(401, body)
            opener.add_handler(auth_handler)
            opener.add_handler(http_handler)
            opener.open("http://acme.example.com/protected")
            self.assertEqual(password_manager.target_realm, realm)
            auth = http_handler.requests[1].unredirected_hdrs["Authorization"]
            self.assertStartsWith(auth, "Digest ")
            self.assertIn(f'realm="{realm}"', auth)
            self.assertIn('nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093"', auth)
            self.assertIn('opaque="5ccc069c403ebaf9f0171e9517f40e41"', auth)

    @skip_libssl_fips_mode
    def test_digest_auth_multiple_challenges(self):
        realm = "digest@example.com"
        digest = (f'Digest realm="{realm}", '
                  f'qop="auth, auth-int", '
                  f'nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", '
                  f'opaque="5ccc069c403ebaf9f0171e9517f40e41"')
        basic = 'Basic realm="basic@example.com"'
        other = 'Otherscheme xxx'

        # Multiple challenges per header.
        for challenges in (
            digest,
            f'{basic}, {digest}',
            f'{digest}, {basic}',
            f'{other}, {digest}',
            f'{basic}, {digest}, {other}',
        ):
            self.check_digest_auth([f'WWW-Authenticate: {challenges}'], realm)

        # Multiple headers: one challenge per header.
        for challenges in (
            [basic, digest],
            [digest, basic],
            [other, digest],
        ):
            headers = [f'WWW-Authenticate: {challenge}'
                       for challenge in challenges]
            self.check_digest_auth(headers, realm)

    def test_digest_auth_handler_ignores_basic_challenge(self):
        # Leave Basic challenges to HTTPBasicAuthHandler, even when an
        # unsupported scheme is present as well.
        for headers in (
            'WWW-Authenticate: Basic realm="x"\r\n\r\n',
            'WWW-Authenticate: Kerberos, Basic realm="x"\r\n\r\n',
            'WWW-Authenticate: Kerberos\r\n'
            'WWW-Authenticate: Basic realm="x"\r\n\r\n',
        ):
            with self.subTest(headers=headers):
                opener = OpenerDirector()
                opener.add_handler(urllib.request.HTTPDigestAuthHandler(None))
                opener.add_handler(MockHTTPHandlerRedirect(401, headers))
                self.assertIsNone(opener.open("http://www.example.com"))

    def test_digest_auth_parse_challenges(self):
        parse = AbstractDigestAuthHandler()._parse_challenges
        self.assertEqual(list(parse('')), [])
        self.assertEqual(list(parse('Digest realm="a"')),
                         [('Digest', 'Digest realm="a"')])
        # Commas and quotes inside a quoted string do not split challenges.
        self.assertEqual(
            list(parse(r'Digest realm="a, Basic realm=\"b\"", nonce="n", '
                       r'Basic realm="c"')),
            [('Digest', r'Digest realm="a, Basic realm=\"b\"", nonce="n"'),
             ('Basic', 'Basic realm="c"')])
        # Whitespace around "=" does not start a new challenge.
        self.assertEqual(
            list(parse('Digest realm = "a", nonce = "n", Basic realm="b"')),
            [('Digest', 'Digest realm = "a", nonce = "n"'),
             ('Basic', 'Basic realm="b"')])
        self.assertEqual(
            list(parse('Negotiate, Bearer abc==, Digest realm="a",, ')),
            [('Negotiate', 'Negotiate'), ('Bearer', 'Bearer abc=='),
             ('Digest', 'Digest realm="a"')])

    @skip_libssl_fips_mode
    def test_proxy_digest_auth_multiple_challenges(self):
        realm = "digest@example.com"
        digest = (f'Digest realm="{realm}", '
                  f'qop="auth", '
                  f'nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093"')
        basic = 'Basic realm="basic@example.com"'
        for headers in (
            [f'Proxy-Authenticate: {basic}, {digest}'],
            [f'Proxy-Authenticate: {basic}', f'Proxy-Authenticate: {digest}'],
        ):
            with self.subTest(headers=headers):
                opener = OpenerDirector()
                opener.add_handler(urllib.request.ProxyHandler(
                    dict(http="proxy.example.com:3128")))
                password_manager = MockPasswordManager()
                auth_handler = urllib.request.ProxyDigestAuthHandler(
                    password_manager)
                auth_handler.add_password(realm, "proxy.example.com:3128",
                                          "wile", "coyote")
                body = '\r\n'.join(headers) + '\r\n\r\n'
                http_handler = MockHTTPHandlerRedirect(407, body)
                opener.add_handler(auth_handler)
                opener.add_handler(http_handler)
                opener.open("http://acme.example.com/protected")
                self.assertEqual(password_manager.target_realm, realm)
                auth = http_handler.requests[1].unredirected_hdrs[
                    "Proxy-authorization"]
                self.assertStartsWith(auth, "Digest ")
                self.assertIn(f'realm="{realm}"', auth)
    def test_digest_auth_failure_code(self):
        # gh-53852: a failed proxy digest auth must report 407, not 401.
        headers = http.client.HTTPMessage()
        for handler_class, auth_header, code in [
                (urllib.request.HTTPDigestAuthHandler,
                 'www-authenticate', 401),
                (urllib.request.ProxyDigestAuthHandler,
                 'proxy-authenticate', 407)]:
            with self.subTest(handler=handler_class.__name__):
                handler = handler_class()
                handler.retried = 6
                req = Request("http://www.example.com/")
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    handler.http_error_auth_reqed(auth_header,
                                                  "www.example.com",
                                                  req, headers)
                self.assertEqual(cm.exception.code, code)
                cm.exception.close()

    # Digest session reuse (gh-52000)

    def _digest_opener(self, script, proxy=None, realms=None, **kw):
        opener = OpenerDirector()
        if proxy:
            opener.add_handler(urllib.request.ProxyHandler({'http': proxy}))
            handler = urllib.request.ProxyDigestAuthHandler(
                urllib.request.HTTPPasswordMgrWithDefaultRealm())
        else:
            handler = urllib.request.HTTPDigestAuthHandler(
                urllib.request.HTTPPasswordMgrWithDefaultRealm())
        handler.add_password(None, proxy or 'http://h/', 'wile', 'coyote')
        if not proxy:
            handler.add_password(None, 'https://h/', 'wile', 'coyote')
            handler.add_password(None, 'http://other/', 'wile', 'coyote')
        mock = MockHTTPHandlerScripted(script)
        opener.add_handler(urllib.request.HTTPRedirectHandler())
        opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
        opener.add_handler(handler)
        opener.add_handler(mock)
        return opener, handler, mock

    @staticmethod
    def _chal(nonce, realm='r', proxy=False, qop=True, extra=''):
        name = 'Proxy-Authenticate' if proxy else 'WWW-Authenticate'
        value = 'Digest realm="%s", nonce="%s"%s%s' % (
            realm, nonce, ', qop="auth"' if qop else '', extra)
        return (407 if proxy else 401, '%s: %s\r\n' % (name, value))

    @staticmethod
    def _redirect(url, code=301):
        return code, 'Location: %s\r\n' % url

    @skip_libssl_fips_mode
    def test_digest_auth_nonce_reuse(self):
        opener, handler, mock = self._digest_opener([self._chal('N1')])
        opener.open('http://h/docs/a').close()
        opener.open('http://h/docs/b').close()
        self.assertEqual(mock.log, [
            ('http://h/docs/a', 'h', None, None),
            ('http://h/docs/a', 'h', 'N1', '00000001'),
            ('http://h/docs/b', 'h', 'N1', '00000002'),
        ])

    @skip_libssl_fips_mode
    def test_digest_auth_issue_example_1(self):
        opener, handler, mock = self._digest_opener([
            self._chal('N1'), self._redirect('http://h/2/1.htm'),
            self._chal('N2'), self._redirect('http://h/1/2.htm'),
        ])
        opener.open('http://h/1/1.htm').close()
        self.assertEqual(mock.log, [
            ('http://h/1/1.htm', 'h', None, None),
            ('http://h/1/1.htm', 'h', 'N1', '00000001'),
            ('http://h/2/1.htm', 'h', None, None),
            ('http://h/2/1.htm', 'h', 'N2', '00000001'),
            ('http://h/1/2.htm', 'h', 'N2', '00000002'),
        ])

    @skip_libssl_fips_mode
    def test_digest_auth_issue_example_2(self):
        opener, handler, mock = self._digest_opener([
            self._chal('N1'), self._redirect('http://h/1/1.htm'),
            self._redirect('http://h/2/1.htm'),
        ])
        opener.open('http://h/1.htm').close()
        self.assertEqual(mock.log, [
            ('http://h/1.htm', 'h', None, None),
            ('http://h/1.htm', 'h', 'N1', '00000001'),
            ('http://h/1/1.htm', 'h', 'N1', '00000002'),
            ('http://h/2/1.htm', 'h', 'N1', '00000003'),
        ])

    @skip_libssl_fips_mode
    def test_digest_auth_prefix_boundary_and_dot_segments(self):
        for first, second in [('http://h/1/a', 'http://h/10/x'),
                              ('http://h/1/a', 'http://h/1/../2/secret'),
                              ('http://h/1/a', 'https://h/1/b'),
                              ('http://h/1/a', 'http://h:8080/1/b')]:
            with self.subTest(second=second):
                opener, handler, mock = self._digest_opener(
                    [self._chal('N1')])
                opener.open(first).close()
                opener.open(second).close()
                self.assertEqual(mock.log[-1][2:], (None, None))

    @skip_libssl_fips_mode
    def test_digest_auth_percent_encoded_dot_segments(self):
        for second in ['http://h/1/%2e%2e/2/secret',
                       'http://h/1/%2E%2E/2/secret',
                       'http://h/1/.%2e/2/secret',
                       'http://h/1/%2e./2/secret']:
            with self.subTest(second=second):
                opener, handler, mock = self._digest_opener(
                    [self._chal('N1')])
                opener.open('http://h/1/a').close()
                opener.open(second).close()
                self.assertEqual(mock.log[-1][2:], (None, None))

    def test_digest_normalize_path(self):
        norm = urllib.request._normalize_digest_path
        for path, expected in [
                ('', '/'), ('/a/.', '/a/'), ('/a/..', '/'),
                ('/a/%2e', '/a/'), ('/a/%2E%2e', '/'),
                ('/1/../2/secret', '/2/secret'),
                ('/1/%2e%2E/2/secret', '/2/secret'),
                ('/a/%2ex', '/a/%2ex')]:
            with self.subTest(path=path):
                self.assertEqual(norm(path), expected)

    @skip_libssl_fips_mode
    def test_digest_auth_sessions_are_bounded(self):
        opener, handler, mock = self._digest_opener(
            [self._chal('N1'), (200, '')])
        handler._max_prefixes = 3
        handler._max_sessions = 2
        for i in range(10):
            mock.script[:] = [self._chal('N%d' % i, realm='r%d' % i),
                              (200, '')]
            opener.open('http://h/d%d/a' % i).close()
        self.assertEqual(len(handler._sessions), 2)
        self.assertLessEqual(len(handler._prefixes[('http', 'h', 80)]), 2)
        # The most recent session is kept and still used.
        mock.script[:] = []
        opener.open('http://h/d9/b').close()
        self.assertEqual(mock.log[-1][2:], ('N9', '00000002'))

    @skip_libssl_fips_mode
    def test_digest_auth_prefixes_are_bounded(self):
        opener, handler, mock = self._digest_opener([])
        handler._max_prefixes = 3
        for i in range(10):
            mock.script[:] = [self._chal('N1'), (200, '')]
            opener.open('http://h/d%d/a' % i).close()
        self.assertEqual(
            len(handler._prefixes[('http', 'h', 80)]), 3)

    def test_proxy_digest_sessions_are_bounded(self):
        handler = urllib.request.ProxyDigestAuthHandler()
        handler._max_sessions = 2
        for i in range(5):
            session = urllib.request._DigestSession({}, i)
            handler._save_session(Request('http://proxy%d:3128/' % i),
                                  'r', session)
        self.assertEqual(
            [k[0] for k in handler._sessions], ['proxy3', 'proxy4'])

    @skip_libssl_fips_mode
    def test_digest_auth_origin_normalization(self):
        opener, handler, mock = self._digest_opener([self._chal('N1')])
        handler.add_password(None, 'http://H:80/', 'wile', 'coyote')
        opener.open('http://h/1/a').close()
        opener.open('http://H:80/1/c').close()
        self.assertEqual(mock.log[-1][2:], ('N1', '00000002'))

    @skip_libssl_fips_mode
    def test_digest_auth_longest_prefix_wins(self):
        opener, handler, mock = self._digest_opener([
            self._chal('NA', realm='A'), (200, ''),
            self._chal('NB', realm='B'), (200, '')])
        opener.open('http://h/top').close()
        opener.open('http://h/admin/first').close()
        opener.open('http://h/admin/page').close()
        self.assertEqual(mock.log[-1], ('http://h/admin/page', 'h', 'NB', '00000002'))

    @skip_libssl_fips_mode
    def test_digest_auth_cross_origin_redirect(self):
        opener, handler, mock = self._digest_opener([
            self._chal('N1'), self._redirect('http://other/x')])
        opener.open('http://h/a').close()
        self.assertEqual(mock.log[-1], ('http://other/x', 'other', None, None))

    @skip_libssl_fips_mode
    def test_digest_auth_same_nonce_two_origins(self):
        opener, handler, mock = self._digest_opener([
            self._chal('abc'), (200, ''), self._chal('abc'), (200, '')])
        opener.open('http://h/a').close()
        opener.open('http://other/a').close()
        opener.open('http://h/b').close()
        opener.open('http://other/b').close()
        self.assertEqual([e[3] for e in mock.log],
                         [None, '00000001', None, '00000001',
                          '00000002', '00000002'])

    @skip_libssl_fips_mode
    def test_digest_auth_stale_nonce(self):
        opener, handler, mock = self._digest_opener([
            self._chal('N1'), (200, ''),
            self._chal('N2', extra=', stale=true')])
        opener.open('http://h/d/a').close()
        opener.open('http://h/d/b').close()   # preemptive N1, 401 -> N2
        opener.open('http://h/d/c').close()
        self.assertEqual([e[2:] for e in mock.log], [
            (None, None), ('N1', '00000001'),
            ('N1', '00000002'), ('N2', '00000001'),
            ('N2', '00000002')])

    @skip_libssl_fips_mode
    def test_digest_auth_no_qop(self):
        opener, handler, mock = self._digest_opener([
            self._chal('N1', qop=False)])
        opener.open('http://h/d/a').close()
        opener.open('http://h/d/b').close()
        self.assertEqual([e[2:] for e in mock.log],
                         [(None, None), ('N1', None), ('N1', None)])

    @skip_libssl_fips_mode
    def test_digest_auth_no_qop_bad_password(self):
        # A qop-less challenge repeated after the retry is a failure; the
        # duplicate check must notice the header added by the handler.
        chal = self._chal('N1', qop=False)
        opener, handler, mock = self._digest_opener([chal] * 10)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            opener.open('http://h/d/a')
        cm.exception.close()
        self.assertEqual(len(mock.log), 2)
        self.assertEqual(handler._sessions, {})

    @skip_libssl_fips_mode
    def test_digest_auth_user_header_kept(self):
        opener, handler, mock = self._digest_opener([self._chal('N1')])
        opener.open('http://h/d/a').close()
        req = Request('http://h/d/b',
                      headers={'Authorization': 'Basic Zm9vOmJhcg=='})
        opener.open(req).close()
        self.assertEqual(req.get_header('Authorization'),
                         'Basic Zm9vOmJhcg==')
        self.assertEqual(handler._sessions[
            (('http', 'h', 80), 'r')].nonce_count, 1)

    @skip_libssl_fips_mode
    def test_digest_auth_password_manager_scope(self):
        opener = OpenerDirector()
        handler = urllib.request.HTTPDigestAuthHandler()
        handler.add_password('r', 'http://h/1/', 'wile', 'coyote')
        mock = MockHTTPHandlerScripted([self._chal('N1')])
        for h in (handler, mock):
            opener.add_handler(h)
        opener.open('http://h/1/a').close()
        opener.open('http://h/2/x').close()
        self.assertEqual(mock.log[-1][2:], (None, None))

    @skip_libssl_fips_mode
    def test_digest_auth_bad_password_cleanup(self):
        opener, handler, mock = self._digest_opener([self._chal('N1')] * 20)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            opener.open('http://h/d/a')
        self.assertEqual(cm.exception.code, 401)
        cm.exception.close()
        self.assertEqual(handler._sessions, {})
        self.assertEqual(handler._prefixes, {})
        self.assertEqual(handler.retried, 0)
        mock.script[:] = [(200, '')]
        opener.open('http://h/d/a').close()

    @skip_libssl_fips_mode
    def test_digest_auth_redirect_401_keeps_session(self):
        # The retried request is redirected to another URL that answers
        # 401 itself.  That error unwinds through the retry, but it is not
        # a rejection of our credentials: the session must be kept.
        opener, handler, mock = self._digest_opener([
            self._chal('N1'), self._redirect('http://other/y'),
            (401, 'WWW-Authenticate: Basic realm="x"\r\n')])
        with self.assertRaises(urllib.error.HTTPError) as cm:
            opener.open('http://h/d/a')
        self.assertEqual(cm.exception.code, 401)
        cm.exception.close()
        self.assertIn((('http', 'h', 80), 'r'), handler._sessions)

    @skip_libssl_fips_mode
    def test_proxy_digest_auth_reuse_across_hosts(self):
        px = 'proxy.example.com:3128'
        opener, handler, mock = self._digest_opener(
            [self._chal('P1', proxy=True)], proxy=px)
        opener.open('http://a.example.com/x').close()
        opener.open('http://b.example.com/y').close()
        self.assertEqual([e[2:] for e in mock.log],
                         [(None, None), ('P1', '00000001'),
                          ('P1', '00000002')])

    @skip_libssl_fips_mode
    def test_proxy_digest_auth_redirect(self):
        # The 2010 report: the proxy is not yet known when request
        # processors run, so the redirected request needs the proxy hook.
        px = 'proxy.example.com:3128'
        opener, handler, mock = self._digest_opener(
            [self._chal('P1', proxy=True),
             self._redirect('http://b.example.com/y')], proxy=px)
        opener.open('http://a.example.com/x').close()
        self.assertEqual([e[2:] for e in mock.log],
                         [(None, None), ('P1', '00000001'),
                          ('P1', '00000002')])

    @skip_libssl_fips_mode
    def test_proxy_digest_auth_not_sent_when_direct(self):
        px = 'proxy.example.com:3128'
        opener, handler, mock = self._digest_opener(
            [self._chal('P1', proxy=True)], proxy=px)
        opener.open('http://a.example.com/x').close()
        # Same handler, but the request does not go through a proxy.
        direct = OpenerDirector()
        direct.add_handler(handler)
        direct.add_handler(mock)
        req = Request('http://direct.example.com/')
        direct.open(req).close()
        self.assertFalse(req.has_header('Proxy-authorization'))
        self.assertEqual(mock.log[-1][2:], (None, None))

    def test_unsupported_auth_basic_handler(self):
        # While using BasicAuthHandler
        opener = OpenerDirector()
        basic_auth_handler = urllib.request.HTTPBasicAuthHandler(None)
        http_handler = MockHTTPHandlerRedirect(
            401, 'WWW-Authenticate: NTLM\r\n\r\n')
        opener.add_handler(basic_auth_handler)
        opener.add_handler(http_handler)
        self.assertRaises(ValueError, opener.open, "http://www.example.com")

    def _test_basic_auth(self, opener, auth_handler, auth_header,
                         realm, http_handler, password_manager,
                         request_url, protected_url):
        import base64
        user, password = "wile", "coyote"

        # .add_password() fed through to password manager
        auth_handler.add_password(realm, request_url, user, password)
        self.assertEqual(realm, password_manager.realm)
        self.assertEqual(request_url, password_manager.url)
        self.assertEqual(user, password_manager.user)
        self.assertEqual(password, password_manager.password)

        opener.open(request_url)

        # should have asked the password manager for the username/password
        self.assertEqual(password_manager.target_realm, realm)
        self.assertEqual(password_manager.target_url, protected_url)

        # expect one request without authorization, then one with
        self.assertEqual(len(http_handler.requests), 2)
        self.assertFalse(http_handler.requests[0].has_header(auth_header))
        userpass = bytes('%s:%s' % (user, password), "ascii")
        auth_hdr_value = ('Basic ' +
            base64.encodebytes(userpass).strip().decode())
        self.assertEqual(http_handler.requests[1].get_header(auth_header),
                         auth_hdr_value)
        self.assertEqual(http_handler.requests[1].unredirected_hdrs[auth_header],
                         auth_hdr_value)
        # if the password manager can't find a password, the handler won't
        # handle the HTTP auth error
        password_manager.user = password_manager.password = None
        http_handler.reset()
        opener.open(request_url)
        self.assertEqual(len(http_handler.requests), 1)
        self.assertFalse(http_handler.requests[0].has_header(auth_header))

    def test_basic_prior_auth_auto_send(self):
        # Assume already authenticated if is_authenticated=True
        # for APIs like Github that don't return 401

        user, password = "wile", "coyote"
        request_url = "http://acme.example.com/protected"

        http_handler = MockHTTPHandlerCheckAuth(200)

        pwd_manager = HTTPPasswordMgrWithPriorAuth()
        auth_prior_handler = HTTPBasicAuthHandler(pwd_manager)
        auth_prior_handler.add_password(
            None, request_url, user, password, is_authenticated=True)

        self.assertTrue(pwd_manager.is_authenticated(request_url))
        self.assertTrue(pwd_manager.is_authenticated(request_url + '/nested'))
        self.assertFalse(pwd_manager.is_authenticated(request_url + 'plain'))

        opener = OpenerDirector()
        opener.add_handler(auth_prior_handler)
        opener.add_handler(http_handler)

        opener.open(request_url)

        # expect request to be sent with auth header
        self.assertTrue(http_handler.has_auth_header)

    def test_basic_prior_auth_different_scheme(self):
        pwd_manager = HTTPPasswordMgrWithPriorAuth()
        auth_handler = HTTPBasicAuthHandler(pwd_manager)
        auth_handler.add_password(
            None, "https://example.com/", "user", "password",
            is_authenticated=True)

        request = Request("http://example.com/")
        auth_handler.http_request(request)

        self.assertFalse(request.has_header("Authorization"))

    def test_basic_prior_auth_send_after_first_success(self):
        # Auto send auth header after authentication is successful once

        user, password = 'wile', 'coyote'
        request_url = 'http://acme.example.com/protected'
        realm = 'ACME'

        pwd_manager = HTTPPasswordMgrWithPriorAuth()
        auth_prior_handler = HTTPBasicAuthHandler(pwd_manager)
        auth_prior_handler.add_password(realm, request_url, user, password)

        is_auth = pwd_manager.is_authenticated(request_url)
        self.assertFalse(is_auth)

        opener = OpenerDirector()
        opener.add_handler(auth_prior_handler)

        http_handler = MockHTTPHandlerRedirect(
            401, 'WWW-Authenticate: Basic realm="%s"\r\n\r\n' % None)
        opener.add_handler(http_handler)

        opener.open(request_url)

        is_auth = pwd_manager.is_authenticated(request_url)
        self.assertTrue(is_auth)

        http_handler = MockHTTPHandlerCheckAuth(200)
        self.assertFalse(http_handler.has_auth_header)

        opener = OpenerDirector()
        opener.add_handler(auth_prior_handler)
        opener.add_handler(http_handler)

        # After getting 200 from MockHTTPHandler
        # Next request sends header in the first request
        opener.open(request_url)

        # expect request to be sent with auth header
        self.assertTrue(http_handler.has_auth_header)

    def test_rewind_auth_retry_body_no_data(self):
        req = Request("http://example.com/")
        self.assertTrue(_rewind_auth_retry_body(req))

    def test_rewind_auth_retry_body_non_file_like(self):
        req = Request("http://example.com/", b"abc")
        self.assertTrue(_rewind_auth_retry_body(req))

    def test_rewind_auth_retry_body(self):
        data = io.BytesIO(b"xxxabc")
        data.seek(3)
        req = Request("http://example.com/", data)
        req._body_start_pos = 3
        data.read()
        self.assertTrue(_rewind_auth_retry_body(req))
        self.assertEqual(data.tell(), 3)
        self.assertEqual(data.read(), b"abc")

    def test_rewind_auth_retry_body_iterator(self):
        req = Request("http://example.com", iter([b"abc"]))
        self.assertFalse(_rewind_auth_retry_body(req))
        req = Request("http://example.com", [b"abc"])
        self.assertTrue(_rewind_auth_retry_body(req))

    def test_rewind_auth_retry_body_seek_failure(self):
        data = io.BytesIO(b"abc")
        req = Request("http://example.com", data)
        req._body_start_pos = 0
        data.close()
        self.assertFalse(_rewind_auth_retry_body(req))

    def test_rewind_auth_retry_body_non_seekable(self):
        class NonSeekableReader:
            def read(self, n=-1):
                return b"abc"

        req = Request("http://example.com", NonSeekableReader())
        self.assertFalse(_rewind_auth_retry_body(req))

    def test_basic_auth_retry_file_body(self):
        realm = "acme"
        url = "http://example.com/"
        body = b"basic auth retry file body"
        auth_401 = (
            b"HTTP/1.1 401 Unauthorized\r\n"
            b'WWW-Authenticate: Basic realm="' + realm.encode() + b'"\r\n'
            b"Connection: close\r\n\r\n"
        )
        auth_200 = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        http_handler_cls, conn_cls = _make_auth_retry_http_handler([auth_401, auth_200])

        password_manager = MockPasswordManager()
        password_manager.add_password(realm, url, "user", "pass")
        auth_handler = HTTPBasicAuthHandler(password_manager)

        sent = _open_with_auth_retry(auth_handler, http_handler_cls, conn_cls, url, io.BytesIO(body))
        groups = _group_sent_by_request(sent)
        self.assertEqual(len(groups), 2)
        self.assertEqual(_body_from_request_chunks(groups[0]), body)
        self.assertEqual(_body_from_request_chunks(groups[1]), body)

    def test_basic_auth_retry_file_body_from_nonzero_offset(self):
        # The retry must resume from the position the body was in before
        # the original request was sent, not from the start of the stream.
        realm = "acme"
        url = "http://example.com/"
        prefix = b"SKIPME|"
        body = b"basic auth retry file body"
        auth_401 = (
            b"HTTP/1.1 401 Unauthorized\r\n"
            b'WWW-Authenticate: Basic realm="' + realm.encode() + b'"\r\n'
            b"Connection: close\r\n\r\n"
        )
        auth_200 = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        http_handler_cls, conn_cls = _make_auth_retry_http_handler([auth_401, auth_200])

        password_manager = MockPasswordManager()
        password_manager.add_password(realm, url, "user", "pass")
        auth_handler = HTTPBasicAuthHandler(password_manager)

        data = io.BytesIO(prefix + body)
        data.seek(len(prefix))
        sent = _open_with_auth_retry(auth_handler, http_handler_cls, conn_cls, url, data)
        groups = _group_sent_by_request(sent)
        self.assertEqual(len(groups), 2)
        self.assertEqual(_body_from_request_chunks(groups[0]), body)
        self.assertEqual(_body_from_request_chunks(groups[1]), body)

    def test_basic_auth_retry_mmap_body(self):
        mmap = import_helper.import_module('mmap')
        realm = "acme"
        url = "http://www.example.com/"
        body = b"mmap auth retry file body"
        auth_401 = (
            b"HTTP/1.1 401 Unauthorized\r\n"
            b'WWW-Authenticate: Basic realm="' + realm.encode() + b'"\r\n'
            b"Connection: close\r\n\r\n"
        )
        auth_200 = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        http_handler_cls, conn_cls = _make_auth_retry_http_handler([auth_401, auth_200])
        password_manager = MockPasswordManager()
        password_manager.add_password(realm, url, "user", "pass")
        auth_handler = HTTPBasicAuthHandler(password_manager)

        with tempfile.NamedTemporaryFile() as tmp:
            tmp.write(body)
            tmp.flush()
            with mmap.mmap(tmp.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                sent = _open_with_auth_retry(auth_handler, http_handler_cls, conn_cls, url, mm)

        groups = _group_sent_by_request(sent)
        self.assertEqual(len(groups), 2)
        self.assertEqual(_body_from_request_chunks(groups[0]), body)
        self.assertEqual(_body_from_request_chunks(groups[1]), body)

    def test_digest_auth_retry_file_body(self):
        realm = "acme"
        url = "http://example.com/"
        body = b"digest auth retry file body"
        auth_401 = (
            b"HTTP/1.1 401 Unauthorized\r\n"
            b'WWW-Authenticate: Digest realm="' + realm.encode() + b'", '
            b'qop="auth", nonce="abc", opaque="def"\r\n'
            b"Connection: close\r\n\r\n"
        )
        auth_200 = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        http_handler_cls, conn_cls = _make_auth_retry_http_handler([auth_401, auth_200])

        password_manager = MockPasswordManager()
        password_manager.add_password(realm, url, "user", "pass")
        auth_handler = urllib.request.HTTPDigestAuthHandler(password_manager)

        sent = _open_with_auth_retry(auth_handler, http_handler_cls, conn_cls, url, io.BytesIO(body))
        groups = _group_sent_by_request(sent)
        self.assertEqual(len(groups), 2)
        self.assertEqual(_body_from_request_chunks(groups[0]), body)
        self.assertEqual(_body_from_request_chunks(groups[1]), body)

    def test_basic_auth_retry_explicit_content_length(self):
        realm = "acme"
        url = "http://example.com/"
        body = b"x" * 30
        auth_401 = (
            b"HTTP/1.1 401 Unauthorized\r\n"
            b'WWW-Authenticate: Basic realm="' + realm.encode() + b'"\r\n'
            b"Connection: close\r\n\r\n"
        )
        auth_200 = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        http_handler_cls, conn_cls = _make_auth_retry_http_handler([auth_401, auth_200])

        password_manager = MockPasswordManager()
        password_manager.add_password(realm, url, "user", "pass")
        auth_handler = HTTPBasicAuthHandler(password_manager)

        conn_cls.sent_requests.clear()
        conn_cls._request_count = 0
        opener = OpenerDirector()
        opener.add_handler(auth_handler)
        opener.add_handler(http_handler_cls())
        opener.add_handler(HTTPErrorProcessor())
        opener.add_handler(HTTPDefaultErrorHandler())

        req = Request(url, io.BytesIO(body), {"Content-Length": "30"})
        opener.open(req)
        sent = conn_cls.sent_requests

        groups = _group_sent_by_request(sent)
        self.assertEqual(len(groups), 2)
        self.assertEqual(_body_from_request_chunks(groups[0]), body)
        self.assertEqual(_body_from_request_chunks(groups[1]), body)

    def test_basic_auth_retry_non_seekable_body(self):
        realm = "acme"
        url = "http://example.com/"
        auth_401 = (
            b"HTTP/1.1 401 Unauthorized\r\n"
            b'WWW-Authenticate: Basic realm="' + realm.encode() + b'"\r\n'
            b"Connection: close\r\n\r\n"
        )
        auth_200 = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        http_handler_cls, conn_cls = _make_auth_retry_http_handler([auth_401, auth_200])

        password_manager = MockPasswordManager()
        password_manager.add_password(realm, url, "user", "pass")
        auth_handler = HTTPBasicAuthHandler(password_manager)

        class NonSeekableReader:
            _data = b"pipe-data"

            def read(self, n=-1):
                if self._data is None:
                    return b""
                chunk = self._data
                self._data = None
                return chunk

        opener = OpenerDirector()
        opener.add_handler(auth_handler)
        opener.add_handler(http_handler_cls())
        opener.add_handler(HTTPErrorProcessor())
        opener.add_handler(HTTPDefaultErrorHandler())

        req = Request(url, NonSeekableReader(), method="POST")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            opener.open(req)
        self.addCleanup(cm.exception.close)
        self.assertEqual(cm.exception.code, 401)
        # The retry was abandoned rather than resending a partial body.
        self.assertEqual(len(_group_sent_by_request(conn_cls.sent_requests)), 1)

    def test_basic_auth_retry_iterator_body(self):
        # An iterator body is consumed by the first send and cannot be
        # replayed, so the retry is abandoned rather than sending an empty
        # body.
        realm = "acme"
        url = "http://example.com/"
        auth_401 = (
            b"HTTP/1.1 401 Unauthorized\r\n"
            b'WWW-Authenticate: Basic realm="' + realm.encode() + b'"\r\n'
            b"Connection: close\r\n\r\n"
        )
        auth_200 = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        http_handler_cls, conn_cls = _make_auth_retry_http_handler([auth_401, auth_200])

        password_manager = MockPasswordManager()
        password_manager.add_password(realm, url, "user", "pass")
        auth_handler = HTTPBasicAuthHandler(password_manager)

        with self.assertRaises(urllib.error.HTTPError) as cm:
            _open_with_auth_retry(auth_handler, http_handler_cls, conn_cls,
                                  url, iter([b"hello ", b"world"]))
        self.addCleanup(cm.exception.close)
        self.assertEqual(cm.exception.code, 401)
        groups = _group_sent_by_request(conn_cls.sent_requests)
        self.assertEqual(len(groups), 1)
        self.assertEqual(_body_from_request_chunks(groups[0]), b"hello world")

    def test_http_closed(self):
        """Test the connection is cleaned up when the response is closed"""
        for (transfer, data) in (
            ("Connection: close", b"data"),
            ("Transfer-Encoding: chunked", b"4\r\ndata\r\n0\r\n\r\n"),
            ("Content-Length: 4", b"data"),
        ):
            header = "HTTP/1.1 200 OK\r\n{}\r\n\r\n".format(transfer)
            conn = test_urllib.fakehttp(header.encode() + data)
            handler = urllib.request.AbstractHTTPHandler()
            req = Request("http://dummy/")
            req.timeout = None
            with handler.do_open(conn, req) as resp:
                resp.read()
            self.assertTrue(conn.fakesock.closed,
                "Connection not closed with {!r}".format(transfer))

    def test_invalid_closed(self):
        """Test the connection is cleaned up after an invalid response"""
        conn = test_urllib.fakehttp(b"")
        handler = urllib.request.AbstractHTTPHandler()
        req = Request("http://dummy/")
        req.timeout = None
        with self.assertRaises(http.client.BadStatusLine):
            handler.do_open(conn, req)
        self.assertTrue(conn.fakesock.closed, "Connection not closed")


class MiscTests(unittest.TestCase):

    def opener_has_handler(self, opener, handler_class):
        self.assertTrue(any(h.__class__ == handler_class
                            for h in opener.handlers))

    def test_build_opener(self):
        class MyHTTPHandler(urllib.request.HTTPHandler):
            pass

        class FooHandler(urllib.request.BaseHandler):
            def foo_open(self):
                pass

        class BarHandler(urllib.request.BaseHandler):
            def bar_open(self):
                pass

        build_opener = urllib.request.build_opener

        o = build_opener(FooHandler, BarHandler)
        self.opener_has_handler(o, FooHandler)
        self.opener_has_handler(o, BarHandler)

        # can take a mix of classes and instances
        o = build_opener(FooHandler, BarHandler())
        self.opener_has_handler(o, FooHandler)
        self.opener_has_handler(o, BarHandler)

        # subclasses of default handlers override default handlers
        o = build_opener(MyHTTPHandler)
        self.opener_has_handler(o, MyHTTPHandler)

        # a particular case of overriding: default handlers can be passed
        # in explicitly
        o = build_opener()
        self.opener_has_handler(o, urllib.request.HTTPHandler)
        o = build_opener(urllib.request.HTTPHandler)
        self.opener_has_handler(o, urllib.request.HTTPHandler)
        o = build_opener(urllib.request.HTTPHandler())
        self.opener_has_handler(o, urllib.request.HTTPHandler)

        # Issue2670: multiple handlers sharing the same base class
        class MyOtherHTTPHandler(urllib.request.HTTPHandler):
            pass

        o = build_opener(MyHTTPHandler, MyOtherHTTPHandler)
        self.opener_has_handler(o, MyHTTPHandler)
        self.opener_has_handler(o, MyOtherHTTPHandler)

    def test_HTTPError_interface(self):
        """
        Issue 13211 reveals that HTTPError didn't implement the URLError
        interface even though HTTPError is a subclass of URLError.
        """
        msg = 'something bad happened'
        url = code = fp = None
        hdrs = 'Content-Length: 42'
        err = urllib.error.HTTPError(url, code, msg, hdrs, fp)
        self.assertHasAttr(err, 'reason')
        self.assertEqual(err.reason, 'something bad happened')
        self.assertHasAttr(err, 'headers')
        self.assertEqual(err.headers, 'Content-Length: 42')
        expected_errmsg = 'HTTP Error %s: %s' % (err.code, err.msg)
        self.assertEqual(str(err), expected_errmsg)
        expected_errmsg = '<HTTPError %s: %r>' % (err.code, err.msg)
        self.assertEqual(repr(err), expected_errmsg)
        err.close()

    def test_gh_98778(self):
        x = urllib.error.HTTPError("url", 405, "METHOD NOT ALLOWED", None, None)
        self.assertEqual(getattr(x, "__notes__", ()), ())
        self.assertIsInstance(x.fp.read(), bytes)
        x.close()

    def test_parse_proxy(self):
        parse_proxy_test_cases = [
            ('proxy.example.com',
             (None, None, None, 'proxy.example.com')),
            ('proxy.example.com:3128',
             (None, None, None, 'proxy.example.com:3128')),
            ('proxy.example.com', (None, None, None, 'proxy.example.com')),
            ('proxy.example.com:3128',
             (None, None, None, 'proxy.example.com:3128')),
            # The authority component may optionally include userinfo
            # (assumed to be # username:password):
            ('joe:password@proxy.example.com',
             (None, 'joe', 'password', 'proxy.example.com')),
            ('joe:password@proxy.example.com:3128',
             (None, 'joe', 'password', 'proxy.example.com:3128')),
            #Examples with URLS
            ('http://proxy.example.com/',
             ('http', None, None, 'proxy.example.com')),
            ('http://proxy.example.com:3128/',
             ('http', None, None, 'proxy.example.com:3128')),
            ('http://joe:password@proxy.example.com/',
             ('http', 'joe', 'password', 'proxy.example.com')),
            ('http://joe:password@proxy.example.com:3128',
             ('http', 'joe', 'password', 'proxy.example.com:3128')),
            # Everything after the authority is ignored
            ('ftp://joe:password@proxy.example.com/rubbish:3128',
             ('ftp', 'joe', 'password', 'proxy.example.com')),
            # Test for no trailing '/' case
            ('http://joe:password@proxy.example.com',
             ('http', 'joe', 'password', 'proxy.example.com')),
            # Testcases with '/' character in username, password
            ('http://user/name:password@localhost:22',
             ('http', 'user/name', 'password', 'localhost:22')),
            ('http://username:pass/word@localhost:22',
             ('http', 'username', 'pass/word', 'localhost:22')),
            ('http://user/name:pass/word@localhost:22',
             ('http', 'user/name', 'pass/word', 'localhost:22')),
        ]


        for tc, expected in parse_proxy_test_cases:
            self.assertEqual(_parse_proxy(tc), expected)

        self.assertRaises(ValueError, _parse_proxy, 'file:/ftp.example.com'),


class TestDigestAuthAlgorithms(unittest.TestCase):
    def setUp(self):
        self.handler = AbstractDigestAuthHandler()

    @skip_libssl_fips_mode
    def test_md5_algorithm(self):
        H, KD = self.handler.get_algorithm_impls('MD5')
        self.assertEqual(H("foo"), "acbd18db4cc2f85cedef654fccc4a4d8")
        self.assertEqual(KD("foo", "bar"), "4e99e8c12de7e01535248d2bac85e732")

    @skip_libssl_fips_mode
    def test_sha_algorithm(self):
        H, KD = self.handler.get_algorithm_impls('SHA')
        self.assertEqual(H("foo"), "0beec7b5ea3f0fdbc95d0dd47f3c5bc275da8a33")
        self.assertEqual(KD("foo", "bar"), "54dcbe67d21d5eb39493d46d89ae1f412d3bd6de")

    @skip_libssl_fips_mode
    def test_sha256_algorithm(self):
        H, KD = self.handler.get_algorithm_impls('SHA-256')
        self.assertEqual(H("foo"), "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae")
        self.assertEqual(KD("foo", "bar"), "a765a8beaa9d561d4c5cbed29d8f4e30870297fdfa9cb7d6e9848a95fec9f937")

    @skip_libssl_fips_mode
    def test_algorithm_case_insensitive(self):
        for name in 'MD5', 'SHA', 'SHA-256':
            with self.subTest(name=name):
                H, KD = self.handler.get_algorithm_impls(name)
                h, kd = self.handler.get_algorithm_impls(name.lower())
                self.assertEqual(h("foo"), H("foo"))
                self.assertEqual(kd("foo", "bar"), KD("foo", "bar"))

    def test_invalid_algorithm(self):
        with self.assertRaises(ValueError) as exc:
            self.handler.get_algorithm_impls('invalid')
        self.assertEqual(
            str(exc.exception),
            "Unsupported digest authentication algorithm 'invalid'"
        )


class RequestTests(unittest.TestCase):
    class PutRequest(Request):
        method = 'PUT'

    def setUp(self):
        self.get = Request("http://www.python.org/~jeremy/")
        self.post = Request("http://www.python.org/~jeremy/",
                            "data",
                            headers={"X-Test": "test"})
        self.head = Request("http://www.python.org/~jeremy/", method='HEAD')
        self.put = self.PutRequest("http://www.python.org/~jeremy/")
        self.force_post = self.PutRequest("http://www.python.org/~jeremy/",
            method="POST")

    def test_method(self):
        self.assertEqual("POST", self.post.get_method())
        self.assertEqual("GET", self.get.get_method())
        self.assertEqual("HEAD", self.head.get_method())
        self.assertEqual("PUT", self.put.get_method())
        self.assertEqual("POST", self.force_post.get_method())

    def test_data(self):
        self.assertFalse(self.get.data)
        self.assertEqual("GET", self.get.get_method())
        self.get.data = "spam"
        self.assertTrue(self.get.data)
        self.assertEqual("POST", self.get.get_method())

    # issue 16464
    # if we change data we need to remove content-length header
    # (cause it's most probably calculated for previous value)
    def test_setting_data_should_remove_content_length(self):
        self.assertNotIn("Content-length", self.get.unredirected_hdrs)
        self.get.add_unredirected_header("Content-length", 42)
        self.assertEqual(42, self.get.unredirected_hdrs["Content-length"])
        self.get.data = "spam"
        self.assertNotIn("Content-length", self.get.unredirected_hdrs)

    # issue 17485 same for deleting data.
    def test_deleting_data_should_remove_content_length(self):
        self.assertNotIn("Content-length", self.get.unredirected_hdrs)
        self.get.data = 'foo'
        self.get.add_unredirected_header("Content-length", 3)
        self.assertEqual(3, self.get.unredirected_hdrs["Content-length"])
        del self.get.data
        self.assertNotIn("Content-length", self.get.unredirected_hdrs)

    def test_get_full_url(self):
        self.assertEqual("http://www.python.org/~jeremy/",
                         self.get.get_full_url())

    def test_selector(self):
        self.assertEqual("/~jeremy/", self.get.selector)
        req = Request("http://www.python.org/")
        self.assertEqual("/", req.selector)

    def test_get_type(self):
        self.assertEqual("http", self.get.type)

    def test_get_host(self):
        self.assertEqual("www.python.org", self.get.host)

    def test_get_host_unquote(self):
        req = Request("http://www.%70ython.org/")
        self.assertEqual("www.python.org", req.host)

    def test_proxy(self):
        self.assertFalse(self.get.has_proxy())
        self.get.set_proxy("www.perl.org", "http")
        self.assertTrue(self.get.has_proxy())
        self.assertEqual("www.python.org", self.get.origin_req_host)
        self.assertEqual("www.perl.org", self.get.host)

    def test_wrapped_url(self):
        req = Request("<URL:http://www.python.org>")
        self.assertEqual("www.python.org", req.host)

    def test_url_fragment(self):
        req = Request("http://www.python.org/?qs=query#fragment=true")
        self.assertEqual("/?qs=query", req.selector)
        req = Request("http://www.python.org/#fun=true")
        self.assertEqual("/", req.selector)

        # Issue 11703: geturl() omits fragment in the original URL.
        url = 'http://docs.python.org/library/urllib2.html#OK'
        req = Request(url)
        self.assertEqual(req.get_full_url(), url)

    def test_url_fullurl_get_full_url(self):
        urls = ['http://docs.python.org',
                'http://docs.python.org/library/urllib2.html#OK',
                'http://www.python.org/?qs=query#fragment=true']
        for url in urls:
            req = Request(url)
            self.assertEqual(req.get_full_url(), req.full_url)


if __name__ == "__main__":
    unittest.main()
