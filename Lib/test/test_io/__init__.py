"""Tests for the io module

Tests are split across multiple files to increase
parallelism and focus on specific implementation pieces.

Tests for code that uses io live with that code, for example:

* test_capi.test_file - the PyFile_* C API
* test_builtin, test_print - open(), input() and print()
* test_cmd_line, test_subprocess - stdio buffering and newlines at startup
  and through pipes
* test_utf8_mode - UTF-8 mode encodings
* test_os, test_eintr - fd-level I/O and EINTR retries
"""

import os
from test.support import load_package_tests

def load_tests(*args):
    return load_package_tests(os.path.dirname(__file__), *args)
