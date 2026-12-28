__lazy_modules__ = [
    "argparse",
    "os",
    "pathlib",
    "_build",
    "_package",
    "_shared",
    "_test",
]

import argparse
import os
import pathlib

import _build
import _package
import _shared
import _test


def main():
    default_host_runner = (
        "{WASMTIME} run "
        # Set argv0 so that getpath.py can auto-discover the sysconfig data directory.
        "--argv0 {ARGV0} "
        # Map the checkout to / to load the stdlib from /Lib.
        "--dir {CHECKOUT}::/ "
        # For various I/O-related tests.
        "--dir /dev "
        # Flags involving --optimize, --codegen, --debug, --wasm, and --wasi can be kept
        # in a config file.
        # We are using such a file to act as defaults in case a user wants to override
        # only some of the settings themselves, make it easy to modify settings
        # post-build so that they immediately apply to the Makefile instead of having to
        # regenerate it, and allow for easy copying of the settings for anyone else who
        # may want to use them.
        "--config {WASMTIME_CONFIG_PATH}"
    )
    context = _shared.Context()

    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="subcommand")
    build = subcommands.add_parser("build", help="Build everything")
    configure_build = subcommands.add_parser(
        "configure-build-python", help="Run `configure` for the build Python"
    )
    make_build = subcommands.add_parser(
        "make-build-python", help="Run `make` for the build Python"
    )
    build_python = subcommands.add_parser(
        "build-python", help="Build the build Python"
    )
    pythoninfo_build = subcommands.add_parser(
        "pythoninfo-build", help="Display build info of the build Python"
    )
    make_openssl = subcommands.add_parser(
        "make-openssl",
        help="Download and build OpenSSL for WASI to enable the `_ssl` and "
        "`_hashlib` modules in the host/WASI build",
    )
    configure_host = subcommands.add_parser(
        "configure-host",
        help="Run `configure` for the "
        "host/WASI (pydebug builds "
        "are inferred from the build "
        "Python)",
    )
    make_host = subcommands.add_parser(
        "make-host", help="Run `make` for the host/WASI"
    )
    build_host = subcommands.add_parser(
        "build-host", help="Build the host/WASI Python"
    )
    pythoninfo_host = subcommands.add_parser(
        "pythoninfo-host", help="Display build info of the host/WASI Python"
    )
    package = subcommands.add_parser(
        "package", help="Package the host/WASI Python into an archive"
    )
    gather = subcommands.add_parser(
        "gather", help="Gather all the files for distribution"
    )
    release = subcommands.add_parser(
        "release", help="Build and package for a release"
    )
    test = subcommands.add_parser("test", help="Run the tests")
    ci_mode = test.add_mutually_exclusive_group()
    ci_mode.add_argument(
        "--fast-ci",
        action="store_const",
        dest="ci_mode",
        const="fast",
        default="fast",
        help="Run `make test` (the default)",
    )
    ci_mode.add_argument(
        "--slow-ci",
        action="store_const",
        dest="ci_mode",
        const="slow",
        help="Run `make buildbottest`",
    )
    test.add_argument(
        "--target",
        choices={"build", "dist", "archive"},
        default="build",
        help="Test the build (the default), gathered distribution, or release archive; "
        "'archive' replaces the distribution directory with the archive's contents",
    )
    test.add_argument(
        "_args",
        nargs="*",
        metavar="NAME=VALUE",
        help="Extra make variable assignments, e.g. `EXTRATESTOPTS=-u-cpu`; "
        "TESTPYTHON, TESTOPTS, and TESTRUNNER cannot be set for the "
        "'dist' and 'archive' targets",
    )
    path = subcommands.add_parser(
        "path", help="Print the path to a build or distribution directory"
    )
    path.add_argument(
        "location",
        nargs="?",
        choices=("build-python", "wasi", "dist"),
        default="wasi",
        help="Directory whose path to print",
    )
    subcommands.add_parser(
        "clean", help="Delete files and directories created by this script"
    )
    for subcommand in (
        build,
        configure_build,
        make_build,
        build_python,
        pythoninfo_build,
        make_openssl,
        configure_host,
        make_host,
        pythoninfo_host,
        build_host,
        release,
        test,
    ):
        subcommand.add_argument(
            "--quiet",
            action="store_true",
            default=False,
            dest="quiet",
            help="Redirect output from subprocesses to a log file",
        )
        subcommand.add_argument(
            "--logdir",
            type=pathlib.Path,
            default=None,
            dest="_log_path",
            metavar="LOG-DIR",
            help="Directory to store log files",
        )
    for subcommand in (
        configure_build,
        configure_host,
        build_python,
        build_host,
        make_openssl,
    ):
        subcommand.add_argument(
            "--clean",
            action="store_true",
            default=False,
            dest="clean",
            help="Delete any relevant directories before building",
        )
    for subcommand in build, configure_build, configure_host:
        subcommand.add_argument(
            "--release",
            help="Configure build for release mode",
            action="store_true",
            default=False,
        )
    for subcommand in (
        build,
        configure_build,
        configure_host,
        build_python,
        build_host,
    ):
        subcommand.add_argument(
            "_args", nargs="*", help="Extra arguments to pass to `configure`"
        )
    for subcommand in build, configure_host, build_host, release, make_openssl:
        subcommand.add_argument(
            "--wasi-sdk",
            type=pathlib.Path,
            dest="_wasi_sdk_path",
            default=None,
            metavar="WASI-SDK-PATH",
            help="Path to the WASI SDK; defaults to WASI_SDK_PATH environment variable "
            "or the appropriate version found in /opt",
        )
        subcommand.add_argument(
            "--host-runner",
            action="store",
            default=default_host_runner,
            dest="host_runner",
            help="Command template for running the WASI host; defaults to "
            f"`{default_host_runner}`",
        )
    for subcommand in (
        build,
        configure_host,
        make_host,
        build_host,
        pythoninfo_host,
        gather,
        package,
        path,
        release,
        test,
        make_openssl,
    ):
        subcommand.add_argument(
            "--host-triple",
            action="store",
            default=None,
            dest="_host_triple",
            metavar="WASI-TRIPLE",
            help="The target triple for the WASI host build; "
            f"defaults to the value found in {os.fsdecode(context.here / 'config.toml')}",
        )

    parser.parse_args(namespace=context)

    match context.subcommand:
        case "configure-build-python":
            _build.configure_build_python(context)
        case "make-build-python":
            _build.make_build_python(context)
        case "build-python":
            _build.configure_build_python(context)
            _build.make_build_python(context)
        case "pythoninfo-build":
            _build.pythoninfo_build_python(context)
        case "make-openssl":
            _build.make_openssl(context)
        case "configure-host":
            _build.configure_wasi_python(context)
        case "make-host":
            _build.make_wasi_python(context)
        case "build-host":
            _build.make_openssl(context)
            _build.configure_wasi_python(context)
            _build.make_wasi_python(context)
        case "pythoninfo-host":
            _build.pythoninfo_wasi_python(context)
        case "build":
            # Configure and build the build Python
            _build.configure_build_python(context)
            _build.make_build_python(context)
            if not context.quiet:
                _build.pythoninfo_build_python(context)

            # Build the optional dependencies for the host/WASI Python
            _build.make_openssl(context)

            # Configure and build the host/WASI Python
            _build.configure_wasi_python(context)
            _build.make_wasi_python(context)
            if not context.quiet:
                _build.pythoninfo_wasi_python(context)
        case "clean":
            _build.clean_contents(context)
        case "gather":
            _package.gather(context)
        case "package":
            _package.gather(context)
            _package.archive(context)
        case "release":
            context.release = True
            _build.clean_contents(context)
            _build.configure_build_python(context)
            _build.make_build_python(context)
            _build.make_openssl(context)
            _build.configure_wasi_python(context)
            _build.make_wasi_python(context)
            _package.gather(context)
            _package.archive(context)
        case "test":
            _test.test(context)
        case "path":
            paths = {
                "build-python": "build_python_path",
                "wasi": "wasi_build_path",
                "dist": "archive_dir",
            }
            print(getattr(context, paths[context.location]))
        case None:
            parser.print_help()
        case _:
            raise ValueError(f"Unknown subcommand {context.subcommand!r}")


if __name__ == "__main__":
    main()
