import pathlib
import sys
import unittest

from importlib.metadata import (
    Distribution,
    IDistribution,
    IPackagePath,
    PackageMetadata,
    PackagePath,
    distribution,
    files,
    metadata,
    packages_distributions,
)

from . import fixtures


class ProtocolTests(fixtures.DistInfoPkg, unittest.TestCase):
    """
    The objects supplied to consumers satisfy the published protocols.
    """

    def test_distribution_matches_protocol(self):
        assert isinstance(distribution('distinfo-pkg'), IDistribution)

    def test_metadata_matches_protocol(self):
        assert isinstance(metadata('distinfo-pkg'), PackageMetadata)

    def test_package_path_matches_protocol(self):
        assert all(isinstance(file, IPackagePath) for file in files('distinfo-pkg'))

    def test_bare_package_path_does_not_conform(self):
        """
        Conformance describes an entry as a distribution supplies it.

        ``hash``, ``size`` and ``dist`` are set by ``Distribution.files``,
        so a directly constructed path presents only part of the interface.
        """
        assert not isinstance(PackagePath('mod.py'), IPackagePath)

    def test_package_path_identifies_the_file(self):
        """
        The protocol supplies enough to identify a file without
        reconstructing a path.
        """
        (mod,) = (
            file for file in files('distinfo-pkg') if file.name == 'mod.py'
        )
        assert mod.parts == ('mod.py',)
        assert mod.stem == 'mod'
        assert mod.suffix == '.py'
        assert mod.suffixes == ['.py']


class StubPath:
    """
    An ``IPackagePath`` that deliberately is not :class:`os.PathLike`.

    Models a provider whose files are not present on the file system,
    and so cannot supply one without materializing them.
    """

    hash = None
    size = None
    dist = None

    def __init__(self, name):
        self._path = pathlib.PurePosixPath(name)

    @property
    def parts(self):
        return self._path.parts

    @property
    def name(self):
        return self._path.name

    @property
    def stem(self):
        return self._path.stem

    @property
    def suffix(self):
        return self._path.suffix

    @property
    def suffixes(self):
        return self._path.suffixes

    def read_text(self, encoding='utf-8'):
        return ''

    def read_binary(self):
        return b''

    def locate(self):
        raise NotImplementedError("not on the file system")


class StubDistribution(Distribution):
    def read_text(self, filename):
        """Supply metadata, but no ``top_level.txt``."""
        return 'Name: stub\nVersion: 1.0\n' if filename == 'METADATA' else None

    def locate_file(self, path):
        raise NotImplementedError("not on the file system")

    @property
    def files(self):
        return [StubPath('stub.py')]


class StubFinder:
    @staticmethod
    def find_distributions(context=None):
        yield StubDistribution()


class NonFilesystemProviderTests(unittest.TestCase):
    """
    A provider is not asked to put its files on the file system.
    """

    def setUp(self):
        sys.meta_path.insert(0, StubFinder)
        self.addCleanup(sys.meta_path.remove, StubFinder)

    def test_path_satisfies_protocol(self):
        assert isinstance(StubPath('stub.py'), IPackagePath)

    def test_top_level_inferred_without_a_path(self):
        """
        Inferring the top-level name relies only on the protocol.
        """
        assert packages_distributions()['stub'] == ['stub']
