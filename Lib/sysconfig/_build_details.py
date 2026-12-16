"""Helper module to generate and manipulate build-details.json data (see PEP 739)."""

from __future__ import annotations

import argparse
import dataclasses
import importlib.machinery
import json
import os
import pathlib
import sys
import sysconfig
import typing
import types

from typing import Any, Callable, ClassVar, Literal, NoDefault, Self, Type


_RELEASE_LEVELS = {0xA: 'alpha', 0xB: 'beta', 0xC: 'candidate', 0xF: 'final'}


# Types


class _NamespaceType(typing.Protocol):
    __dict__: dict[str, Any]


_PathType = str | os.PathLike[str]


# Helpers


class _FieldTransform[GetT, SetT]:
    """Descriptor that transforms values into the desired type.

    The dataclasses API does not provide a way to accept a different types in
    the constructor, and convert them to the field type. This is a very common
    functionality — eg. accepting str or os.PathLike in pathlib.Path fields.
    Such scenarios require us to disable the automatic __init__ generation,
    which is not ergonomic, requiring us to write a large amount of boilerplate.
    Alternatively, we can disable init inclusion for such fields, and define
    extra "init-only" fields to receive the value, allowing us to set the
    transformed field value in __post_init__. However, this requires the
    __init__ arguments to have a different name than the actual field.

    This descriptor provides a more ergonomic way to achieve this functionality.
    It allows defining a custom setter function, which can receive different
    types. It's similar to the functionality provided by "property".

    For better ergonomics when dealing with optional types, the transform
    function is not called when setting the value to None.
    """

    # XXX: Repurpose typing.NoDefault as our sentinel here.
    def __init__(self, fn: Callable[[SetT], GetT], default: GetT | NoDefault = NoDefault) -> None:
        self._fn = fn
        self._default_value = default
        self._value: dict[int, GetT] = {}

    def __set_name__(self, cls: Type[object], name: str) -> None:
        self.__name__ = name

    def __get__(self, obj: object | None, cls: Type[object]) -> GetT:
        if obj and id(obj) in self._value:
            return self._value[id(obj)]
        if self._default_value is not NoDefault:
            return self._default_value
        assert self.__name__, 'missing __set_name__'
        raise AttributeError(f'{cls.__name__!r} has no attribute {self.__name__!r}') from None

    def __set__(self, obj: object, value: SetT) -> None:
        self._value[id(obj)] = self._fn(value) if value else None


# Common data types.


class VersionInfo(typing.NamedTuple):
    major: int
    minor: int
    micro: int
    releaselevel: Literal['alpha', 'beta', 'candidate', 'final']
    serial: int

    @classmethod
    def from_object(cls, obj: object) -> VersionInfo:
        return cls(obj.major, obj.minor, obj.micro, obj.releaselevel, obj.serial)

    @classmethod
    def _from_patchlevel(cls, path: _PathType) -> VersionInfo:
        import re

        with open(path) as f:
            patchlevel = f.read()

        defines = dict(re.findall(r'^#define\s+(PY_\w+)\s+(\S+)', patchlevel, re.M))
        # PY_RELEASE_LEVEL is defined as another macro, e.g. PY_RELEASE_LEVEL_ALPHA.
        level = int(defines[defines['PY_RELEASE_LEVEL']], 16)
        return cls(
            int(defines['PY_MAJOR_VERSION']),
            int(defines['PY_MINOR_VERSION']),
            int(defines['PY_MICRO_VERSION']),
            _RELEASE_LEVELS[level],
            int(defines['PY_RELEASE_SERIAL']),
        )

    @classmethod
    def from_data(cls, paths: dict[str, str]) -> VersionInfo:
        patchlevel = pathlib.Path(paths['include']) / 'patchlevel.h'
        if not patchlevel.is_file():
            raise FileNotFoundError('Could not find patchlevel.h for this installation')
        return cls._from_patchlevel(patchlevel)


@dataclasses.dataclass(kw_only=True)
class Implementation:
    name: str
    version: _FieldTransform[VersionInfo, object] = _FieldTransform(VersionInfo.from_object)
    hexversion: int
    cache_tag: str

    @classmethod
    def from_object(cls, obj: _NamespaceType) -> Implementation:
        """Creates a Implementation instance from a sys.implementation namespace object.

        The namespace object must define __dict__ (eg. SimpleNamespace instances).

        If the namespace object defines extra fields, a new dataclass type is
        created on-the-fly. This type subclasses Implementation, and defines the
        extra fields.
        """
        try:
            fields_dict = vars(obj)
        except TypeError:
            raise TypeError('object must define __dict__') from None

        obj_fields = set(fields_dict)
        cls_fields = {field.name for field in dataclasses.fields(cls)}

        if missing := (cls_fields - obj_fields):
            missing_list_repr = ', '.join(sorted(missing, key=cls._fields.index))
            raise ValueError(f'{obj} is missing the following fields: {missing_list_repr}')

        if obj_fields == cls_fields:
            return cls(**fields_dict)

        new_cls = dataclasses.make_dataclass(
            cls_name=f'Implementation{id(obj)}',
            fields=sorted(obj_fields - cls_fields, key=list(obj_fields).index),
            bases=(cls,),
        )
        return new_cls(**fields_dict)

    @staticmethod
    def _calculate_hexversion(version_info: VersionInfo) -> int:
        level = {name: value for value, name in _RELEASE_LEVELS.items()}
        return int(
            version_info.major << 24
            | version_info.minor << 16
            | version_info.micro << 8
            | level[version_info.releaselevel] << 4
            | version_info.serial
        )

    @classmethod
    def from_data(
        cls,
        config_vars: dict[str, str],
        paths: dict[str, str],
        version_info: VersionInfo | None = None,
    ) -> Implementation:
        extra_fields = {}

        version_info = version_info or VersionInfo.from_data(paths)
        hexversion = cls._calculate_hexversion(version_info)

        if config_vars['implementation_lower'] == 'python':
            name = 'cpython'
            cache_tag = f'cpython-{config_vars['py_version_nodot']}'
            version = version_info
        #elif config_vars['implementation_lower'] == 'pypy':
        #    name = 'pypy'
        #    cache_tag = f'pypy{config_vars['py_version_nodot']}'
        else:
            raise NotADirectoryError(f'Unsupported implementation: {name}')


        # TODO: Expose this information in sysconfig.get_config_vars, so that we
        #       don't have to rely on mirroring the sysmodule.c logic.
        if 'MACHDEP' in config_vars:
            extra_fields['supports_isolated_interpreters'] = config_vars['MACHDEP'] not in ('wasi', 'emscripten')

        if 'MULTIARCH' in config_vars:
            extra_fields['_multiarch'] = config_vars['MULTIARCH']

        new_cls = dataclasses.make_dataclass(
            cls_name=f'Implementation{id((config_vars, paths))}',
            fields=extra_fields,
            bases=(cls,),
        )
        return new_cls(name=name, version=version, hexversion=hexversion, cache_tag=cache_tag, **extra_fields)


# Base schema data structure definitions.


class SchemaVersion(typing.NamedTuple):
    major: int
    minor: int

    def __str__(self) -> str:
        return f'{self.major}.{self.minor}'

    def __repr__(self) -> str:
        return f'SchemaVersion({self.major}.{self.minor})'


@dataclasses.dataclass(kw_only=True)
class SchemaBase:
    """Base type for versioned data structures."""

    schema_version: ClassVar[SchemaVersion]

    def __init_subclass__(cls, schema: SchemaVersion):
        cls.schema_version = SchemaVersion(*schema)

    def _validate(self) -> Exception:
        # Check that all versioned objects in the dataclass fields are compatible
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if not isinstance(value, SchemaBase):
                continue
            if value.schema_version != self.schema_version:
                yield ValueError(
                    f'{self}.{key}: {value} has an incompatible schema version '
                    f'{str(value.schema_version)!r} (expected {str(self.schema_version)!r})'
                )

    def __post_init__(self) -> None:
        if validation_excs := list(self._validate()):
            raise ExceptionGroup('Compatibility validation failed', validation_excs)


# Schema definitions - V1


@dataclasses.dataclass(kw_only=True)
class LanguageV1(SchemaBase, schema=(1, 0)):
    """PEP 739 — "language" field (https://peps.python.org/pep-0739/#language)"""
    version: str
    version_info: VersionInfo | None = None


@dataclasses.dataclass(kw_only=True)
class ABIV1(SchemaBase, schema=(1, 0)):
    """PEP 739 — "abi" field (https://peps.python.org/pep-0739/#abi)"""
    flags: tuple[str, ...]
    extension_suffix: str | None = None
    stable_abi_suffix: str | None = None


@dataclasses.dataclass(kw_only=True)
class SuffixesV1(SchemaBase, schema=(1, 0)):
    """PEP 739 — "suffixes" field (https://peps.python.org/pep-0739/#suffixes)"""
    source: tuple[str, ...] | None = None
    bytecode: tuple[str, ...] | None = None
    optimized_bytecode: tuple[str, ...] | None = None
    debug_bytecode: tuple[str, ...] | None = None
    extensions: tuple[str, ...] | None = None

    @classmethod
    def from_interpreter(cls) -> SuffixesV1:
        return cls(
            source=importlib.machinery.SOURCE_SUFFIXES,
            bytecode=importlib.machinery.BYTECODE_SUFFIXES,
            #optimized_bytecode=importlib.machinery.OPTIMIZED_BYTECODE_SUFFIXES,
            #debug_bytecode=importlib.machinery.DEBUG_BYTECODE_SUFFIXES,
            extensions=importlib.machinery.EXTENSION_SUFFIXES,
        )

    @classmethod
    def from_data(cls, config_vars: dict[str, str]) -> SuffixesV1:
        return cls(
            source=importlib.machinery.SOURCE_SUFFIXES,
            bytecode=importlib.machinery.BYTECODE_SUFFIXES,
            #optimized_bytecode=importlib.machinery.OPTIMIZED_BYTECODE_SUFFIXES,
            #debug_bytecode=importlib.machinery.DEBUG_BYTECODE_SUFFIXES,
            extensions=cls._calculate_extension_suffixes(config_vars),
        )

    @classmethod
    def _calculate_extension_suffixes(cls, sysconfig_vars: dict[str, str]) -> list[str] | None:
        """Return the extension module suffixes of the target interpreter.

        importlib.machinery.EXTENSION_SUFFIXES describes the running interpreter,
        which is not the target under --with-build-python. On POSIX, rebuild the
        list from the target configuration instead, following
        _PyImport_DynLoadFiletab in Python/dynload_*.c. The two are kept in sync
        by test_build_details.BuildDetailsTargetTests.test_native_extension_suffixes.
        """
        if os.name != 'posix':
            return importlib.machinery.EXTENSION_SUFFIXES

        dynloadfile = sysconfig_vars['DYNLOADFILE']
        if dynloadfile == 'dynload_stub.o':
            return None  # Not supported
        if dynloadfile == 'dynload_hpux.o':
            return [sysconfig_vars['EXT_SUFFIX'], '.sl']
        if dynloadfile != 'dynload_shlib.o':
            raise ValueError(f'Unsupported DYNLOADFILE: {dynloadfile!r}')

        soabi = sysconfig_vars['SOABI']
        if sysconfig_vars['MACHDEP'] == 'cygwin':
            return [f'.{soabi}.dll', '.dll']

        suffixes = [f'.{soabi}.so']
        alt_soabi = sysconfig_vars['ALT_SOABI']
        if alt_soabi:
            suffixes.append(f'.{alt_soabi}.so')
        platform = sysconfig_vars['SOABI_PLATFORM']
        if not sysconfig_vars['Py_GIL_DISABLED']:
            if platform:
                suffixes.append(f'.abi3-{platform}.so')
            suffixes.append('.abi3.so')
        if platform:
            suffixes.append(f'.abi3t-{platform}.so')
        suffixes.append('.abi3t.so')
        suffixes.append('.so')
        return suffixes


@dataclasses.dataclass(kw_only=True)
class LibpythonV1(SchemaBase, schema=(1, 0)):
    """PEP 739 — "libpython" field (https://peps.python.org/pep-0739/#libpython)"""
    dynamic: _FieldTransform[pathlib.Path | None, _PathType] = _FieldTransform(pathlib.Path, default=None)
    dynamic_stableabi: _FieldTransform[pathlib.Path | None, _PathType] = _FieldTransform(pathlib.Path, default=None)
    static: _FieldTransform[pathlib.Path | None, _PathType] = _FieldTransform(pathlib.Path, default=None)
    link_extensions: bool | None = None


@dataclasses.dataclass(kw_only=True)
class CAPIV1(SchemaBase, schema=(1, 0)):
    """PEP 739 — "capi" field (https://peps.python.org/pep-0739/#capi)"""
    headers: _FieldTransform[pathlib.Path, _PathType] = _FieldTransform(pathlib.Path)
    pkgconfig_path: _FieldTransform[pathlib.Path | None, _PathType] = _FieldTransform(pathlib.Path, default=None)


@dataclasses.dataclass(kw_only=True)
class BuildDetailsV1(SchemaBase, schema=(1, 0)):
    """PEP 739 — root object (https://peps.python.org/pep-0739/#format)"""
    schema_version: SchemaVersion

    base_prefix: _FieldTransform[pathlib.Path, _PathType] = _FieldTransform(pathlib.Path)
    base_interpreter: _FieldTransform[pathlib.Path | None, _PathType] = _FieldTransform(pathlib.Path, default=None)
    platform: str

    language: LanguageV1
    implementation: Implementation
    abi: ABIV1 | None = None
    suffixes: SuffixesV1 | None = None
    libpython: LibpythonV1 | None = None
    c_api: CAPIV1 | None = None

    arbitrary_data: SchemaBase | None = None

    def _relocate(self, obj: SchemaBase, origin: pathlib.Path) -> None:
        changes = {}
        for field in dataclasses.fields(obj):
            if not field.init or field.name == 'base_prefix':
                continue
            value = getattr(obj, field.name)
            if isinstance(value, pathlib.Path):
                changes[field.name] = pathlib.Path(os.path.relpath(value, origin))
            elif isinstance(value, SchemaBase):
                changes[field.name] = self._relocate(value, origin)
        return dataclasses.replace(obj, **changes)

    def as_relocatable(self) -> Self:
        """Returns a copy of the object where all the paths are relative to base_prefix."""
        return self._relocate(self, origin=self.base_prefix)

    def _dataclass_asdict(self, items: list[tuple[str, Any]]) -> dict[str, Any]:
        data = dict(items)
        for key, value in items:
            # Filter out empty sections.
            if value is None:
                data.pop(key, None)
            # Convert schema_version to string.
            elif isinstance(value, SchemaVersion):
                data[key] = str(value)
            # Convert VersionInfo namedtuple to dict.
            elif isinstance(value, VersionInfo):
                data[key] = value._asdict()
            # Convert paths to string.
            elif isinstance(value, pathlib.Path):
                data[key] = os.fspath(value)
                # Join '.' so that the it is formated as './path' instead of 'path'.
                if not value.is_absolute():
                    data[key] = os.path.join('.', data[key])
        return data

    def as_json(self) -> str:
        """Serialize data as JSON."""
        data = dataclasses.asdict(self, dict_factory=self._dataclass_asdict)
        return json.dumps(data, indent=2)

    @classmethod
    def from_interpreter(cls) -> BuildDetailsV1:
        return cls.from_data(
            platform=sysconfig.get_platform(),
            config_vars=sysconfig.get_config_vars(),
            paths=sysconfig.get_paths(),
            version_info=VersionInfo.from_object(sys.version_info),
            implementation=Implementation.from_object(sys.implementation),
        )

    @classmethod
    def from_data(
        cls,
        platform: str,
        config_vars: dict[str, str],
        paths: dict[str, str],
        version_info: VersionInfo | None = None,
        implementation: Implementation | None = None,
    ) -> BuildDetailsV1:
        """Generate the build-details.json data from the specified interpreter data."""
        default_scheme_paths = types.SimpleNamespace({
            key: pathlib.Path(value)
            for key, value in paths.items()
        })

        def make_path(value: str | None):
            return pathlib.Path(value) if value else None

        LDLIBRARY = config_vars.get('LDLIBRARY')
        LIBRARY = config_vars.get('LIBRARY')
        PY3LIBRARY = config_vars.get('PY3LIBRARY')
        LIBPYTHON = config_vars.get('LIBPYTHON')
        STATIC_LIBPYTHON = config_vars.get('STATIC_LIBPYTHON')
        PYTHONFRAMEWORK = config_vars.get('PYTHONFRAMEWORK')

        LIBDIR = make_path(config_vars['LIBDIR'])
        INCLUDEPY = make_path(config_vars['INCLUDEPY'])
        PYTHONFRAMEWORKPREFIX = make_path(config_vars.get('PYTHONFRAMEWORKPREFIX'))
        LIBPC = make_path(config_vars.get('LIBPC'))
        LIBPL = make_path(config_vars.get('LIBPL'))

        interpreter_name = 'python'
        if LDVERSION := config_vars.get('LDVERSION'):
            interpreter_name += LDVERSION
        interpreter_name += config_vars['EXE']

        data = types.SimpleNamespace()

        data.base_prefix = config_vars['installed_base']
        data.base_interpreter = default_scheme_paths.scripts / interpreter_name
        data.platform = sysconfig.get_platform()
        data.implementation = implementation or Implementation.from_data(config_vars, paths, version_info)

        if not version_info:
            if config_vars['implementation_lower'] == 'python':  # cpython
                version_info = data.implementation.version
            else:
                raise NotImplementedError(f'Unsuported implementation: {config_vars['implementation_lower']}')

        data.language = LanguageV1(
            version=config_vars['VERSION'],
            version_info=version_info,
        )
        data.abi = ABIV1(
            flags=tuple(config_vars['ABIFLAGS']),
        )
        data.libpython = LibpythonV1()
        data.suffixes = SuffixesV1.from_data(config_vars)
        data.c_api = CAPIV1(
            headers=INCLUDEPY,
        )

        if platform.startswith(('win-', 'win32-')):
            # Windows can only use a dynamic library or a static library.
            # If it's using a dynamic library, sys.dllhandle will be set.
            # Static builds on Windows are not really well supported, though.
            # More context: https://github.com/python/cpython/issues/110234
            has_dynamic_library = hasattr(sys, 'dllhandle')
            has_static_library = not has_dynamic_library
            static_library_dir = LIBDIR
            dynamic_library_dir = LIBDIR
        else:
            # On POSIX, LIBRARY is always the static library, while LDLIBRARY is the
            # dynamic library if enabled, otherwise it's the static library.
            # If LIBRARY != LDLIBRARY, support for the dynamic library is enabled.
            has_dynamic_library = LDLIBRARY != LIBRARY
            # macOS framework builds don't install the static library (see libainstall).
            has_static_library = STATIC_LIBPYTHON and not PYTHONFRAMEWORK
            # The static library is only installed into LIBDIR when it is also
            # LDLIBRARY; otherwise it is only installed into LIBPL.
            static_library_dir = LIBPL if has_dynamic_library else LIBDIR
            # In framework builds, LDLIBRARY is the path of the framework library
            # relative to PYTHONFRAMEWORKPREFIX (e.g.
            # Python.framework/Versions/3.X/Python), not a file in LIBDIR.
            dynamic_library_dir = PYTHONFRAMEWORKPREFIX if PYTHONFRAMEWORK else LIBDIR

        # On POSIX, EXT_SUFFIX is set regardless if extension modules are supported
        # or not, and on Windows older versions of CPython only set EXT_SUFFIX when
        # extension modules are supported, but newer versions of CPython set it
        # regardless.
        #
        # We only want to set abi.extension_suffix and stable_abi_suffix if
        # extension modules are supported.
        if data.suffixes.extensions:
            data.abi.extension_suffix = config_vars['EXT_SUFFIX']

            # EXTENSION_SUFFIXES has been constant for a long time, and currently we
            # don't have a better information source to find the stable ABI suffix.
            for suffix in data.suffixes.extensions:
                if suffix.startswith('.abi'):
                    data.abi.stable_abi_suffix = suffix
                    break

        if has_dynamic_library:
            data.libpython.dynamic = dynamic_library_dir / LDLIBRARY
            # FIXME: Not sure if windows has a different dll for the stable ABI, and
            #        even if it does, currently we don't have a way to get its name.
            if PY3LIBRARY:
                data.libpython.dynamic_stableabi = dynamic_library_dir / PY3LIBRARY

            # Os POSIX, this is defined by the LIBPYTHON Makefile variable not being
            # empty. On Windows, don't link extensions — LIBPYTHON won't be defined,
            data.libpython.link_extensions = bool(LIBPYTHON)

        if has_static_library:
            data.libpython.static = static_library_dir / LIBRARY

        if LIBPC:
            data.c_api.pkgconfig_path = LIBPC

        return BuildDetailsV1(**vars(data))


# Default alias.


class _BuildDetailsProtocol(typing.Protocol):
    def as_relocatable(self) -> Self:
        """Returns a copy of the object where all the paths are relative to base_prefix."""
        return self._relocate(self, origin=self.base_prefix)

    def as_json(self) -> str:
        return json.dumps(self, indent=2, object_hook=self._json_object_serializer)

    @classmethod
    def from_interpreter(cls) -> SchemaBase: ...


BuildDetails: _BuildDetailsProtocol = BuildDetailsV1


# Generation/CLI helpers.


def generate(
    output_path: _PathType,
    install_path: _PathType | None = None,
    relative_paths=False,
) -> None:
    """Generates build-details.json for the current interpreter.

    **install_path** allows overwriting the intended installation path. The file
    will still be written to **output_path**, but `base_prefix` will be relative
    to **install_path**. This is helpful when separting the build and install
    steps. If **install_path** is not specified, it will default to
    **output_path**.
    """
    # When cross-compiling, generate purely from sysconfig data, as that's more
    # reliable than introspecting.
    if '_PYTHON_HOST_PLATFORM' in os.environ:
        host_name = os.environ['_PYTHON_HOST_PLATFORM'].split('-')[0]
        data = BuildDetails.from_data(
            platform=sysconfig.get_platform(),
            config_vars=sysconfig.get_config_vars(),
            paths=sysconfig.get_paths(),
            # On iOS and friends, the the headers aren't available in the
            # emulator, so we can't build VersionInfo from patchlevel.h.
            version_info=(
                VersionInfo.from_object(sys.version_info)
                if host_name in ('ios', 'tvos', 'watchos', 'visionos')
                else None
            )
        )
    else:
        data = BuildDetails.from_interpreter()

    if not install_path:
        install_path = output_path

    if relative_paths:
        data = data.as_relocatable()
        # If relative_paths is enabled, we also make base_prefix relative.
        install_dir = pathlib.Path(install_path).parent
        data.base_prefix = pathlib.Path(os.path.relpath(data.base_prefix, install_dir))

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(data.as_json() + '\n')


def main() -> None:
    parser = argparse.ArgumentParser(exit_on_error=False)
    parser.add_argument('output_path')
    parser.add_argument(
        '--relative-paths',
        action='store_true',
        help='Whether to specify paths as absolute, or as relative paths to ``base_prefix``.',
    )
    install_path_group = parser.add_mutually_exclusive_group()
    install_path_group.add_argument(
        '--install-path',
        nargs=1,
        help='Overwrite the intended instalation path. Used when calculating a relative value for ``base_prefix``.',
    )
    install_path_group.add_argument(
        '--calculate-system-install-path',
        action='store_true',
        help='Calculate the install path for the system build-details.json file, and use that value.',
    )

    args = parser.parse_args()

    if args.calculate_system_install_path:
        args.install_path = os.path.join(sysconfig.get_path('stdlib'), 'build-details.json')

    generate(args.output_path, args.install_path, args.relative_paths)


if __name__ == '__main__':
    main()
