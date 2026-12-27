"""Tests for Tools/build/update_asyncio_lazy_imports.py."""

import os
import shutil
import unittest
from test.support import os_helper
from test.support.script_helper import assert_python_failure, assert_python_ok
from test.test_tools import basepath, skip_if_missing, toolsdir

skip_if_missing('build')

SCRIPT = os.path.join(toolsdir, 'build', 'update_asyncio_lazy_imports.py')
ASYNCIO_DIR = os.path.join(basepath, 'Lib', 'asyncio')


class UpdateAsyncioLazyImportsTests(unittest.TestCase):

    def test_up_to_date(self):
        # If this fails, run Tools/build/update_asyncio_lazy_imports.py.
        assert_python_ok(SCRIPT, '--check')

    def copy_asyncio(self):
        tmp = self.enterContext(os_helper.temp_dir())
        path = os.path.join(tmp, 'asyncio')
        shutil.copytree(ASYNCIO_DIR, path,
                        ignore=shutil.ignore_patterns('__pycache__'))
        return path

    def read(self, *path):
        with open(os.path.join(*path), encoding='utf-8') as f:
            return f.read()

    def append(self, path, text):
        with open(path, 'a', encoding='utf-8') as f:
            f.write(text)

    def test_check_and_fix(self):
        path = self.copy_asyncio()
        original = self.read(path, '__init__.py')
        self.append(os.path.join(path, 'locks.py'),
                    "\n__all__ += ('NewLock',)\n")

        rc, out, err = assert_python_failure(
            SCRIPT, '--check', '--asyncio-dir', path)
        self.assertEqual(rc, 1)
        self.assertIn(b'+    NewLock,', out)
        self.assertIn(b'out of date', err)
        self.assertEqual(self.read(path, '__init__.py'), original)

        assert_python_ok(SCRIPT, '--asyncio-dir', path)
        fixed = self.read(path, '__init__.py')
        self.assertIn("    NewLock,\n", fixed)
        self.assertIn("    'NewLock',\n", fixed)
        assert_python_ok(SCRIPT, '--check', '--asyncio-dir', path)

    def test_add_lazy_module(self):
        path = self.copy_asyncio()
        with open(os.path.join(path, 'newmod.py'), 'w', encoding='utf-8') as f:
            f.write("__all__ = ('spam', 'eggs')\n")
        init = os.path.join(path, '__init__.py')
        source = self.read(init)
        with open(init, 'w', encoding='utf-8') as f:
            f.write(source.replace(
                '# [end generated]\n',
                'lazy from .newmod import spam\n# [end generated]\n'))

        assert_python_ok(SCRIPT, '--asyncio-dir', path)
        fixed = self.read(init)
        self.assertIn('lazy from .newmod import (\n    spam,\n    eggs,\n)\n',
                      fixed)
        self.assertIn("    'spam',\n    'eggs',\n", fixed)
        assert_python_ok(SCRIPT, '--check', '--asyncio-dir', path)

    def test_unsupported_all(self):
        path = self.copy_asyncio()
        self.append(os.path.join(path, 'locks.py'),
                    "\n__all__.append('NewLock')\n")
        rc, out, err = assert_python_failure(
            SCRIPT, '--check', '--asyncio-dir', path)
        self.assertIn(b'unsupported use of __all__', err)


if __name__ == '__main__':
    unittest.main()
