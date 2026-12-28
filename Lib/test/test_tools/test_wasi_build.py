"""Tests for the WASI build script (Platforms/WASI).

These tests exercise the pure helpers of the WASI build CLI; no wasm
toolchain or network access is required.
"""

import importlib
import pathlib
import sys
import tempfile
import unittest

CHECKOUT = pathlib.Path(__file__).resolve().parents[3]
WASI_DIR = CHECKOUT / "Platforms" / "WASI"

if not WASI_DIR.is_dir():
    raise unittest.SkipTest("Platforms/WASI directory is missing")


def load_wasi_script(name):
    """Import a script from Platforms/WASI.

    The scripts import each other by bare name (``import _shared``), as they
    are run via ``python3 Platforms/WASI``; mirror that on ``sys.path``.
    """
    sys.path.insert(0, str(WASI_DIR))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(WASI_DIR))


_build = load_wasi_script("_build")
_shared = load_wasi_script("_shared")


class OpenSslConfigureArgsTests(unittest.TestCase):
    """`perl Configure` arguments must produce a no-sock, threaded OpenSSL."""

    def setUp(self):
        self.prefix = pathlib.Path("/opt/openssl")
        self.args = _build.openssl_configure_args(self.prefix)

    def test_prefix_and_libdir_are_passed_through(self):
        self.assertIn(f"--prefix={self.prefix}", self.args)
        self.assertIn(f"--openssldir={self.prefix / 'ssl'}", self.args)
        # configure's AX_CHECK_OPENSSL looks in <prefix>/lib.
        self.assertIn("--libdir=lib", self.args)

    def test_sockets_are_disabled(self):
        # wasi-libc has no AF_UNIX; OpenSSL with `sock` does not build.
        self.assertIn("no-sock", self.args)
        self.assertNotIn("sock", self.args)

    def test_threads_are_enabled(self):
        # `_ssl.c` requires OPENSSL_THREADS.
        self.assertIn("threads", self.args)
        self.assertNotIn("no-threads", self.args)

    def test_static_libs_only(self):
        for arg in ("no-shared", "no-module", "no-dso", "no-engine"):
            self.assertIn(arg, self.args)

    def test_wasi_emulation_macros_are_defined(self):
        flags = " ".join(self.args)
        for macro in _build.OPENSSL_WASI_EMULATED_MACROS:
            self.assertIn(f"-D{macro}", flags)
        self.assertIn("-D_WASI_EMULATED_MMAN", flags)
        self.assertIn("-D_WASI_EMULATED_PTHREAD", flags)

    def test_pthread_exit_header_is_included(self):
        flags = " ".join(self.args)
        self.assertIn(
            f"-include {self.prefix / _build.OPENSSL_PTHREAD_EXIT_HEADER}",
            flags,
        )


class OpenSslEnvTests(unittest.TestCase):
    """Compiler environment for the OpenSSL build."""

    def test_cc_carries_target_and_sysroot(self):
        sdk = pathlib.Path("/opt/wasi-sdk")
        env = _build.openssl_env(sdk, "wasm32-wasip3")
        self.assertEqual(
            env["CC"],
            f"{sdk / 'bin' / 'clang'} --target=wasm32-wasip3 "
            f"--sysroot={sdk / 'share' / 'wasi-sysroot'}",
        )
        self.assertEqual(env["AR"], f"{sdk / 'bin' / 'llvm-ar'}")
        self.assertEqual(env["RANLIB"], f"{sdk / 'bin' / 'llvm-ranlib'}")


class WithOpenSslArgTests(unittest.TestCase):
    """`configure` gets ``--with-openssl`` iff OpenSSL has been built."""

    def make_context(self, built):
        context = _shared.Context()
        context._host_triple = "wasm32-wasip3"
        context._wasi_sdk_path = pathlib.Path("/opt/wasi-sdk")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        context.cross_build_path = pathlib.Path(tmp.name)
        if built:
            (context.openssl_prefix / "lib").mkdir(parents=True)
            for name in ("libssl.a", "libcrypto.a"):
                (context.openssl_prefix / "lib" / name).touch()
        return context

    def test_arg_is_passed_when_openssl_is_built(self):
        context = self.make_context(built=True)
        self.assertEqual(
            _build.with_openssl_arg(context),
            [f"--with-openssl={context.openssl_prefix}"],
        )

    def test_arg_is_omitted_when_openssl_is_missing(self):
        context = self.make_context(built=False)
        self.assertEqual(_build.with_openssl_arg(context), [])

    def test_mmap_emulation_is_linked_only_with_openssl(self):
        # configure.ac already links signal/getpid/process-clocks emulations;
        # libcrypto is the only consumer of the mmap emulation.
        built = self.make_context(built=True)
        self.assertEqual(
            _build.openssl_ldflags(built), ["-lwasi-emulated-mman"]
        )
        missing = self.make_context(built=False)
        self.assertEqual(_build.openssl_ldflags(missing), [])


if __name__ == "__main__":
    unittest.main()
