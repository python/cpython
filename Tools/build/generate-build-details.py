"""Generate build-details.json (see PEP 739)."""

# Script initially imported from:
# https://github.com/FFY00/python-instrospection/blob/main/python_introspection/scripts/generate-build-details.py

from __future__ import annotations

import argparse
import collections
import importlib.machinery
import json
import os
import re
import sys
import sysconfig

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any


PATCHLEVEL_H = os.path.join(
    os.path.dirname(__file__), '..', '..', 'Include', 'patchlevel.h',
)
RELEASE_LEVELS = {0xA: 'alpha', 0xB: 'beta', 0xC: 'candidate', 0xF: 'final'}


def version_info_to_dict(obj: sys._version_info) -> dict[str, Any]:
    field_names = ('major', 'minor', 'micro', 'releaselevel', 'serial')
    return {field: getattr(obj, field) for field in field_names}


def get_version_info() -> dict[str, Any]:
    """Return the target's version as a version_info dict.

    sys.version_info describes the running interpreter, which under
    --with-build-python can differ from the target in micro version and
    release level. Read Include/patchlevel.h instead when it is available.
    """
    try:
        with open(PATCHLEVEL_H, encoding='utf-8') as f:
            patchlevel = f.read()
    except FileNotFoundError:
        return version_info_to_dict(sys.version_info)
    defines = dict(re.findall(r'^#define\s+(PY_\w+)\s+(\S+)', patchlevel, re.M))
    # PY_RELEASE_LEVEL is defined as another macro, e.g. PY_RELEASE_LEVEL_ALPHA.
    level = int(defines[defines['PY_RELEASE_LEVEL']], 16)
    return {
        'major': int(defines['PY_MAJOR_VERSION']),
        'minor': int(defines['PY_MINOR_VERSION']),
        'micro': int(defines['PY_MICRO_VERSION']),
        'releaselevel': RELEASE_LEVELS[level],
        'serial': int(defines['PY_RELEASE_SERIAL']),
    }


def hexversion(version_info: dict[str, Any]) -> int:
    level = {name: value for value, name in RELEASE_LEVELS.items()}
    return int(
        version_info['major'] << 24
        | version_info['minor'] << 16
        | version_info['micro'] << 8
        | level[version_info['releaselevel']] << 4
        | version_info['serial']
    )


def get_dict_key(container: dict[str, Any], key: str) -> dict[str, Any]:
    for part in key.split('.'):
        container = container[part]
    return container


def get_extension_suffixes() -> list[str]:
    """Return the extension module suffixes of the target interpreter.

    importlib.machinery.EXTENSION_SUFFIXES describes the running interpreter,
    which is not the target under --with-build-python. On POSIX, rebuild the
    list from the target configuration instead, following
    _PyImport_DynLoadFiletab in Python/dynload_*.c. The two are kept in sync
    by test_build_details.BuildDetailsTargetTests.test_native_extension_suffixes.
    """
    if os.name != 'posix':
        return importlib.machinery.EXTENSION_SUFFIXES

    dynloadfile = sysconfig.get_config_var('DYNLOADFILE')
    if dynloadfile == 'dynload_stub.o':
        return []
    if dynloadfile == 'dynload_hpux.o':
        return [sysconfig.get_config_var('EXT_SUFFIX'), '.sl']
    if dynloadfile != 'dynload_shlib.o':
        raise ValueError(f'Unsupported DYNLOADFILE: {dynloadfile!r}')

    soabi = sysconfig.get_config_var('SOABI')
    if sysconfig.get_config_var('MACHDEP') == 'cygwin':
        return [f'.{soabi}.dll', '.dll']

    suffixes = [f'.{soabi}.so']
    alt_soabi = sysconfig.get_config_var('ALT_SOABI')
    if alt_soabi:
        suffixes.append(f'.{alt_soabi}.so')
    platform = sysconfig.get_config_var('SOABI_PLATFORM')
    if not sysconfig.get_config_var('Py_GIL_DISABLED'):
        if platform:
            suffixes.append(f'.abi3-{platform}.so')
        suffixes.append('.abi3.so')
    if platform:
        suffixes.append(f'.abi3t-{platform}.so')
    suffixes.append('.abi3t.so')
    suffixes.append('.so')
    return suffixes


def generate_data(schema_version: str) -> collections.defaultdict[str, Any]:
    """Generate the build-details.json data (PEP 739).

    :param schema_version: The schema version of the data we want to generate.
    """

    if schema_version != '1.0':
        raise ValueError(f'Unsupported schema_version: {schema_version}')

    data: collections.defaultdict[str, Any] = collections.defaultdict(
        lambda: collections.defaultdict(dict),
    )

    data['schema_version'] = schema_version

    data['base_prefix'] = sysconfig.get_config_var('installed_base')
    #data['base_interpreter'] = sys._base_executable
    data['base_interpreter'] = os.path.join(
        sysconfig.get_path('scripts'),
        "python"
        + sysconfig.get_config_var('LDVERSION')
        + sysconfig.get_config_var('EXE'),
    )
    data['platform'] = sysconfig.get_platform()

    version_info = get_version_info()
    data['language']['version'] = sysconfig.get_python_version()
    data['language']['version_info'] = version_info

    data['implementation'] = vars(sys.implementation).copy()
    data['implementation']['version'] = version_info
    data['implementation']['hexversion'] = hexversion(version_info)
    # Only targets built with MULTIARCH expose sys.implementation._multiarch.
    if multiarch := sysconfig.get_config_var('MULTIARCH'):
        data['implementation']['_multiarch'] = multiarch
    else:
        data['implementation'].pop('_multiarch', None)
    if 'supports_isolated_interpreters' in data['implementation']:
        # Mirrors Python/sysmodule.c.
        data['implementation']['supports_isolated_interpreters'] = (
            sysconfig.get_config_var('MACHDEP') not in ('wasi', 'emscripten')
        )

    data['abi']['flags'] = list(sysconfig.get_config_var('ABIFLAGS'))

    data['suffixes']['source'] = importlib.machinery.SOURCE_SUFFIXES
    data['suffixes']['bytecode'] = importlib.machinery.BYTECODE_SUFFIXES
    #data['suffixes']['optimized_bytecode'] = importlib.machinery.OPTIMIZED_BYTECODE_SUFFIXES
    #data['suffixes']['debug_bytecode'] = importlib.machinery.DEBUG_BYTECODE_SUFFIXES
    extension_suffixes = get_extension_suffixes()
    data['suffixes']['extensions'] = extension_suffixes

    LIBDIR = sysconfig.get_config_var('LIBDIR')
    LIBPL = sysconfig.get_config_var('LIBPL')
    LDLIBRARY = sysconfig.get_config_var('LDLIBRARY')
    LIBRARY = sysconfig.get_config_var('LIBRARY')
    PY3LIBRARY = sysconfig.get_config_var('PY3LIBRARY')
    LIBPYTHON = sysconfig.get_config_var('LIBPYTHON')
    LIBPC = sysconfig.get_config_var('LIBPC')
    INCLUDEPY = sysconfig.get_config_var('INCLUDEPY')

    if os.name == 'posix':
        # On POSIX, LIBRARY is always the static library, while LDLIBRARY is the
        # dynamic library if enabled, otherwise it's the static library.
        # If LIBRARY != LDLIBRARY, support for the dynamic library is enabled.
        has_dynamic_library = LDLIBRARY != LIBRARY
        # Framework builds don't install the static library (see libainstall).
        has_static_library = (
            sysconfig.get_config_var('STATIC_LIBPYTHON')
            and not sysconfig.get_config_var('PYTHONFRAMEWORK')
        )
        # The static library is only installed into LIBDIR when it is also
        # LDLIBRARY; otherwise it is only installed into LIBPL.
        static_library_dir = LIBPL if has_dynamic_library else LIBDIR
        # In framework builds, LDLIBRARY is the path of the framework library
        # relative to PYTHONFRAMEWORKPREFIX (e.g.
        # Python.framework/Versions/3.X/Python), not a file in LIBDIR.
        if sysconfig.get_config_var('PYTHONFRAMEWORK'):
            dynamic_library_dir = sysconfig.get_config_var('PYTHONFRAMEWORKPREFIX')
        else:
            dynamic_library_dir = LIBDIR
    elif os.name == 'nt':
        # Windows can only use a dynamic library or a static library.
        # If it's using a dynamic library, sys.dllhandle will be set.
        # Static builds on Windows are not really well supported, though.
        # More context: https://github.com/python/cpython/issues/110234
        has_dynamic_library = hasattr(sys, 'dllhandle')
        has_static_library = not has_dynamic_library
        static_library_dir = LIBDIR
        dynamic_library_dir = LIBDIR
    else:
        raise NotADirectoryError(f'Unknown platform: {os.name}')

    # On POSIX, EXT_SUFFIX is set regardless if extension modules are supported
    # or not, and on Windows older versions of CPython only set EXT_SUFFIX when
    # extension modules are supported, but newer versions of CPython set it
    # regardless.
    #
    # We only want to set abi.extension_suffix and stable_abi_suffix if
    # extension modules are supported, regardless of how libpython is built.
    if extension_suffixes:
        data['abi']['extension_suffix'] = sysconfig.get_config_var('EXT_SUFFIX')

        for suffix in extension_suffixes:
            if suffix.startswith('.abi'):
                data['abi']['stable_abi_suffix'] = suffix
                break

    if has_dynamic_library:
        data['libpython']['dynamic'] = os.path.join(dynamic_library_dir, LDLIBRARY)
        # FIXME: Not sure if windows has a different dll for the stable ABI, and
        #        even if it does, currently we don't have a way to get its name.
        if PY3LIBRARY:
            data['libpython']['dynamic_stableabi'] = os.path.join(LIBDIR, PY3LIBRARY)

        # Os POSIX, this is defined by the LIBPYTHON Makefile variable not being
        # empty. On Windows, don't link extensions — LIBPYTHON won't be defined,
        data['libpython']['link_extensions'] = bool(LIBPYTHON)

    if has_static_library:
        data['libpython']['static'] = os.path.join(static_library_dir, LIBRARY)

    data['c_api']['headers'] = INCLUDEPY
    if LIBPC:
        data['c_api']['pkgconfig_path'] = LIBPC

    return data


def make_paths_relative(data: dict[str, Any], config_path: str | None = None) -> None:
    base_prefix = data['base_prefix']
    # Make base_prefix relative to the config_path directory.  The other paths
    # are still made relative to the absolute base_prefix below.
    if config_path:
        data['base_prefix'] = relative_path(base_prefix,
                                            os.path.dirname(config_path))

    # Update path values to make them relative to base_prefix
    PATH_KEYS = (
        'base_interpreter',
        'libpython.dynamic',
        'libpython.dynamic_stableabi',
        'libpython.static',
        'c_api.headers',
        'c_api.pkgconfig_path',
    )
    for entry in PATH_KEYS:
        *parents, child = entry.split('.')
        # Get the key container object
        try:
            container = data
            for part in parents:
                container = container[part]
            if child not in container:
                raise KeyError(child)
            current_path = container[child]
        except KeyError:
            continue
        # Get the relative path
        new_path = relative_path(current_path, base_prefix)
        # Join '.' so that the path is formated as './path' instead of 'path'
        new_path = os.path.join('.', new_path)
        container[child] = new_path


def relative_path(path: str, base: str) -> str:
    if os.name != 'nt':
        return os.path.relpath(path, base)

    # There are no relative paths between drives on Windows.
    path_drv, _ = os.path.splitdrive(path)
    base_drv, _ = os.path.splitdrive(base)
    if path_drv.lower() == base_drv.lower():
        return os.path.relpath(path, base)

    return path


def main() -> None:
    parser = argparse.ArgumentParser(exit_on_error=False)
    parser.add_argument('location')
    parser.add_argument(
        '--schema-version',
        default='1.0',
        help='Schema version of the build-details.json file to generate.',
    )
    parser.add_argument(
        '--relative-paths',
        action='store_true',
        help='Whether to specify paths as absolute, or as relative paths to ``base_prefix``.',
    )
    parser.add_argument(
        '--config-file-path',
        default=None,
        help='If specified, ``base_prefix`` will be set as a relative path to the given config file path.',
    )
    parser.add_argument(
        '--installed-location',
        action='store_true',
        help='Use the path the file is installed to as ``--config-file-path``.',
    )

    args = parser.parse_args()

    data = generate_data(args.schema_version)
    if args.installed_location:
        # Not taken from the Makefile: `make install prefix=...` changes
        # LIBDEST, but not the prefix that sysconfig reports.
        args.config_file_path = os.path.join(
            sysconfig.get_path('stdlib'), 'build-details.json')
    if args.relative_paths:
        make_paths_relative(data, args.config_file_path)

    json_output = json.dumps(data, indent=2)
    with open(args.location, 'w', encoding='utf-8') as f:
        f.write(json_output)
        f.write('\n')


if __name__ == '__main__':
    main()
