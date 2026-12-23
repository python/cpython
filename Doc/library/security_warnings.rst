.. _security-warnings:

.. index:: single: security considerations

Security Considerations
=======================

Python does not protect against everything that untrusted input can do. This
page describes the general cases that a program must handle itself. The
`security policy`_ describes what is considered a vulnerability in Python and
how to report one.

.. _security policy: https://devguide.python.org/security/policy/


.. _security-no-sandbox:

Python is not a sandbox
-----------------------

Python does not support running untrusted code. Code runs with all the
privileges of its process and Python cannot restrict what it does, whether it
is imported, passed to :func:`eval` or :func:`exec`, or contained in
:ref:`unpickled <pickle-security>` data. :ref:`Audit hooks <auditing>` can be
bypassed by the code they observe and are not a security boundary. Code can
also corrupt memory or crash the interpreter, such as through :mod:`ctypes` or
a hand-built code object. A program that runs untrusted code must isolate it by
other means.

See also :cwe:`94`, :cwe:`95` and :cwe:`502`.


.. _security-code-like-inputs:

Inputs that act as code
-----------------------

Some arguments are instructions rather than data, and Python does not make
them safe to accept from an untrusted source. These include
:ref:`format strings <formatstrings>`, which can access attributes and items
of the objects being formatted, :ref:`regular expression patterns <re-syntax>`,
which can take exponential time to match, and
:ref:`logging configuration <logging-eval-security>`, which can run arbitrary
code. A program that accepts them from an untrusted source must validate or
restrict them itself.

See also :cwe:`134` and :cwe:`1333`.


.. _security-resource-use:

Untrusted data can exhaust resources
------------------------------------

Parsing or decompressing untrusted data can use time, memory or disk space far
out of proportion to the size of the input. A program that handles such data
should set its own limits. The `security policy`_ describes when excessive
resource use is considered a vulnerability.

See also :cwe:`400` and :cwe:`409`.


.. _security-development-tools:

Development tools are not for production
----------------------------------------

Tools intended for development, such as :ref:`IDLE <idle>`, the :mod:`pydoc`
server and :mod:`http.server`, are not designed to be exposed to untrusted
users or input.


.. _security-launch-environment:

The launch environment is trusted
---------------------------------

Python assumes that its command line, its environment variables and the files
it loads, such as the modules found on :data:`sys.path`, are as the user
intended, and does not protect against an attacker who controls them. Securing
them is the responsibility of whoever runs Python.

The :option:`-I` command line option runs Python in isolated mode, and the
:option:`-P` option or the :envvar:`PYTHONSAFEPATH` environment variable stops
Python from prepending a potentially unsafe path to :data:`sys.path`, such as
the current directory, the script's directory or an empty string. These reduce
what Python loads from its environment, but they are not security boundaries.

See also :cwe:`426` and :cwe:`427`.


Module-specific considerations
------------------------------

The following modules have specific security considerations. This list is not
exhaustive:

* :mod:`annotationlib`: :ref:`security implications of introspecting
  annotations <annotationlib-security>`
* :mod:`ast`: :func:`ast.literal_eval` can exhaust memory or crash the process
  on a small input
* :mod:`base64`: :ref:`base64 security considerations <base64-security>` in
  :rfc:`4648`
* :mod:`configparser`: a malicious INI file can consume considerable CPU and
  memory resources
* :mod:`hashlib`: :ref:`all constructors take a "usedforsecurity" keyword-only
  argument disabling known insecure and blocked algorithms
  <hashlib-usedforsecurity>`
* :mod:`http.server`: :ref:`not suitable for production use, only implementing
  basic security checks <http.server-security>`
* :mod:`importlib.resources`: follows the same security model as the built-in
  :func:`open` function
* :mod:`json`: a malicious JSON string can consume considerable CPU and memory
  resources
* :mod:`logging`: :ref:`logging configuration uses eval()
  <logging-eval-security>`
* :mod:`marshal`: not intended to be secure against erroneous or maliciously
  constructed data
* :mod:`multiprocessing`: :ref:`Connection.recv() uses pickle
  <multiprocessing-recv-pickle-security>`
* :mod:`pickle`: :ref:`loading pickled data can execute arbitrary code
  <pickle-security>`
* :mod:`random`: not suitable for security purposes, for which :mod:`secrets`
  should be used instead
* :mod:`shelve`: :ref:`shelve is based on pickle and thus unsuitable for
  dealing with untrusted sources <shelve-security>`
* :mod:`shutil`: :func:`shutil.unpack_archive` does not prevent all unintended
  behavior when extracting untrusted archives
* :mod:`sqlite3`: :ref:`assembling queries with string operations is
  vulnerable to SQL injection <sqlite3-placeholders>`
* :mod:`ssl`: :ref:`SSL/TLS security considerations <ssl-security>`
* :mod:`subprocess`: :ref:`subprocess security considerations
  <subprocess-security>`
* :mod:`tarfile`: :ref:`extraction filters <tarfile-extraction-filter>` do not
  block all dangerous archive features
* :mod:`tempfile`: :ref:`mktemp is deprecated due to vulnerability to race
  conditions <tempfile-mktemp-deprecated>`
* :mod:`tomllib`: a malicious TOML string can consume considerable CPU and
  memory resources
* :mod:`urllib.parse`: :ref:`URL parsing security <url-parsing-security>`
* :mod:`xml`: :ref:`XML security <xml-security>`
* :mod:`xmlrpc`: :ref:`not secure against maliciously constructed data
  <xml-security>`
* :mod:`zipfile`: :ref:`maliciously prepared .zip files can cause disk volume
  exhaustion <zipfile-resources-limitations>`
