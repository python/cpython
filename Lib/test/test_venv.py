"""
Test harness for the venv module.

Copyright (C) 2011-2012 Vinay Sajip.
Licensed to the PSF under a contributor agreement.
"""

import contextlib
import ensurepip
import os
import os.path
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import types
from test.support import (captured_stdout, captured_stderr,
                          skip_if_broken_multiprocessing_synchronize, verbose,
                          requires_subprocess, is_android, is_apple_mobile,
                          is_wasm32,
                          requires_venv_with_pip, TEST_HOME_DIR,
                          requires_resource, copy_python_src_ignore)
from test.support.os_helper import (can_symlink, EnvironmentVarGuard, rmtree,
                                    TESTFN, FakePath)
import unittest
import venv
from unittest.mock import patch, Mock

try:
    import ctypes
except ImportError:
    ctypes = None

# Platforms that set sys._base_executable can create venvs from within
# another venv, so no need to skip tests that require venv.create().
requireVenvCreate = unittest.skipUnless(
    sys.prefix == sys.base_prefix
    or sys._base_executable != sys.executable,
    'cannot run venv.create from within a venv on this platform')

if is_android or is_apple_mobile or is_wasm32:
    raise unittest.SkipTest("venv is not available on this platform")

@requires_subprocess()
def check_output(cmd, encoding=None):
    p = subprocess.Popen(cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONHOME": ""})
    out, err = p.communicate()
    if p.returncode:
        if verbose and err:
            print(err.decode(encoding or 'utf-8', 'backslashreplace'))
        raise subprocess.CalledProcessError(
            p.returncode, cmd, out, err)
    if encoding:
        return (
            out.decode(encoding, 'backslashreplace'),
            err.decode(encoding, 'backslashreplace'),
        )
    return out, err

class BaseTest(unittest.TestCase):
    """Base class for venv tests."""
    maxDiff = 80 * 50

    def setUp(self):
        self.env_dir = os.path.realpath(tempfile.mkdtemp())
        if os.name == 'nt':
            self.bindir = 'Scripts'
            self.lib = ('Lib',)
            self.include = 'Include'
        else:
            self.bindir = 'bin'
            self.lib = ('lib', f'python{sysconfig._get_python_version_abi()}')
            self.include = 'include'
        executable = sys._base_executable
        self.exe = os.path.split(executable)[-1]
        if (sys.platform == 'win32'
            and os.path.lexists(executable)
            and not os.path.exists(executable)):
            self.cannot_link_exe = True
        else:
            self.cannot_link_exe = False

    def tearDown(self):
        rmtree(self.env_dir)

    def envpy(self, *, real_env_dir=False):
        if real_env_dir:
            env_dir = os.path.realpath(self.env_dir)
        else:
            env_dir = self.env_dir
        return os.path.join(env_dir, self.bindir, self.exe)

    def run_with_capture(self, func, *args, **kwargs):
        with captured_stdout() as output:
            with captured_stderr() as error:
                func(*args, **kwargs)
        return output.getvalue(), error.getvalue()

    def get_env_file(self, *args):
        return os.path.join(self.env_dir, *args)

    def get_text_file_contents(self, *args, encoding='utf-8'):
        with open(self.get_env_file(*args), 'r', encoding=encoding) as f:
            result = f.read()
        return result

class BasicTest(BaseTest):
    """Test venv module functionality."""

    def isdir(self, *args):
        fn = self.get_env_file(*args)
        self.assertTrue(os.path.isdir(fn))

    def test_defaults_with_str_path(self):
        """
        Test the create function with default arguments and a str path.
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir)
        self._check_output_of_default_create()

    def test_defaults_with_pathlike(self):
        """
        Test the create function with default arguments and a path-like path.
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, FakePath(self.env_dir))
        self._check_output_of_default_create()

    def test_envbuilder_symlinks(self):
        for kwargs, expected in (
            ({}, os.name != 'nt'),
            ({'symlinks': None}, os.name != 'nt'),
            ({'symlinks': True}, True),
            ({'symlinks': False}, False),
        ):
            with self.subTest(kwargs=kwargs):
                builder = venv.EnvBuilder(**kwargs)
                self.assertIs(builder.symlinks, expected)

    def test_create_symlinks(self):
        for kwargs, expected in (
            ({}, os.name != 'nt'),
            ({'symlinks': None}, os.name != 'nt'),
            ({'symlinks': True}, True),
            ({'symlinks': False}, False),
        ):
            with self.subTest(kwargs=kwargs):
                with patch.object(venv.EnvBuilder, 'create', autospec=True) as create:
                    venv.create(self.env_dir, **kwargs)
                builder, env_dir = create.call_args.args
                self.assertIs(builder.symlinks, expected)
                self.assertEqual(env_dir, self.env_dir)

    def _check_output_of_default_create(self):
        self.isdir(self.bindir)
        self.isdir(self.include)
        self.isdir(*self.lib)
        p = self.get_env_file('lib64')
        if os.path.exists(p):
            self.assertFalse(os.path.islink(p))
        data = self.get_text_file_contents('pyvenv.cfg')
        executable = sys._base_executable
        path = os.path.dirname(executable)
        self.assertIn('home = %s' % path, data)
        self.assertIn('executable = %s' %
                      os.path.realpath(sys.executable), data)
        self.assertIn("python-version = %d.%d" % (sys.version_info.major,
                                                  sys.version_info.minor),
                      data)
        cmd = (f'command = {sys.executable} -m venv --without-pip '
               f'--without-scm-ignore-files {self.env_dir}')
        self.assertIn(cmd, data)
        fn = self.get_env_file(self.bindir, self.exe)
        if not os.path.exists(fn):  # diagnostics for Windows buildbot failures
            bd = self.get_env_file(self.bindir)
            print('Contents of %r:' % bd)
            print('    %r' % os.listdir(bd))
        self.assertTrue(os.path.exists(fn), 'File %r should exist.' % fn)
        self.assertEqual(os.path.islink(fn), os.name != 'nt' and can_symlink())

    def test_config_file_command_key(self):
        options = [
            (None, None, None),  # Default case.
            ('--copies', 'symlinks', False),
            ('--without-pip', 'with_pip', False),
            ('--system-site-packages', 'system_site_packages', True),
            ('--clear', 'clear', True),
            ('--upgrade', 'upgrade', True),
            ('--upgrade-deps', 'upgrade_deps', True),
            ('--prompt="foobar"', 'prompt', 'foobar'),
            ('--without-scm-ignore-files', 'scm_ignore_files', frozenset()),
        ]
        for opt, attr, value in options:
            with self.subTest(opt=opt, attr=attr, value=value):
                rmtree(self.env_dir)
                if not attr:
                    kwargs = {}
                else:
                    kwargs = {attr: value}
                b = venv.EnvBuilder(**kwargs)
                b.upgrade_dependencies = Mock() # avoid pip command to upgrade deps
                b._setup_pip = Mock() # avoid pip setup
                self.run_with_capture(b.create, self.env_dir)
                data = self.get_text_file_contents('pyvenv.cfg')
                if not attr or opt.endswith('git'):
                    for opt in ('--system-site-packages', '--clear', '--upgrade',
                                '--upgrade-deps', '--prompt'):
                        self.assertNotRegex(data, rf'command = .* {opt}')
                elif os.name=='nt' and attr=='symlinks':
                    pass
                else:
                    self.assertRegex(data, rf'command = .* {opt}')

    def test_prompt(self):
        env_name = os.path.split(self.env_dir)[1]

        rmtree(self.env_dir)
        builder = venv.EnvBuilder()
        self.run_with_capture(builder.create, self.env_dir)
        context = builder.ensure_directories(self.env_dir)
        data = self.get_text_file_contents('pyvenv.cfg')
        self.assertEqual(context.prompt, env_name)
        self.assertNotIn("prompt = ", data)

        rmtree(self.env_dir)
        builder = venv.EnvBuilder(prompt='My prompt')
        self.run_with_capture(builder.create, self.env_dir)
        context = builder.ensure_directories(self.env_dir)
        data = self.get_text_file_contents('pyvenv.cfg')
        self.assertEqual(context.prompt, 'My prompt')
        self.assertIn("prompt = 'My prompt'\n", data)

        rmtree(self.env_dir)
        builder = venv.EnvBuilder(prompt='.')
        cwd = os.path.basename(os.getcwd())
        self.run_with_capture(builder.create, self.env_dir)
        context = builder.ensure_directories(self.env_dir)
        data = self.get_text_file_contents('pyvenv.cfg')
        self.assertEqual(context.prompt, cwd)
        self.assertIn("prompt = '%s'\n" % cwd, data)

    def test_upgrade_dependencies(self):
        builder = venv.EnvBuilder()
        bin_path = 'bin'
        python_exe = os.path.split(sys.executable)[1]
        expected_exe = os.path.basename(sys._base_executable)

        if sys.platform == 'win32':
            bin_path = 'Scripts'
            if os.path.normcase(os.path.splitext(python_exe)[0]).endswith('_d'):
                expected_exe = 'python_d'
            else:
                expected_exe = 'python'
            python_exe = expected_exe + '.exe'

        with tempfile.TemporaryDirectory() as fake_env_dir:
            expect_exe = os.path.normcase(
                os.path.join(fake_env_dir, bin_path, expected_exe)
            )
            if sys.platform == 'win32':
                expect_exe = os.path.normcase(os.path.realpath(expect_exe))

            def pip_cmd_checker(cmd, **kwargs):
                self.assertEqual(
                    cmd[1:],
                    [
                        '-m',
                        'pip',
                        'install',
                        '--upgrade',
                        'pip',
                    ]
                )
                exe_dir = os.path.normcase(os.path.dirname(cmd[0]))
                expected_dir = os.path.normcase(os.path.dirname(expect_exe))
                self.assertEqual(exe_dir, expected_dir)

            fake_context = builder.ensure_directories(fake_env_dir)
            with patch('venv.subprocess.check_output', pip_cmd_checker):
                builder.upgrade_dependencies(fake_context)

    @requireVenvCreate
    def test_prefixes(self):
        """
        Test that the prefix values are as expected.
        """
        # check a venv's prefixes
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir)
        cmd = [self.envpy(), '-c', None]
        for prefix, expected in (
            ('prefix', self.env_dir),
            ('exec_prefix', self.env_dir),
            ('base_prefix', sys.base_prefix),
            ('base_exec_prefix', sys.base_exec_prefix)):
            cmd[2] = 'import sys; print(sys.%s)' % prefix
            out, err = check_output(cmd)
            self.assertEqual(pathlib.Path(out.strip().decode()),
                             pathlib.Path(expected), prefix)

    # gh-157917: the "\\?\" extended-length prefix must not leak into the prefix
    @requireVenvCreate
    @unittest.skipUnless(os.name == 'nt', 'only relevant on Windows')
    def test_prefixes_extended_length_path(self):
        """
        Test that invoking a venv through a "\\?\" extended-length path does
        not leave that prefix behind in the prefixes.  Windows does not
        resolve relative components (such as ".." or "/") in such paths, so
        they break tools that join them onto sysconfig-derived paths.
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir)
        envpy = os.path.join('\\\\?\\' + self.env_dir, self.bindir, self.exe)
        for prefix in ('prefix', 'exec_prefix'):
            with self.subTest(prefix):
                out, err = check_output(
                    [envpy, '-c', 'import sys; print(sys.%s)' % prefix],
                    encoding='utf-8')
                self.assertFalse(out.strip().startswith('\\\\?\\'), out)
                self.assertEqual(pathlib.Path(out.strip()),
                                 pathlib.Path(self.env_dir), prefix)

    @requireVenvCreate
    def test_sysconfig(self):
        """
        Test that the sysconfig functions work in a virtual environment.
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir, symlinks=False)
        cmd = [self.envpy(), '-c', None]
        for call, expected in (
            # installation scheme
            ('get_preferred_scheme("prefix")', 'venv'),
            ('get_default_scheme()', 'venv'),
            # build environment
            ('is_python_build()', str(sysconfig.is_python_build())),
            ('get_makefile_filename()', sysconfig.get_makefile_filename()),
            ('get_config_h_filename()', sysconfig.get_config_h_filename()),
            ('get_config_var("Py_GIL_DISABLED")',
             str(sysconfig.get_config_var("Py_GIL_DISABLED")))):
            with self.subTest(call):
                cmd[2] = 'import sysconfig; print(sysconfig.%s)' % call
                out, err = check_output(cmd, encoding='utf-8')
                self.assertEqual(out.strip(), expected, err)
        for attr, expected in (
            ('executable', self.envpy()),
            # Usually compare to sys.prefix, but if we're running in our own
            # venv then we really need to compare to our base prefix
            ('base_prefix', sys.base_prefix),
        ):
            with self.subTest(attr):
                cmd[2] = f'import sys; print(sys.{attr})'
                out, err = check_output(cmd, encoding='utf-8')
                self.assertEqual(out.strip(), expected, err)

    @requireVenvCreate
    def test_version_mismatch_warning(self):
        """
        Test that a warning is emitted when running a venv created for a
        different minor Python version.
        """
        rmtree(self.env_dir)

        wrong_minor = sys.version_info.minor + 1
        self.run_with_capture(venv.create, self.env_dir, with_pip=False)

        cfg_path = self.get_env_file('pyvenv.cfg')
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg_content = f.read()

        new_version = f"{sys.version_info.major}.{wrong_minor}"
        if 'version =' in cfg_content:
            cfg_content = re.sub(r'version = \d+\.\d+', f'version = {new_version}', cfg_content)

        cfg_content += f'\nversion_info = {new_version}\n'

        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write(cfg_content)

        envpy = self.envpy(real_env_dir=True)

        proc = subprocess.run(
            [envpy, '-c', 'import sys; print("done")'],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": ""}
        )

        self.assertIn(f"Python {sys.version_info.major}.{wrong_minor}", proc.stderr)
        self.assertIn("Consider running `python -m venv --upgrade`", proc.stderr)

    @requireVenvCreate
    def test_version_info_mismatch_warning(self):
        """
        Test that a warning is emitted when version_info (used by virtualenv)
        indicates a different minor version.
        """
        rmtree(self.env_dir)
        wrong_minor = sys.version_info.minor + 1
        self.run_with_capture(venv.create, self.env_dir, with_pip=False)

        cfg_path = self.get_env_file('pyvenv.cfg')
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg_content = f.read()

        # Add only version_info, don't modify version
        new_version = f"{sys.version_info.major}.{wrong_minor}"
        cfg_content += f'\nversion_info = {new_version}\n'

        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write(cfg_content)

        envpy = self.envpy(real_env_dir=True)
        proc = subprocess.run(
            [envpy, '-c', 'import sys; print("done")'],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": ""}
        )

        self.assertIn(f"Python {sys.version_info.major}.{wrong_minor}", proc.stderr)
        self.assertIn("Consider running `python -m venv --upgrade`", proc.stderr)

    @requireVenvCreate
    def test_version_match_no_warning(self):
        """
        Test that no warning is emitted when the venv version matches.
        """
        rmtree(self.env_dir)

        self.run_with_capture(venv.create, self.env_dir, with_pip=False)
        cfg_path = self.get_env_file('pyvenv.cfg')
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg_content = f.read()
        expected_version = f"{sys.version_info.major}.{sys.version_info.minor}"

        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write(cfg_content)
        envpy = self.envpy(real_env_dir=True)
        proc = subprocess.run(
            [envpy, '-c', 'import sys; print("done")'],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": ""}
        )

        self.assertNotIn("Consider running `python -m venv --upgrade`", proc.stderr)

    @requireVenvCreate
    def test_malformed_version_warning(self):
        """
        Test that a warning is emitted on malformed version string
        in pyenv.cfg
        """
        rmtree(self.env_dir)

        self.run_with_capture(venv.create, self.env_dir, with_pip=False)

        cfg_path = self.get_env_file('pyvenv.cfg')
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg_content = f.read()

        malformed_version = "not.a.version"
        if 'version =' in cfg_content:
            cfg_content = re.sub(r'version = .+', f'version = {malformed_version}', cfg_content)

        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write(cfg_content)

        envpy = self.envpy(real_env_dir=True)
        proc = subprocess.run(
            [envpy, '-c', 'import sys; print("done")'],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": ""}
        )
        self.assertIn("Malformed version string", proc.stderr)
        self.assertIn(malformed_version, proc.stderr)

    @requireVenvCreate
    def test_malformed_version_info_warning(self):
        """
        Test that a warning is emitted on malformed version_info string
        in pyenv.cfg
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir, with_pip=False)

        cfg_path = self.get_env_file('pyvenv.cfg')
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg_content = f.read()

        malformed_version = "invalid.version"
        cfg_content += f'\nversion_info = {malformed_version}\n'

        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write(cfg_content)

        envpy = self.envpy(real_env_dir=True)
        proc = subprocess.run(
            [envpy, '-c', 'import sys; print("done")'],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": ""}
        )

        self.assertIn("Malformed version_info string", proc.stderr)
        self.assertIn(malformed_version, proc.stderr)

    @requireVenvCreate
    def test_conflicting_version_fields(self):
        """
        Test behavior when both version and version_info are present
        but contain different values. Should warn based on first mismatch found.
        """
        rmtree(self.env_dir)
        wrong_minor = sys.version_info.minor + 1
        self.run_with_capture(venv.create, self.env_dir, with_pip=False)

        cfg_path = self.get_env_file('pyvenv.cfg')
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg_content = f.read()

        version_wrong = f"{sys.version_info.major}.{wrong_minor}"
        if 'version =' in cfg_content:
            cfg_content = re.sub(r'version = \d+\.\d+', f'version = {version_wrong}', cfg_content)

        version_info_wrong = f"{sys.version_info.major}.{wrong_minor + 1}"
        cfg_content += f'\nversion_info = {version_info_wrong}\n'

        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write(cfg_content)

        envpy = self.envpy(real_env_dir=True)
        proc = subprocess.run(
            [envpy, '-c', 'import sys; print("done")'],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": ""}
        )

        self.assertIn("Consider running `python -m venv --upgrade`", proc.stderr)
        self.assertEqual(proc.stderr.count("Consider running `python -m venv --upgrade`"), 1)

    @requireVenvCreate
    def test_different_major_version_no_warning(self):
        """
        Test that no warning is emitted when major version differs.
        The warning should only trigger for same major, different minor.
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir, with_pip=False)

        cfg_path = self.get_env_file('pyvenv.cfg')
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg_content = f.read()

        different_major = sys.version_info.major + 1
        new_version = f"{different_major}.{sys.version_info.minor}"

        if 'version =' in cfg_content:
            cfg_content = re.sub(r'version = \d+\.\d+', f'version = {new_version}', cfg_content)
        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write(cfg_content)

        envpy = self.envpy(real_env_dir=True)
        proc = subprocess.run(
            [envpy, '-c', 'import sys; print("done")'],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": ""}
        )

        self.assertNotIn("Consider running `python -m venv --upgrade`", proc.stderr)

    @requireVenvCreate
    @unittest.skipUnless(can_symlink(), 'Needs symlinks')
    def test_sysconfig_symlinks(self):
        """
        Test that the sysconfig functions work in a virtual environment.
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir, symlinks=True)
        cmd = [self.envpy(), '-c', None]
        for call, expected in (
            # installation scheme
            ('get_preferred_scheme("prefix")', 'venv'),
            ('get_default_scheme()', 'venv'),
            # build environment
            ('is_python_build()', str(sysconfig.is_python_build())),
            ('get_makefile_filename()', sysconfig.get_makefile_filename()),
            ('get_config_h_filename()', sysconfig.get_config_h_filename()),
            ('get_config_var("Py_GIL_DISABLED")',
             str(sysconfig.get_config_var("Py_GIL_DISABLED")))):
            with self.subTest(call):
                cmd[2] = 'import sysconfig; print(sysconfig.%s)' % call
                out, err = check_output(cmd, encoding='utf-8')
                self.assertEqual(out.strip(), expected, err)
        for attr, expected in (
            ('executable', self.envpy()),
            # Usually compare to sys.executable, but if we're running in our own
            # venv then we really need to compare to our base executable
            # HACK: Test fails on POSIX with unversioned binary (PR gh-113033)
            #('_base_executable', sys._base_executable),
        ):
            with self.subTest(attr):
                cmd[2] = f'import sys; print(sys.{attr})'
                out, err = check_output(cmd, encoding='utf-8')
                self.assertEqual(out.strip(), expected, err)

    if sys.platform == 'win32':
        ENV_SUBDIRS = (
            ('Scripts',),
            ('Include',),
            ('Lib',),
            ('Lib', 'site-packages'),
        )
    else:
        ENV_SUBDIRS = (
            ('bin',),
            ('include',),
            ('lib',),
            ('lib', 'python%d.%d' % sys.version_info[:2]),
            ('lib', 'python%d.%d' % sys.version_info[:2], 'site-packages'),
        )

    def create_contents(self, paths, filename):
        """
        Create some files in the environment which are unrelated
        to the virtual environment.
        """
        for subdirs in paths:
            d = os.path.join(self.env_dir, *subdirs)
            os.mkdir(d)
            fn = os.path.join(d, filename)
            with open(fn, 'wb') as f:
                f.write(b'Still here?')

    @unittest.skipUnless(hasattr(os, 'listxattr'), 'test requires os.listxattr')
    def test_install_scripts_selinux(self):
        """
        gh-145417: Test that install_scripts does not copy SELinux context
        when copying scripts.
        """
        with patch('os.listxattr') as listxattr_mock:
            venv.create(self.env_dir)
            listxattr_mock.assert_not_called()

    @unittest.skipIf(os.name == 'nt', 'POSIX-specific permission test')
    def test_install_scripts_honors_umask(self):
        """
        gh-127172: Activation scripts must inherit the process umask (and any
        default ACL) like every other created file, rather than a fixed mode
        copied from the source template.
        """
        old_umask = os.umask(0o002)
        try:
            venv.create(self.env_dir, with_pip=False)
            bindir = os.path.join(self.env_dir, self.bindir)
            control = os.path.join(bindir, 'control')
            with open(control, 'w'):
                pass
            expected = os.stat(control).st_mode & 0o777
            for name in ('activate', 'activate.csh', 'activate.fish'):
                mode = os.stat(os.path.join(bindir, name)).st_mode & 0o777
                self.assertEqual(mode, expected)
        finally:
            os.umask(old_umask)

    def test_overwrite_existing(self):
        """
        Test creating environment in an existing directory.
        """
        self.create_contents(self.ENV_SUBDIRS, 'foo')
        venv.create(self.env_dir)
        for subdirs in self.ENV_SUBDIRS:
            fn = os.path.join(self.env_dir, *(subdirs + ('foo',)))
            self.assertTrue(os.path.exists(fn))
            with open(fn, 'rb') as f:
                self.assertEqual(f.read(), b'Still here?')

        builder = venv.EnvBuilder(clear=True)
        builder.create(self.env_dir)
        for subdirs in self.ENV_SUBDIRS:
            fn = os.path.join(self.env_dir, *(subdirs + ('foo',)))
            self.assertFalse(os.path.exists(fn))

    def clear_directory(self, path):
        for fn in os.listdir(path):
            fn = os.path.join(path, fn)
            if os.path.islink(fn) or os.path.isfile(fn):
                os.remove(fn)
            elif os.path.isdir(fn):
                rmtree(fn)

    def test_unoverwritable_fails(self):
        #create a file clashing with directories in the env dir
        for paths in self.ENV_SUBDIRS[:3]:
            fn = os.path.join(self.env_dir, *paths)
            with open(fn, 'wb') as f:
                f.write(b'')
            self.assertRaises((ValueError, OSError), venv.create, self.env_dir)
            self.clear_directory(self.env_dir)

    @unittest.skipUnless(can_symlink(), 'Needs symlinks')
    def test_symlinked_directory_error(self):
        """
        Test that venv creation fails when a directory inside the target
        directory is a symlink.
        """
        outside = tempfile.mkdtemp()
        self.addCleanup(rmtree, outside)
        for n in range(1, len(self.lib) + 1):
            subdirs = self.lib[:n]
            with self.subTest(subdirs=subdirs):
                rmtree(self.env_dir)
                os.makedirs(os.path.join(self.env_dir, *subdirs[:-1]))
                os.symlink(outside, os.path.join(self.env_dir, *subdirs),
                           target_is_directory=True)
                self.assertRaises(ValueError, venv.create, self.env_dir)
                self.assertEqual(os.listdir(outside), [])

    def test_upgrade(self):
        """
        Test upgrading an existing environment directory.
        """
        # See Issue #21643: the loop needs to run twice to ensure
        # that everything works on the upgrade (the first run just creates
        # the venv).
        for upgrade in (False, True):
            builder = venv.EnvBuilder(upgrade=upgrade)
            self.run_with_capture(builder.create, self.env_dir)
            self.isdir(self.bindir)
            self.isdir(self.include)
            self.isdir(*self.lib)
            fn = self.get_env_file(self.bindir, self.exe)
            if not os.path.exists(fn):
                # diagnostics for Windows buildbot failures
                bd = self.get_env_file(self.bindir)
                print('Contents of %r:' % bd)
                print('    %r' % os.listdir(bd))
            self.assertTrue(os.path.exists(fn), 'File %r should exist.' % fn)

    def test_isolation(self):
        """
        Test isolation from system site-packages
        """
        for ssp, s in ((True, 'true'), (False, 'false')):
            builder = venv.EnvBuilder(clear=True, system_site_packages=ssp)
            builder.create(self.env_dir)
            data = self.get_text_file_contents('pyvenv.cfg')
            self.assertIn('include-system-site-packages = %s\n' % s, data)

    @unittest.skipUnless(can_symlink(), 'Needs symlinks')
    def test_symlinking(self):
        """
        Test symlinking works as expected
        """
        for usl in (False, True):
            builder = venv.EnvBuilder(clear=True, symlinks=usl)
            builder.create(self.env_dir)
            fn = self.get_env_file(self.bindir, self.exe)
            # Don't test when False, because e.g. 'python' is always
            # symlinked to 'python3.3' in the env, even when symlinking in
            # general isn't wanted.
            if usl:
                if self.cannot_link_exe:
                    # Symlinking is skipped when our executable is already a
                    # special app symlink
                    self.assertFalse(os.path.islink(fn))
                else:
                    self.assertTrue(os.path.islink(fn))

    # If a venv is created from a source build and that venv is used to
    # run the test, the pyvenv.cfg in the venv created in the test will
    # point to the venv being used to run the test, and we lose the link
    # to the source build - so Python can't initialise properly.
    @requireVenvCreate
    def test_executable(self):
        """
        Test that the sys.executable value is as expected.
        """
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir)
        envpy = self.envpy(real_env_dir=True)
        out, err = check_output([envpy, '-c',
            'import sys; print(sys.executable)'])
        self.assertEqual(out.strip(), envpy.encode())

    @unittest.skipUnless(can_symlink(), 'Needs symlinks')
    def test_executable_symlinks(self):
        """
        Test that the sys.executable value is as expected.
        """
        rmtree(self.env_dir)
        builder = venv.EnvBuilder(clear=True, symlinks=True)
        builder.create(self.env_dir)
        envpy = self.envpy(real_env_dir=True)
        out, err = check_output([envpy, '-c',
            'import sys; print(sys.executable)'])
        self.assertEqual(out.strip(), envpy.encode())

    @unittest.skipIf(os.name == 'nt', 'tests the POSIX activation script')
    def test_activation_path_with_placeholder(self):
        shell = shutil.which('sh')
        if shell is None:
            self.skipTest('sh required for this test')
        project = pathlib.Path(self.env_dir) / '__VENV_PYTHON__$(pwd>marker)'
        env_dir = project / '.venv'
        venv.create(env_dir)
        out = subprocess.check_output(
            [shell, '-c', '. .venv/bin/activate && printf %s "$VIRTUAL_ENV"'],
            cwd=project,
        )
        self.assertFalse((project / 'marker').exists())
        self.assertEqual(os.fsdecode(out), str(env_dir))

    # gh-124651: test quoted strings
    @unittest.skipIf(os.name == 'nt', 'contains invalid characters on Windows')
    @unittest.skipIf(sys.platform == 'cygwin', 'fail to locate cygpython DLL')
    def test_special_chars_bash(self):
        """
        Test that the template strings are quoted properly (bash)
        """
        rmtree(self.env_dir)
        bash = shutil.which('bash')
        if bash is None:
            self.skipTest('bash required for this test')
        env_name = '"\';&&$e|\'"'
        env_dir = os.path.join(os.path.realpath(self.env_dir), env_name)
        builder = venv.EnvBuilder(clear=True)
        builder.create(env_dir)
        activate = os.path.join(env_dir, self.bindir, 'activate')
        test_script = os.path.join(self.env_dir, 'test_special_chars.sh')
        with open(test_script, "w") as f:
            f.write(f'source {shlex.quote(activate)}\n'
                    'python -c \'import sys; print(sys.executable)\'\n'
                    'python -c \'import os; print(os.environ["VIRTUAL_ENV"])\'\n'
                    'deactivate\n')
        out, err = check_output([bash, test_script])
        lines = out.splitlines()
        self.assertTrue(env_name.encode() in lines[0])
        self.assertEndsWith(lines[1], env_name.encode())

    # gh-124651: test quoted strings
    @unittest.skipIf(os.name == 'nt', 'contains invalid characters on Windows')
    @unittest.skipIf(sys.platform.startswith('netbsd'),
                     "NetBSD csh fails with quoted special chars; see gh-139308")
    def test_special_chars_csh(self):
        """
        Test that the template strings are quoted properly (csh)
        """
        rmtree(self.env_dir)
        csh = shutil.which('tcsh') or shutil.which('csh')
        if csh is None:
            self.skipTest('csh required for this test')
        env_name = '"\';&&$e|\'"'
        env_dir = os.path.join(os.path.realpath(self.env_dir), env_name)
        builder = venv.EnvBuilder(clear=True)
        builder.create(env_dir)
        activate = os.path.join(env_dir, self.bindir, 'activate.csh')
        test_script = os.path.join(self.env_dir, 'test_special_chars.csh')
        with open(test_script, "w") as f:
            f.write(f'source {shlex.quote(activate)}\n'
                    'python -c \'import sys; print(sys.executable)\'\n'
                    'python -c \'import os; print(os.environ["VIRTUAL_ENV"])\'\n'
                    'deactivate\n')
        out, err = check_output([csh, test_script])
        lines = out.splitlines()
        self.assertTrue(env_name.encode() in lines[0])
        self.assertEndsWith(lines[1], env_name.encode())

    # gh-140006: the fish prompt override must keep working when a user
    # function shadows a builtin it relies on.
    @unittest.skipIf(os.name == 'nt', 'fish is not available on Windows')
    def test_fish_activate_shadowed_builtins(self):
        """
        The fish prompt override restores the exit status through `source` and
        prints through `printf`/`echo`/`set_color`.  A user function that
        shadows one of those builtins (a common pattern for `.`-style directory
        navigators) must not hijack the prompt or break status restoration.
        """
        # Some systems have an unrelated "fish" game (see fish(6)), which
        # can precede the fish shell in PATH.
        for dirname in None, *os.get_exec_path():
            fish = shutil.which('fish', path=dirname)
            if fish is not None and subprocess.run(
                    [fish, '-c', 'echo $FISH_VERSION'],
                    stdin=subprocess.DEVNULL,
                    capture_output=True).stdout.strip():
                break
        else:
            self.skipTest('fish required for this test')
        rmtree(self.env_dir)
        builder = venv.EnvBuilder(clear=True)
        builder.create(self.env_dir)
        activate = os.path.join(self.env_dir, self.bindir, 'activate.fish')
        test_script = os.path.join(self.env_dir, 'test_shadowed_builtins.fish')
        with open(test_script, "w") as f:
            f.write(
                # The pre-existing prompt reports the status it receives;
                # activation copies it to _old_fish_prompt.
                'function fish_prompt; builtin echo "OLDSTATUS=$status"; end\n'
                f'source {shlex.quote(activate)}\n'
                # Shadow every builtin the override uses.  A dot-navigator that
                # lists the directory is the reported failure.
                'function .; builtin echo DOT_LEAK; end\n'
                'function source; builtin echo SOURCE_LEAK; end\n'
                'function echo; command echo ECHO_LEAK; end\n'
                'function printf; command printf PRINTF_LEAK; end\n'
                'function set_color; command true; end\n'
                'function _exit7; return 7; end\n'
                '_exit7\n'
                'fish_prompt\n'
            )
        out, err = check_output([fish, '--no-config', test_script])
        text = out.decode()
        self.assertNotIn('LEAK', text)
        self.assertIn('OLDSTATUS=7', text)

    def test_fish_quoting(self):
        """
        Test that the template strings are quoted properly (fish)
        """
        builder = venv.EnvBuilder()
        context = builder.ensure_directories(self.env_dir)
        context.script_path = 'activate.fish'
        context.prompt = r"x\'$(echo PWNED)'\'"
        self.assertEqual(
            builder.replace_variables('__VENV_PROMPT__', context),
            r"'x\\\'$(echo PWNED)\'\\\''")

    # gh-124651: test quoted strings on Windows
    @unittest.skipUnless(os.name == 'nt', 'only relevant on Windows')
    def test_special_chars_windows(self):
        """
        Test that the template strings are quoted properly on Windows
        """
        rmtree(self.env_dir)
        env_name = "'&&^$e"
        env_dir = os.path.join(os.path.realpath(self.env_dir), env_name)
        builder = venv.EnvBuilder(clear=True)
        builder.create(env_dir)
        activate = os.path.join(env_dir, self.bindir, 'activate.bat')
        test_batch = os.path.join(self.env_dir, 'test_special_chars.bat')
        with open(test_batch, "w") as f:
            f.write('@echo off\n'
                    f'"{activate}" & '
                    f'{self.exe} -c "import sys; print(sys.executable)" & '
                    f'{self.exe} -c "import os; print(os.environ[\'VIRTUAL_ENV\'])" & '
                    'deactivate')
        out, err = check_output([test_batch])
        lines = out.splitlines()
        self.assertTrue(env_name.encode() in lines[0])
        self.assertEndsWith(lines[1], env_name.encode())

    @unittest.skipUnless(os.name == 'nt', 'only relevant on Windows')
    def test_unicode_in_batch_file(self):
        """
        Test handling of Unicode paths
        """
        rmtree(self.env_dir)
        env_dir = os.path.join(os.path.realpath(self.env_dir), 'ϼўТλФЙ')
        builder = venv.EnvBuilder(clear=True)
        builder.create(env_dir)
        activate = os.path.join(env_dir, self.bindir, 'activate.bat')
        out, err = check_output(
            [activate, '&', self.exe, '-c', 'print(0)'],
            encoding='oem',
        )
        self.assertEqual(out.strip(), '0')

    @unittest.skipUnless(os.name == 'nt', 'only relevant on Windows')
    def test_activate_bat_respects_disable_prompt(self):
        rmtree(self.env_dir)
        env_dir = os.path.join(os.path.realpath(self.env_dir), 'venv')
        builder = venv.EnvBuilder(clear=True)
        builder.create(env_dir)
        activate = os.path.join(env_dir, self.bindir, 'activate.bat')
        test_batch = os.path.join(self.env_dir, 'test_disable_prompt.bat')
        with open(test_batch, "w") as f:
            f.write('@echo off\n'
                    'set "PROMPT=base$G"\n'
                    'set "VIRTUAL_ENV_DISABLE_PROMPT=1"\n'
                    f'call "{activate}"\n'
                    'echo ACTIVE_PROMPT:%PROMPT%\n'
                    'echo VIRTUAL_ENV:%VIRTUAL_ENV%\n'
                    'set "PROMPT=changed$G"\n'
                    'call deactivate\n'
                    'echo FINAL_PROMPT:%PROMPT%\n')
        out, err = check_output([test_batch])
        lines = out.splitlines()
        self.assertEqual(lines[0], b'ACTIVE_PROMPT:base$G')
        self.assertEndsWith(lines[1], os.fsencode(env_dir))
        self.assertEqual(lines[2], b'FINAL_PROMPT:changed$G')

    @unittest.skipUnless(os.name == 'nt', 'only relevant on Windows')
    def test_activate_bat_prefixes_prompt_by_default(self):
        rmtree(self.env_dir)
        env_dir = os.path.join(os.path.realpath(self.env_dir), 'venv')
        builder = venv.EnvBuilder(clear=True)
        builder.create(env_dir)
        activate = os.path.join(env_dir, self.bindir, 'activate.bat')
        test_batch = os.path.join(self.env_dir, 'test_enable_prompt.bat')
        with open(test_batch, "w") as f:
            f.write('@echo off\n'
                    'set "PROMPT=base) $G"\n'
                    'set "VIRTUAL_ENV_DISABLE_PROMPT="\n'
                    f'call "{activate}"\n'
                    'echo ACTIVE_PROMPT:%PROMPT%\n'
                    'call deactivate\n'
                    'echo FINAL_PROMPT:%PROMPT%\n')
        out, err = check_output([test_batch])
        lines = out.splitlines()
        self.assertEqual(lines[0], b'ACTIVE_PROMPT:(venv) base) $G')
        self.assertEqual(lines[1], b'FINAL_PROMPT:base) $G')

    @requireVenvCreate
    @unittest.skipUnless(os.name == 'nt', 'only relevant on Windows')
    def test_detached_process_has_no_console(self):
        # gh-85785: The launcher must not let the base interpreter
        # allocate a new console if it was started without a console.
        rmtree(self.env_dir)
        builder = venv.EnvBuilder(clear=True)
        builder.create(self.env_dir)
        envpy = os.path.join(self.env_dir, self.bindir, self.exe)
        code = ('import ctypes; '
                'print(ctypes.windll.kernel32.GetConsoleWindow())')
        p = subprocess.run([envpy, '-c', code],
                           capture_output=True, text=True,
                           creationflags=subprocess.DETACHED_PROCESS)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), '0')

    @unittest.skipUnless(os.name == 'nt' and can_symlink(),
                         'symlinks on Windows')
    def test_failed_symlink(self):
        """
        Test handling of failed symlinks on Windows.
        """
        rmtree(self.env_dir)
        env_dir = os.path.join(os.path.realpath(self.env_dir), 'venv')
        with patch('os.symlink') as mock_symlink:
            mock_symlink.side_effect = OSError()
            builder = venv.EnvBuilder(clear=True, symlinks=True)
            _, err = self.run_with_capture(builder.create, env_dir)
            filepath_regex = r"'[A-Z]:\\\\(?:[^\\\\]+\\\\)*[^\\\\]+'"
            self.assertRegex(err, rf"Unable to symlink {filepath_regex} to {filepath_regex}")

    @unittest.skipUnless(os.name == 'nt' and can_symlink(),
                         'symlinks on Windows')
    def test_symlinks_abi3t_compat(self):
        """
        gh-162791: Test that abi3t-compat DLLs are symlinked on Windows.
        """
        py_dir = os.path.join(self.env_dir, 'py')
        abi3t_dir = os.path.join(py_dir, 'abi3t-compat')
        os.makedirs(abi3t_dir)
        for name in ('python.exe', 'pythonw.exe', 'python3.dll'):
            open(os.path.join(py_dir, name), 'wb').close()
        src_dll = os.path.join(abi3t_dir, 'python3t.dll')
        open(src_dll, 'wb').close()
        open(os.path.join(abi3t_dir, 'readme.txt'), 'wb').close()

        venv_dir = os.path.join(self.env_dir, 'venv')
        bin_path = os.path.join(venv_dir, self.bindir)
        os.makedirs(bin_path)
        context = types.SimpleNamespace(
            env_dir=venv_dir,
            bin_path=bin_path,
            python_dir=py_dir,
            env_exe=os.path.join(bin_path, 'python.exe'),
        )

        builder = venv.EnvBuilder(symlinks=True)
        builder.setup_python(context)

        dest_abi3t = os.path.join(bin_path, 'abi3t-compat')
        dest_dll = os.path.join(dest_abi3t, 'python3t.dll')
        self.assertTrue(os.path.isdir(dest_abi3t))
        self.assertFalse(os.path.islink(dest_abi3t))
        self.assertTrue(os.path.islink(dest_dll))
        self.assertEqual(os.path.realpath(dest_dll), os.path.realpath(src_dll))
        self.assertFalse(
            os.path.exists(os.path.join(dest_abi3t, 'readme.txt'))
        )

        # When abi3t-compat is absent, setup_python should not create it.
        rmtree(abi3t_dir)
        venv_dir2 = os.path.join(self.env_dir, 'venv2')
        bin_path2 = os.path.join(venv_dir2, self.bindir)
        os.makedirs(bin_path2)
        context2 = types.SimpleNamespace(
            env_dir=venv_dir2,
            bin_path=bin_path2,
            python_dir=py_dir,
            env_exe=os.path.join(bin_path2, 'python.exe'),
        )
        builder.setup_python(context2)
        self.assertFalse(
            os.path.exists(os.path.join(bin_path2, 'abi3t-compat'))
        )

    @unittest.skipUnless(os.name == 'nt' and can_symlink(),
                         'symlinks on Windows')
    def test_failed_symlink_abi3t_compat_cleanup(self):
        """
        gh-162791: Test cleanup of abi3t-compat directory on symlink failure.
        """
        py_dir = os.path.join(self.env_dir, 'py')
        abi3t_dir = os.path.join(py_dir, 'abi3t-compat')
        os.makedirs(abi3t_dir)
        for name in ('python.exe', 'pythonw.exe', 'python3.dll'):
            open(os.path.join(py_dir, name), 'wb').close()
        for name in ('python3t.dll', 'python3t_d.dll'):
            open(os.path.join(abi3t_dir, name), 'wb').close()

        venv_dir = os.path.join(self.env_dir, 'venv')
        bin_path = os.path.join(venv_dir, self.bindir)
        os.makedirs(bin_path)
        context = types.SimpleNamespace(
            env_dir=venv_dir,
            bin_path=bin_path,
            python_dir=py_dir,
            env_exe=os.path.join(bin_path, 'python.exe'),
        )

        abi3t_links = 0
        real_symlink = os.symlink
        def flaky_symlink(src, dst, *args, **kwargs):
            nonlocal abi3t_links
            if os.path.basename(os.path.dirname(dst)) == 'abi3t-compat':
                abi3t_links += 1
                if abi3t_links == 2:
                    raise OSError('simulated symlink failure')
            return real_symlink(src, dst, *args, **kwargs)

        builder = venv.EnvBuilder(symlinks=True)
        with patch('os.symlink', side_effect=flaky_symlink):
            _, err = self.run_with_capture(builder.setup_python, context)

        self.assertEqual(abi3t_links, 2)
        self.assertIn('Unable to symlink', err)
        self.assertFalse(
            os.path.exists(os.path.join(bin_path, 'abi3t-compat'))
        )
        self.assertFalse(os.path.exists(os.path.join(bin_path, 'python3.dll')))

    @requireVenvCreate
    @unittest.skipIf(os.name == 'nt', 'not relevant on Windows')
    @unittest.skipUnless(can_symlink(), 'Needs symlinks')
    def test_broken_symlink_in_existing_venv(self):
        """
        Test creating a venv when a stale venv with broken symlinks exists.
        """
        bindir = os.path.join(self.env_dir, self.bindir)
        os.makedirs(bindir)
        python = os.path.join(bindir, 'python3')
        os.symlink('/path/to/deleted/env/bin/python3', python)
        self.assertTrue(os.path.islink(python))
        self.assertFalse(os.path.exists(python))

        builder = venv.EnvBuilder(with_pip=False, symlinks=True)
        self.run_with_capture(builder.create, self.env_dir)
        self.assertTrue(os.path.islink(python))
        self.assertTrue(os.path.exists(python))

        rmtree(self.env_dir)
        os.makedirs(bindir)
        os.symlink('/path/to/deleted/env/bin/python3', python)
        builder = venv.EnvBuilder(with_pip=False, symlinks=False)
        self.run_with_capture(builder.create, self.env_dir)
        self.assertFalse(os.path.islink(python))
        self.assertTrue(os.path.exists(python))

    @requireVenvCreate
    def test_multiprocessing(self):
        """
        Test that the multiprocessing is able to spawn.
        """
        # bpo-36342: Instantiation of a Pool object imports the
        # multiprocessing.synchronize module. Skip the test if this module
        # cannot be imported.
        skip_if_broken_multiprocessing_synchronize()

        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir)
        out, err = check_output([self.envpy(real_env_dir=True), '-c',
            'from multiprocessing import Pool; '
            'pool = Pool(1); '
            'print(pool.apply_async("Python".lower).get(3)); '
            'pool.terminate()'])
        self.assertEqual(out.strip(), "python".encode())

    @requireVenvCreate
    def test_multiprocessing_recursion(self):
        """
        Test that the multiprocessing is able to spawn itself
        """
        skip_if_broken_multiprocessing_synchronize()

        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir)
        script = os.path.join(TEST_HOME_DIR, '_test_venv_multiprocessing.py')
        subprocess.check_call([self.envpy(real_env_dir=True), "-I", script])

    @unittest.skipIf(os.name == 'nt', 'not relevant on Windows')
    def test_deactivate_with_strict_bash_opts(self):
        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash required for this test")
        rmtree(self.env_dir)
        builder = venv.EnvBuilder(clear=True)
        builder.create(self.env_dir)
        activate = os.path.join(self.env_dir, self.bindir, "activate")
        test_script = os.path.join(self.env_dir, "test_strict.sh")
        with open(test_script, "w") as f:
            f.write("set -euo pipefail\n"
                    f"source {activate}\n"
                    "deactivate\n")
        out, err = check_output([bash, test_script])
        self.assertEqual(out, "".encode())
        self.assertEqual(err, "".encode())

    # gh-149701: Test exit code is zero even when hashing is disabled
    @unittest.skipIf(os.name == 'nt', 'not relevant on Windows')
    def test_deactivate_with_strict_bash_opts_and_hashing_disabled(self):
        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash required for this test")
        rmtree(self.env_dir)
        builder = venv.EnvBuilder(clear=True)
        builder.create(self.env_dir)
        activate = os.path.join(self.env_dir, self.bindir, "activate")
        test_script = os.path.join(self.env_dir, "test_hash_disabled.sh")
        with open(test_script, "w") as f:
            f.write("set -euo pipefail\n"
                    "set +h\n"  # disable hashing
                    f"source {activate}\n"
                    "deactivate")
        out, err = check_output([bash, test_script])
        self.assertEqual(out, "".encode())
        self.assertEqual(err, "".encode())


    @unittest.skipUnless(sys.platform == 'darwin', 'only relevant on macOS')
    def test_macos_env(self):
        rmtree(self.env_dir)
        builder = venv.EnvBuilder()
        builder.create(self.env_dir)

        out, err = check_output([self.envpy(real_env_dir=True), '-c',
            'import os; print("__PYVENV_LAUNCHER__" in os.environ)'])
        self.assertEqual(out.strip(), 'False'.encode())

    def test_pathsep_error(self):
        """
        Test that venv creation fails when the target directory contains
        the path separator.
        """
        rmtree(self.env_dir)
        bad_itempath = self.env_dir + os.pathsep
        self.assertRaises(ValueError, venv.create, bad_itempath)
        self.assertRaises(ValueError, venv.create, FakePath(bad_itempath))

    def test_line_break_error(self):
        """
        Test that venv creation fails when the target directory contains
        a line break.
        """
        rmtree(self.env_dir)
        for line_break in '\n', '\r':
            with self.subTest(line_break=line_break):
                bad_itempath = f'{self.env_dir}{line_break}x'
                self.assertRaises(ValueError, venv.create, bad_itempath)
                self.assertRaises(ValueError, venv.create,
                                  FakePath(bad_itempath))

    @unittest.skipIf(os.name == 'nt', 'not relevant on Windows')
    @requireVenvCreate
    def test_zippath_from_non_installed_posix(self):
        """
        Test that when create venv from non-installed python, the zip path
        value is as expected.
        """
        rmtree(self.env_dir)
        # First try to create a non-installed python. It's not a real full
        # functional non-installed python, but enough for this test.
        platlibdir = sys.platlibdir
        non_installed_dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(rmtree, non_installed_dir)
        bindir = os.path.join(non_installed_dir, self.bindir)
        os.mkdir(bindir)
        python_exe = os.path.basename(sys.executable)
        shutil.copy2(sys.executable, os.path.join(bindir, python_exe))
        if sys.platform == 'cygwin':
            # Copy libpython DLL
            exe_path = os.path.dirname(sys.executable)
            libpython_dll = sysconfig.get_config_var('DLLLIBRARY')
            shutil.copy2(os.path.join(exe_path, libpython_dll),
                         os.path.join(bindir, libpython_dll))
        libdir = os.path.join(non_installed_dir, platlibdir, self.lib[1])
        os.makedirs(libdir)
        landmark = os.path.join(libdir, "os.py")
        abi_thread = "t" if sysconfig.get_config_var("Py_GIL_DISABLED") else ""
        stdlib_zip = f"python{sys.version_info.major}{sys.version_info.minor}{abi_thread}"
        zip_landmark = os.path.join(non_installed_dir,
                                    platlibdir,
                                    stdlib_zip)
        additional_pythonpath_for_non_installed = []

        # Copy stdlib files to the non-installed python so venv can
        # correctly calculate the prefix.
        for eachpath in sys.path:
            if eachpath.endswith(".zip"):
                if os.path.isfile(eachpath):
                    shutil.copyfile(
                        eachpath,
                        os.path.join(non_installed_dir, platlibdir))
            elif os.path.isfile(os.path.join(eachpath, "os.py")):
                names = os.listdir(eachpath)
                ignored_names = copy_python_src_ignore(eachpath, names)
                for name in names:
                    if name in ignored_names:
                        continue
                    if name == "site-packages":
                        continue
                    fn = os.path.join(eachpath, name)
                    if os.path.isfile(fn):
                        shutil.copy(fn, libdir)
                    elif os.path.isdir(fn):
                        shutil.copytree(fn, os.path.join(libdir, name),
                                        ignore=copy_python_src_ignore)
            else:
                additional_pythonpath_for_non_installed.append(
                    eachpath)
        cmd = [os.path.join(non_installed_dir, self.bindir, python_exe),
               "-m",
               "venv",
               "--without-pip",
               "--without-scm-ignore-files",
               self.env_dir]
        # Our fake non-installed python is not fully functional because
        # it cannot find the extensions. Set PYTHONPATH so it can run the
        # venv module correctly.
        pythonpath = os.pathsep.join(
            additional_pythonpath_for_non_installed)
        # For python built with shared enabled. We need to set
        # LD_LIBRARY_PATH so the non-installed python can find and link
        # libpython.so
        ld_library_path = sysconfig.get_config_var("LIBDIR")
        if not ld_library_path or sysconfig.is_python_build():
            ld_library_path = os.path.abspath(os.path.dirname(sys.executable))
        if sys.platform == 'darwin':
            ld_library_path_env = "DYLD_LIBRARY_PATH"
        else:
            ld_library_path_env = "LD_LIBRARY_PATH"
        child_env = {
                "PYTHONPATH": pythonpath,
                ld_library_path_env: ld_library_path,
        }
        if asan_options := os.environ.get("ASAN_OPTIONS"):
            # prevent https://github.com/python/cpython/issues/104839
            child_env["ASAN_OPTIONS"] = asan_options
        subprocess.check_call(cmd, env=child_env)
        # Now check the venv created from the non-installed python has
        # correct zip path in pythonpath.
        target_python = os.path.join(self.env_dir, self.bindir, python_exe)
        cmd = [target_python, '-S', '-c', 'import sys; print(sys.path)']
        out, err = check_output(cmd)
        self.assertTrue(zip_landmark.encode() in out)

    @requireVenvCreate
    def test_activate_shell_script_has_no_dos_newlines(self):
        """
        Test that the `activate` shell script contains no CR LF.
        This is relevant for Cygwin, as the Windows build might have
        converted line endings accidentally.
        """
        venv_dir = pathlib.Path(self.env_dir)
        rmtree(venv_dir)
        [[scripts_dir], *_] = self.ENV_SUBDIRS
        script_path = venv_dir / scripts_dir / "activate"
        venv.create(venv_dir)
        with open(script_path, 'rb') as script:
            for i, line in enumerate(script, 1):
                error_message = f"CR LF found in line {i}"
                self.assertNotEndsWith(line, b'\r\n', error_message)

    @requireVenvCreate
    def test_scm_ignore_files_git(self):
        """
        Test that a .gitignore file is created when "git" is specified.
        The file should contain a `*\n` line.
        """
        self.run_with_capture(venv.create, self.env_dir,
                              scm_ignore_files={'git'})
        file_lines = self.get_text_file_contents('.gitignore').splitlines()
        self.assertIn('*', file_lines)

    @requireVenvCreate
    def test_create_scm_ignore_files_multiple(self):
        """
        Test that ``scm_ignore_files`` can work with multiple SCMs.
        """
        bzrignore_name = ".bzrignore"
        contents = "# For Bazaar.\n*\n"

        class BzrEnvBuilder(venv.EnvBuilder):
            def create_bzr_ignore_file(self, context):
                gitignore_path = os.path.join(context.env_dir, bzrignore_name)
                with open(gitignore_path, 'w', encoding='utf-8') as file:
                    file.write(contents)

        builder = BzrEnvBuilder(scm_ignore_files={'git', 'bzr'})
        self.run_with_capture(builder.create, self.env_dir)

        gitignore_lines = self.get_text_file_contents('.gitignore').splitlines()
        self.assertIn('*', gitignore_lines)

        bzrignore = self.get_text_file_contents(bzrignore_name)
        self.assertEqual(bzrignore, contents)

    @requireVenvCreate
    def test_create_scm_ignore_files_empty(self):
        """
        Test that no default ignore files are created when ``scm_ignore_files``
        is empty.
        """
        # scm_ignore_files is set to frozenset() by default.
        self.run_with_capture(venv.create, self.env_dir)
        with self.assertRaises(FileNotFoundError):
            self.get_text_file_contents('.gitignore')

        self.assertIn("--without-scm-ignore-files",
                      self.get_text_file_contents('pyvenv.cfg'))

    @requireVenvCreate
    def test_cli_with_scm_ignore_files(self):
        """
        Test that default SCM ignore files are created by default via the CLI.
        """
        self.run_with_capture(venv.main, ['--without-pip', self.env_dir])

        gitignore_lines = self.get_text_file_contents('.gitignore').splitlines()
        self.assertIn('*', gitignore_lines)

    @requireVenvCreate
    def test_cli_without_scm_ignore_files(self):
        """
        Test that ``--without-scm-ignore-files`` doesn't create SCM ignore files.
        """
        args = ['--without-pip', '--without-scm-ignore-files', self.env_dir]
        self.run_with_capture(venv.main, args)

        with self.assertRaises(FileNotFoundError):
            self.get_text_file_contents('.gitignore')

    def test_venv_same_path(self):
        same_path = venv.EnvBuilder._same_path
        if sys.platform == 'win32':
            # Case-insensitive, and handles short/long names
            tests = [
                (True, TESTFN, TESTFN),
                (True, TESTFN.lower(), TESTFN.upper()),
            ]
            import _winapi
            # ProgramFiles is the most reliable path that will have short/long
            progfiles = os.getenv('ProgramFiles')
            if progfiles:
                tests = [
                    *tests,
                    (True, progfiles, progfiles),
                    (True, _winapi.GetShortPathName(progfiles), _winapi.GetLongPathName(progfiles)),
                ]
        else:
            # Just a simple case-sensitive comparison
            tests = [
                (True, TESTFN, TESTFN),
                (False, TESTFN.lower(), TESTFN.upper()),
            ]
        for r, path1, path2 in tests:
            with self.subTest(f"{path1}-{path2}"):
                if r:
                    self.assertTrue(same_path(path1, path2))
                else:
                    self.assertFalse(same_path(path1, path2))

    # gh-126084: venvwlauncher should run pythonw, not python
    @requireVenvCreate
    @unittest.skipUnless(os.name == 'nt', 'only relevant on Windows')
    def test_venvwlauncher(self):
        """
        Test that the GUI launcher runs the GUI python.
        """
        rmtree(self.env_dir)
        venv.create(self.env_dir)
        exename = self.exe
        # Retain the debug suffix if present
        if "python" in exename and not "pythonw" in exename:
            exename = exename.replace("python", "pythonw")
        envpyw = os.path.join(self.env_dir, self.bindir, exename)
        try:
            subprocess.check_call([envpyw, "-c", "import fnmatch, sys; "
                "assert fnmatch.fnmatch(sys._base_executable, '**/pythonw*.exe')"])
        except subprocess.CalledProcessError:
            self.fail("venvwlauncher.exe did not run pythonw.exe")


@requireVenvCreate
class EnsurePipTest(BaseTest):
    """Test venv module installation of pip."""
    def assert_pip_not_installed(self):
        out, err = check_output([self.envpy(real_env_dir=True), '-c',
            'try:\n import pip\nexcept ImportError:\n print("OK")'])
        # We force everything to text, so unittest gives the detailed diff
        # if we get unexpected results
        err = err.decode("latin-1") # Force to text, prevent decoding errors
        self.assertEqual(err, "")
        out = out.decode("latin-1") # Force to text, prevent decoding errors
        self.assertEqual(out.strip(), "OK")


    def test_no_pip_by_default(self):
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir)
        self.assert_pip_not_installed()

    def test_explicit_no_pip(self):
        rmtree(self.env_dir)
        self.run_with_capture(venv.create, self.env_dir, with_pip=False)
        self.assert_pip_not_installed()

    def test_devnull(self):
        # Fix for issue #20053 uses os.devnull to force a config file to
        # appear empty. However http://bugs.python.org/issue20541 means
        # that doesn't currently work properly on Windows. Once that is
        # fixed, the "win_location" part of test_with_pip should be restored
        with open(os.devnull, "rb") as f:
            self.assertEqual(f.read(), b"")

        self.assertTrue(os.path.exists(os.devnull))

    def do_test_with_pip(self, system_site_packages):
        rmtree(self.env_dir)
        os.mkdir(self.env_dir)
        # Both ensurepip and its pip subprocess run with the venv as cwd.
        for name in ('ensurepip.py', 'subprocess.py'):
            pathlib.Path(self.env_dir, name).write_text(
                'raise AssertionError(__file__)\n', encoding='utf-8')
        with EnvironmentVarGuard() as envvars:
            envvars["PYTHONSAFEPATH"] = ""
            # pip's cross-version compatibility may trigger deprecation
            # warnings in current versions of Python. Ensure related
            # environment settings don't cause venv to fail.
            envvars["PYTHONWARNINGS"] = "ignore"
            # ensurepip is different enough from a normal pip invocation
            # that we want to ensure it ignores the normal pip environment
            # variable settings. We set PIP_NO_INSTALL here specifically
            # to check that ensurepip (and hence venv) ignores it.
            # See http://bugs.python.org/issue19734
            envvars["PIP_NO_INSTALL"] = "1"
            # Also check that we ignore the pip configuration file
            # See http://bugs.python.org/issue20053
            with tempfile.TemporaryDirectory() as home_dir:
                envvars["HOME"] = home_dir
                bad_config = "[global]\nno-install=1"
                # Write to both config file names on all platforms to reduce
                # cross-platform variation in test code behaviour
                win_location = ("pip", "pip.ini")
                posix_location = (".pip", "pip.conf")
                # Skips win_location due to http://bugs.python.org/issue20541
                for dirname, fname in (posix_location,):
                    dirpath = os.path.join(home_dir, dirname)
                    os.mkdir(dirpath)
                    fpath = os.path.join(dirpath, fname)
                    with open(fpath, 'w') as f:
                        f.write(bad_config)

                # Actually run the create command with all that unhelpful
                # config in place to ensure we ignore it
                with self.nicer_error():
                    self.run_with_capture(venv.create, self.env_dir,
                                          system_site_packages=system_site_packages,
                                          with_pip=True)
        # Ensure pip is available in the virtual environment
        # Ignore DeprecationWarning since pip code is not part of Python
        out, err = check_output([self.envpy(real_env_dir=True),
               '-W', 'ignore::DeprecationWarning',
               '-W', 'ignore::ImportWarning', '-I',
               '-m', 'pip', '--version'])
        # We force everything to text, so unittest gives the detailed diff
        # if we get unexpected results
        err = err.decode("latin-1") # Force to text, prevent decoding errors
        self.assertEqual(err, "")
        out = out.decode("latin-1") # Force to text, prevent decoding errors
        expected_version = "pip {}".format(ensurepip.version())
        self.assertStartsWith(out, expected_version)
        env_dir = os.fsencode(self.env_dir).decode("latin-1")
        self.assertIn(env_dir, out)

        # http://bugs.python.org/issue19728
        # Check the private uninstall command provided for the Windows
        # installers works (at least in a virtual environment)
        with EnvironmentVarGuard() as envvars:
            with self.nicer_error():
                # It seems ensurepip._uninstall calls subprocesses which do not
                # inherit the interpreter settings.
                envvars["PYTHONWARNINGS"] = "ignore"
                out, err = check_output([self.envpy(real_env_dir=True),
                    '-W', 'ignore::DeprecationWarning',
                    '-W', 'ignore::ImportWarning', '-I',
                    '-m', 'ensurepip._uninstall'])
        # We force everything to text, so unittest gives the detailed diff
        # if we get unexpected results
        err = err.decode("latin-1") # Force to text, prevent decoding errors
        # Ignore the warning:
        #   "The directory '$HOME/.cache/pip/http' or its parent directory
        #    is not owned by the current user and the cache has been disabled.
        #    Please check the permissions and owner of that directory. If
        #    executing pip with sudo, you may want sudo's -H flag."
        # where $HOME is replaced by the HOME environment variable.
        err = re.sub("^(WARNING: )?The directory .* or its parent directory "
                     "is not owned or is not writable by the current user.*$", "",
                     err, flags=re.MULTILINE)
        # Ignore warning about missing optional module:
        try:
            import ssl  # noqa: F401
        except ImportError:
            err = re.sub(
                "^WARNING: Disabling truststore since ssl support is missing$",
                "",
                err, flags=re.MULTILINE)
        self.assertEqual(err.rstrip(), "")
        # Being fairly specific regarding the expected behaviour for the
        # initial bundling phase in Python 3.4. If the output changes in
        # future pip versions, this test can likely be relaxed further.
        out = out.decode("latin-1") # Force to text, prevent decoding errors
        self.assertIn("Successfully uninstalled pip", out)
        # Check pip is now gone from the virtual environment. This only
        # applies in the system_site_packages=False case, because in the
        # other case, pip may still be available in the system site-packages
        if not system_site_packages:
            self.assert_pip_not_installed()

    @contextlib.contextmanager
    def nicer_error(self):
        """
        Capture output from a failed subprocess for easier debugging.

        The output this handler produces can be a little hard to read,
        but at least it has all the details.
        """
        try:
            yield
        except subprocess.CalledProcessError as exc:
            out = (exc.output or b'').decode(errors="replace")
            err = (exc.stderr or b'').decode(errors="replace")
            self.fail(
                f"{exc}\n\n"
                f"**Subprocess Output**\n{out}\n\n"
                f"**Subprocess Error**\n{err}"
            )

    @requires_venv_with_pip()
    @requires_resource('cpu')
    def test_with_pip(self):
        self.do_test_with_pip(False)
        self.do_test_with_pip(True)


if __name__ == "__main__":
    unittest.main()
