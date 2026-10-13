"""Private content-addressed bytes. Cache presence never confers authority."""

import os
import stat
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.plugins.artifact_filesystem import _open_directory_chain

from .archive import package_bytes, verify_archive
from .profile import MAX_PACKAGE, AcquisitionRejected, digest, path, sha, token


@contextmanager
def _child(parent, name, *, create=False):
    if create:
        with suppress(FileExistsError):
            os.mkdir(name, 0o700, dir_fd=parent)
    descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        before = os.fstat(descriptor)
        if before.st_uid != os.getuid() or before.st_mode & 0o077:
            raise AcquisitionRejected("Package custody is not a private owned directory.")
        yield descriptor
        after = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
            raise AcquisitionRejected("Package custody changed during the operation.")
    finally:
        os.close(descriptor)


def _read(directory, name, maximum):
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or before.st_nlink != 1
            or before.st_mode & 0o077
            or before.st_size > maximum
        ):
            raise AcquisitionRejected("Package custody file is invalid.")
        with os.fdopen(os.dup(descriptor), "rb") as stream:
            raw = stream.read(maximum + 1)
        after = os.fstat(descriptor)
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink")
        if len(raw) > maximum or any(
            getattr(before, field) != getattr(after, field)
            or getattr(before, field) != getattr(current, field)
            for field in fields
        ):
            raise AcquisitionRejected("Package custody file changed during the read.")
        return raw
    finally:
        os.close(descriptor)


def _write(directory, name, raw):
    descriptor = os.open(
        name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
    )
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


class PackageCustody:
    def __new__(cls, home: Path):
        if os.name == "nt":
            from .windows_custody import WindowsPackageCustody

            return WindowsPackageCustody(home)
        return super().__new__(cls)

    def __init__(self, home: Path):
        self.home = home.absolute()
        self.root = self.home / "data" / "registry-acquisition"

    @contextmanager
    def _directory(self, kind, *, create=False):
        root = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        try:
            with (
                _open_directory_chain(
                    root_descriptor=root,
                    components=(self.home / "data").parts[1:],
                    error_type=AcquisitionRejected,
                    message="Package custody home is unavailable.",
                    verify_after=False,
                ) as data,
                _child(data, "registry-acquisition", create=create) as custody,
                _child(
                    custody,
                    kind,
                    create=create,
                ) as directory,
            ):
                yield directory
        except OSError:
            raise AcquisitionRejected(
                "Verified package custody is missing or inaccessible."
            ) from None
        finally:
            os.close(root)

    def put_blob(self, raw: bytes):
        if len(raw) > MAX_PACKAGE:
            raise AcquisitionRejected("Custodied blob exceeds its admitted limit.")
        name = digest(raw)
        with self._directory("metadata", create=True) as directory:
            if name in os.listdir(directory):
                if _read(directory, name, len(raw)) != raw:
                    raise AcquisitionRejected("Existing metadata custody changed.")
                return name
            temporary = f"pending-{uuid4().hex}"
            _write(directory, temporary, raw)
            try:
                # Atomic publication without replacing an existing digest path.
                with suppress(FileExistsError):
                    os.link(
                        temporary,
                        name,
                        src_dir_fd=directory,
                        dst_dir_fd=directory,
                        follow_symlinks=False,
                    )
            finally:
                os.unlink(temporary, dir_fd=directory)
            if _read(directory, name, len(raw)) != raw:
                raise AcquisitionRejected("Existing metadata custody changed.")
            os.fsync(directory)
        return name

    def blob(self, expected_digest, maximum):
        with self._directory("metadata") as directory:
            raw = _read(directory, sha(expected_digest), maximum)
        if digest(raw) != expected_digest:
            raise AcquisitionRejected("Verified metadata custody differs from canonical history.")
        return raw

    def source_root(self, package_sha256):
        return self.root / "packages" / sha(package_sha256) / "catalog"

    def materialize(self, raw, release):
        contents = verify_archive(raw, release)
        name = sha(release["package"]["sha256"])
        plugin_id = token(release["pluginId"])
        with self._directory("packages", create=True) as directory:
            if name not in os.listdir(directory):
                temporary = f"pending-{uuid4().hex}"
                with (
                    _child(directory, temporary, create=True) as staging,
                    _child(
                        staging,
                        "catalog",
                        create=True,
                    ) as catalog,
                    _child(catalog, plugin_id, create=True) as plugin,
                ):
                    self._write_tree(plugin, contents)
                    os.fsync(plugin)
                    os.fsync(catalog)
                    os.fsync(staging)
                # A competing operation may publish the identical tree. An unused
                # private staging tree confers no source or lifecycle authority.
                with suppress(FileExistsError):
                    os.rename(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
        self.verify_tree(release)
        return self.source_root(name)

    def _write_tree(self, directory, contents):
        children = {}
        for name, raw in contents.items():
            first, *rest = path(name).split("/", 1)
            if rest:
                children.setdefault(first, {})[rest[0]] = raw
            else:
                _write(directory, first, raw)
        for name, items in children.items():
            with _child(directory, name, create=True) as child:
                self._write_tree(child, items)
                os.fsync(child)

    def _read_tree(self, directory, inventory):
        children, result = {}, {}
        for name, item in inventory.items():
            first, *rest = path(name).split("/", 1)
            if rest:
                children.setdefault(first, {})[rest[0]] = item
            else:
                result[first] = _read(directory, first, item["sizeBytes"])
        if set(os.listdir(directory)) != set(children) | set(result):
            raise AcquisitionRejected("Package custody contains unexpected paths.")
        for name, items in children.items():
            with _child(directory, name) as child:
                result.update(
                    {
                        name + "/" + key: value
                        for key, value in self._read_tree(child, items).items()
                    }
                )
        return result

    def verify_tree(self, release):
        name = sha(release["package"]["sha256"])
        plugin_id = token(release["pluginId"])
        with self._directory("packages") as directory, _child(directory, name) as package:
            if set(os.listdir(package)) != {"catalog"}:
                raise AcquisitionRejected("Package custody contains unexpected paths.")
            with _child(package, "catalog") as catalog:
                if set(os.listdir(catalog)) != {plugin_id}:
                    raise AcquisitionRejected("Package custody contains unexpected sources.")
                with _child(catalog, plugin_id) as plugin:
                    contents = self._read_tree(
                        plugin, {item["path"]: item for item in release["files"]}
                    )
        verify_archive(package_bytes(contents), release)
