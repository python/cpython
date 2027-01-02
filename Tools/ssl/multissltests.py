#!./python
"""Run Python tests against multiple installations of cryptography libraries

The script

  (1) downloads the tar bundle
  (2) extracts it to ./src
  (3) compiles the relevant library
  (4) installs that library into ../multissl/$LIB/$VERSION/
  (5) forces a recompilation of Python modules using the
      header and library files from ../multissl/$LIB/$VERSION/
  (6) runs Python's test suite

The script must be run with Python's build directory as current working
directory.

The script uses LD_RUN_PATH, LD_LIBRARY_PATH, CPPFLAGS and LDFLAGS to bend
search paths for header files and shared libraries. It's known to work on
Linux with GCC and clang.

(c) 2013-2017 Christian Heimes <christian@python.org>
"""
import argparse
import datetime as dt
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
from textwrap import dedent
from urllib.error import HTTPError
from urllib.request import urlopen

log = logging.getLogger("multissl")

OPENSSL_OLD_VERSIONS = [
    "1.1.1w",
    "3.0.22",
    "3.1.8",
    "3.2.6",
    "3.3.7",
    "3.4.8",
    "3.6.5",
]

OPENSSL_RECENT_VERSIONS = [
    "3.5.10",
    "4.0.4",
    # Also add new versions to .github/workflows/build.yml.
]

LIBRESSL_OLD_VERSIONS = [
]

LIBRESSL_RECENT_VERSIONS = [
]

AWSLC_RECENT_VERSIONS = [
    "5.15.0",
]

# store files in ../multissl
HERE = os.path.dirname(os.path.abspath(__file__))
PYTHONROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
MULTISSL_DIR = os.path.abspath(os.path.join(PYTHONROOT, '..', 'multissl'))


parser = argparse.ArgumentParser(
    prog='multissl',
    description=(
        "Run CPython tests with multiple cryptography libraries/versions."
    ),
)
parser.add_argument(
    '--debug',
    action='store_true',
    help="Enable debug logging",
)
parser.add_argument(
    '--disable-ancient',
    action='store_true',
    help="Don't test OpenSSL and LibreSSL versions without upstream support",
)
parser.add_argument(
    '--openssl',
    nargs='+',
    default=(),
    help=(
        f"OpenSSL versions, defaults to '{OPENSSL_RECENT_VERSIONS}' "
        f"(ancient: '{OPENSSL_OLD_VERSIONS}') if no "
        "OpenSSL and LibreSSL versions are given."
    )
)
parser.add_argument(
    '--libressl',
    nargs='+',
    default=(),
    help=(
        f"LibreSSL versions, defaults to '{LIBRESSL_RECENT_VERSIONS}' "
        f"(ancient: '{LIBRESSL_OLD_VERSIONS}') if no "
        "OpenSSL and LibreSSL versions are given."
    )
)
parser.add_argument(
    '--aws-lc',
    # Soft-deprecated alias
    '--awslc',
    dest='awslc',
    nargs='+',
    default=(),
    help=(
        f"AWS-LC versions, defaults to '{AWSLC_RECENT_VERSIONS}' "
        f"if no crypto library versions are given."
    )
)
parser.add_argument(
    '--tests',
    nargs='*',
    default=(),
    help="Python tests to run, defaults to all SSL related tests.",
)
parser.add_argument(
    '--base-directory',
    default=MULTISSL_DIR,
    help="Base directory for crypto library sources and builds."
)
parser.add_argument(
    '--no-network',
    action='store_false',
    dest='network',
    help="Disable network tests."
)
parser.add_argument(
    '--steps',
    choices=['library', 'modules', 'tests', 'fips'],
    default='tests',
    help=(
        "Which steps to perform. 'library' downloads and compiles a crypto"
        "library. 'module' also compiles Python modules. 'tests' builds "
        "all and runs the test suite. 'fips' only prints the environment "
        "variables (KEY=value lines) that enable the OpenSSL 3.x+ FIPS "
        "provider for the given library."
    )
)
parser.add_argument(
    '--system',
    default='',
    help="Override the automatic system type detection."
)
parser.add_argument(
    '--force',
    action='store_true',
    dest='force',
    help="Force build and installation."
)
parser.add_argument(
    '--keep-sources',
    action='store_true',
    dest='keep_sources',
    help="Keep original sources for debugging."
)
parser.add_argument(
    '--tsan',
    action='store_true',
    dest='tsan',
    help="Build with thread sanitizer. (Disables fips in OpenSSL 3.x)."
)


class AbstractBuilder:
    library = None
    url_templates = None
    src_template = None
    build_template = None
    depend_target = None
    install_target = 'install'
    if hasattr(os, 'process_cpu_count'):
        jobs = os.process_cpu_count()
    else:
        jobs = os.cpu_count()

    module_files = (
        os.path.join(PYTHONROOT, "Modules/_ssl.c"),
        os.path.join(PYTHONROOT, "Modules/_hashopenssl.c"),
        # regenerate Modules/_ssl_data.h
        os.path.join(PYTHONROOT, "Tools/ssl/make_ssl_data.py"),
    )
    module_libs = ("_ssl", "_hashlib")

    def __init__(self, version, args):
        self.version = version
        self.args = args
        # installation directory
        self.install_dir = os.path.join(
            os.path.join(args.base_directory, self.library.lower()), version
        )
        # source file
        self.src_dir = os.path.join(args.base_directory, 'src')
        self.src_file = os.path.join(
            self.src_dir, self.src_template.format(version))
        # build directory (removed after install)
        self.build_dir = os.path.join(
            self.src_dir, self.build_template.format(version))
        self.system = args.system

    def __str__(self):
        return f"<{self.__class__.__name__} for {self.version}>"

    def __eq__(self, other):
        if not isinstance(other, AbstractBuilder):
            return NotImplemented
        return (
            self.library == other.library
            and self.version == other.version
        )

    def __hash__(self):
        return hash((self.library, self.version))

    @property
    def short_version(self):
        """Short version for OpenSSL download URL"""
        return None

    @property
    def openssl_cli(self):
        """openssl CLI binary"""
        return os.path.join(self.install_dir, "bin", "openssl")

    @property
    def openssl_version(self):
        """output of 'bin/openssl version'"""
        cmd = [self.openssl_cli, "version"]
        return self._subprocess_output(cmd)

    @property
    def pyssl_version(self):
        """Value of ssl.OPENSSL_VERSION"""
        cmd = [
            sys.executable,
            '-c', 'import ssl; print(ssl.OPENSSL_VERSION)'
        ]
        return self._subprocess_output(cmd)

    @property
    def include_dir(self):
        return os.path.join(self.install_dir, "include")

    @property
    def lib_dir(self):
        return os.path.join(self.install_dir, "lib")

    @property
    def has_openssl(self):
        return os.path.isfile(self.openssl_cli)

    @property
    def has_src(self):
        return os.path.isfile(self.src_file)

    def _subprocess_call(self, cmd, env=None, **kwargs):
        log.debug(f"Call '{' '.join(cmd)}'")
        return subprocess.check_call(cmd, env=env, **kwargs)

    def _subprocess_output(self, cmd, env=None, **kwargs):
        log.debug(f"Call '{' '.join(cmd)}'")
        if env is None:
            env = os.environ.copy()
            env["LD_LIBRARY_PATH"] = self.lib_dir
        out = subprocess.check_output(cmd, env=env, text=True, **kwargs)
        return out.strip()

    def _download_src(self):
        """Download sources"""
        os.makedirs(os.path.dirname(self.src_file), exist_ok=True)
        data = None
        for url_template in self.url_templates:
            url = url_template.format(v=self.version, s=self.short_version)
            log.info(f"Downloading from {url}")
            try:
                with urlopen(url) as req:
                    # KISS, read all, write all
                    data = req.read()
            except HTTPError as e:
                log.error(
                    f"Download from {url} has from failed: {e}"
                )
            else:
                log.info(f"Successfully downloaded from {url}")
                break
        if data is None:
            raise ValueError("All download URLs have failed")
        log.info(f"Storing {self.src_file}")
        with open(self.src_file, "wb") as f:
            f.write(data)

    def _unpack_src(self):
        """Unpack tar.gz bundle"""
        # cleanup
        if os.path.isdir(self.build_dir):
            shutil.rmtree(self.build_dir)
        os.makedirs(self.build_dir)

        name = self.build_template.format(self.version)
        base = name + '/'
        with tarfile.open(self.src_file) as tf:
            # force extraction into build dir
            members = tf.getmembers()
            for member in list(members):
                if member.name == name:
                    members.remove(member)
                elif not member.name.startswith(base):
                    raise ValueError(member.name, base)
                member.name = member.name[len(base):].lstrip('/')
            log.info(f"Unpacking files to {self.build_dir}")
            tf.extractall(self.build_dir, members, filter='data')

    def _build_src(self, config_args=()):
        """Now build openssl"""
        log.info(f"Running build in {self.build_dir}")
        cwd = self.build_dir
        if self.args.tsan:
            config_args += ("-fsanitize=thread",)
        cmd = [
            "./config", *config_args,
            "shared", "--debug",
            f"--prefix={self.install_dir}"
        ]
        # cmd.extend(["no-deprecated", "--api=1.1.0"])
        env = os.environ.copy()
        # set rpath
        env["LD_RUN_PATH"] = self.lib_dir
        if self.system:
            env['SYSTEM'] = self.system
        self._subprocess_call(cmd, cwd=cwd, env=env)
        if self.depend_target:
            self._subprocess_call(
                ["make", "-j1", self.depend_target], cwd=cwd, env=env
            )
        self._subprocess_call(["make", f"-j{self.jobs}"], cwd=cwd, env=env)

    def _make_install(self):
        self._subprocess_call(
            ["make", "-j1", self.install_target],
            cwd=self.build_dir
        )
        self._post_install()
        if not self.args.keep_sources:
            shutil.rmtree(self.build_dir)

    def _post_install(self):
        pass

    def install(self):
        log.info(self.openssl_cli)
        if not self.has_openssl or self.args.force:
            if not self.has_src:
                self._download_src()
            else:
                log.debug(f"Already has src {self.src_file}")
            self._unpack_src()
            self._build_src()
            self._make_install()
        else:
            log.info(f"Already has installation {self.install_dir}")
        # validate installation
        version = self.openssl_version
        if self.version not in version:
            raise ValueError(version)

    def recompile_pymods(self):
        log.warning(f"Using build from {self.build_dir}")
        # force a rebuild of all modules that use OpenSSL APIs
        for fname in self.module_files:
            os.utime(fname, None)
        # remove all build artefacts
        for root, dirs, files in os.walk('build'):
            for filename in files:
                if filename.startswith(self.module_libs):
                    os.unlink(os.path.join(root, filename))

        # overwrite header and library search paths
        env = os.environ.copy()
        env["CPPFLAGS"] = f"-I{self.include_dir}"
        env["LDFLAGS"] = f"-L{self.lib_dir}"
        # set rpath
        env["LD_RUN_PATH"] = self.lib_dir

        log.info("Rebuilding Python modules")
        cmd = [
            "make",
            f"OPENSSL_INCLUDE_DIR={self.include_dir}",
            "sharedmods",
            "checksharedmods",
        ]
        self._subprocess_call(cmd, env=env)
        self.check_imports()

    def check_imports(self):
        cmd = [sys.executable, "-c", "import _ssl; import _hashlib"]
        self._subprocess_call(cmd)

    def check_pyssl(self):
        version = self.pyssl_version
        if self.version not in version:
            raise ValueError(version)

    def fips_env(self):
        raise ValueError(f"FIPS is not supported for {self}")

    def run_python_tests(self, tests, network=True):
        if not tests:
            cmd = [
                sys.executable,
                os.path.join(PYTHONROOT, 'Lib/test/ssltests.py'),
                '-j0'
            ]
        else:
            cmd = [sys.executable, '-m', 'test', '-j0']
        if network:
            cmd.extend(['-u', 'network', '-u', 'urlfetch'])
        cmd.extend(['-w', '-r'])
        cmd.extend(tests)
        self._subprocess_call(cmd, stdout=None)


class BuildOpenSSL(AbstractBuilder):
    library = "OpenSSL"
    url_templates = (
        "https://github.com/openssl/openssl/releases/download/openssl-{v}/openssl-{v}.tar.gz",
        "https://www.openssl.org/source/openssl-{v}.tar.gz",
        "https://www.openssl.org/source/old/{s}/openssl-{v}.tar.gz"
    )
    src_template = "openssl-{}.tar.gz"
    build_template = "openssl-{}"
    # only install software, skip docs
    install_target = 'install_sw'
    depend_target = 'depend'

    def _post_install(self):
        if self.version.startswith("3."):
            self._post_install_3xx()
        elif self.version.startswith("4."):
            self._post_install_4xx()

    def _build_src(self, config_args=()):
        if self.version.startswith(("3.", "4.")):
            config_args += ("enable-fips",)
        super()._build_src(config_args)

    def _post_install_3xx(self):
        # create ssl/ subdir with example configs
        # Install FIPS module
        self._subprocess_call(
            ["make", "-j1", "install_ssldirs", "install_fips"],
            cwd=self.build_dir
        )
        if not os.path.isdir(self.lib_dir):
            # 3.0.0-beta2 uses lib64 on 64 bit platforms
            lib64 = self.lib_dir + "64"
            os.symlink(lib64, self.lib_dir)

    def _post_install_4xx(self):
        self._post_install_3xx()

    def fips_env(self):
        """Create an OpenSSL config that activates the FIPS provider
        and return environment variables to be appended to $GITHUB_ENV"""
        if not self.version.startswith(("3.", "4.")):
            return super().fips_env()
        modules_dir = os.path.join(self.lib_dir, "ossl-modules")
        fips_module = os.path.join(modules_dir, "fips.so")
        ssl_dir = os.path.join(self.install_dir, "ssl")
        fipsmodule_cnf = os.path.join(ssl_dir, "fipsmodule.cnf")
        fips_cnf = os.path.join(ssl_dir, "openssl-fips.cnf")
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = self.lib_dir
        self._subprocess_call(
            [
                self.openssl_cli, "fipsinstall",
                "-out", fipsmodule_cnf,
                "-module", fips_module,
            ],
            env=env,
            stdout=sys.stderr,  # stdout is reserved for KEY=value output
        )
        with open(fips_cnf, "w", encoding="utf-8") as f:
            f.write(dedent(f"""\
                config_diagnostics = 1
                openssl_conf = openssl_init

                .include {fipsmodule_cnf}

                [openssl_init]
                providers = provider_sect
                alg_section = algorithm_sect

                [provider_sect]
                fips = fips_sect
                base = base_sect
                default = default_sect

                [base_sect]
                activate = 1

                [default_sect]
                activate = 1

                [algorithm_sect]
                default_properties = fips=yes
            """))
        return {
            "OPENSSL_CONF": fips_cnf,
            "OPENSSL_MODULES": modules_dir,
        }

    @property
    def short_version(self):
        """Short version for OpenSSL download URL"""
        mo = re.search(r"^(\d+)\.(\d+)\.(\d+)", self.version)
        parsed = tuple(int(m) for m in mo.groups())
        if parsed < (1, 0, 0):
            return "0.9.x"
        if parsed >= (3, 0, 0):
            # OpenSSL 3.0.0 -> /old/3.0/
            parsed = parsed[:2]
        return ".".join(str(i) for i in parsed)


class BuildLibreSSL(AbstractBuilder):
    library = "LibreSSL"
    url_templates = (
        "https://ftp.openbsd.org/pub/OpenBSD/LibreSSL/libressl-{v}.tar.gz",
    )
    src_template = "libressl-{}.tar.gz"
    build_template = "libressl-{}"


class BuildAWSLC(AbstractBuilder):
    library = "AWS-LC"
    url_templates = (
        "https://github.com/aws/aws-lc/archive/refs/tags/v{v}.tar.gz",
    )
    src_template = "aws-lc-{}.tar.gz"
    build_template = "aws-lc-{}"

    def _build_src(self, config_args=()):
        cwd = self.build_dir
        log.info(f"Running build in {cwd}")
        env = os.environ.copy()
        env["LD_RUN_PATH"] = self.lib_dir # set rpath
        if self.system:
            env['SYSTEM'] = self.system
        cmd = [
            "cmake",
            "-DCMAKE_BUILD_TYPE=RelWithDebInfo",
            f"-DCMAKE_PREFIX_PATH={self.install_dir}",
            f"-DCMAKE_INSTALL_PREFIX={self.install_dir}",
            "-DBUILD_SHARED_LIBS=ON",
            "-DBUILD_TESTING=OFF",
            "-DFIPS=OFF",
        ]
        self._subprocess_call(cmd, cwd=cwd, env=env)
        self._subprocess_call(["make", f"-j{self.jobs}"], cwd=cwd, env=env)


def configure_make():
    if not os.path.isfile('Makefile'):
        log.info('Running ./configure')
        subprocess.check_call([
            './configure', '--config-cache', '--quiet',
            '--with-pydebug'
        ])

    log.info('Running make')
    subprocess.check_call(['make', '--quiet'])


def main():
    args = parser.parse_args()
    if not args.openssl and not args.libressl and not args.awslc:
        args.openssl = list(OPENSSL_RECENT_VERSIONS)
        args.libressl = list(LIBRESSL_RECENT_VERSIONS)
        args.awslc = list(AWSLC_RECENT_VERSIONS)
        if not args.disable_ancient:
            args.openssl.extend(OPENSSL_OLD_VERSIONS)
            args.libressl.extend(LIBRESSL_OLD_VERSIONS)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="*** %(levelname)s %(message)s"
    )

    start = dt.datetime.now()

    if args.steps in {'modules', 'tests'}:
        for name in ['Makefile.pre.in', 'Modules/_ssl.c']:
            if not os.path.isfile(os.path.join(PYTHONROOT, name)):
                parser.error(
                    "Must be executed from CPython build dir"
                )
        if not os.path.samefile('python', sys.executable):
            parser.error(
                "Must be executed with ./python from CPython build dir"
            )
        # check for configure and run make
        configure_make()

    # download and register builder
    builds = []
    for build_class, versions in [
        (BuildOpenSSL, args.openssl),
        (BuildLibreSSL, args.libressl),
        (BuildAWSLC, args.awslc),
    ]:
        for version in versions:
            build = build_class(version, args)
            build.install()
            builds.append(build)

    if args.steps == 'fips':
        # stdout is meant to be appended to $GITHUB_ENV
        if len(builds) != 1:
            parser.error("--steps=fips needs exactly one library version")
        for key, value in builds[0].fips_env().items():
            print(f"{key}={value}")
        return

    if args.steps in {'modules', 'tests'}:
        for build in builds:
            try:
                build.recompile_pymods()
                build.check_pyssl()
                if args.steps == 'tests':
                    build.run_python_tests(
                        tests=args.tests,
                        network=args.network,
                    )
            except Exception as e:
                log.exception("%s failed", build)
                print(f"{build} failed: {e}", file=sys.stderr)
                sys.exit(2)

    log.info(f"\n{args.steps.capitalize()} finished in {dt.datetime.now() - start}")
    print('Python: ', sys.version)
    if args.steps == 'tests':
        if args.tests:
            print('Executed Tests:', ' '.join(args.tests))
        else:
            print('Executed all SSL tests.')

    print('OpenSSL / LibreSSL / AWS-LC versions:')
    for build in builds:
        print(f"    * {build.library} {build.version}")


if __name__ == "__main__":
    main()
