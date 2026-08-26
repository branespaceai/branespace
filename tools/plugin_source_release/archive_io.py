"""Normalized archive parsing and descriptor-anchored no-replace publication."""

from __future__ import annotations

import errno
import gzip
import io
import os
import re
import secrets
import stat
import tarfile
import unicodedata
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.plugin_source_release.model import (
    ARCHIVE_ROOT,
    SOURCE_DATE_EPOCH,
    PluginSourceReleaseError,
)

MAX_ARCHIVE_FILES = 32_768
_MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
_MAX_TAR_BYTES = 768 * 1024 * 1024
_SAFE_PATH_PATTERN = re.compile(r"[A-Za-z0-9._+@/-]+")


@dataclass(frozen=True, slots=True)
class ArchiveFile:
    """One normalized regular archive member."""

    mode: int
    contents: bytes


@dataclass(frozen=True, slots=True)
class PublishedFileIdentity:
    """Exact parent and inode created by one no-replace publication."""

    parent_binding: tuple[int, ...]
    file_device: int
    file_inode: int


def render_archive(files: Mapping[str, ArchiveFile]) -> bytes:
    """Render one release-epoch USTAR payload inside exactly one gzip member."""

    if not files or len(files) > MAX_ARCHIVE_FILES:
        raise PluginSourceReleaseError("plugin source archive file inventory is invalid")
    if not 0 <= SOURCE_DATE_EPOCH <= 0xFFFF_FFFF:
        raise PluginSourceReleaseError("release epoch cannot be represented by gzip")
    normalized: dict[str, ArchiveFile] = {}
    collision_keys: set[str] = set()
    for path, file in files.items():
        safe = _safe_relative(path)
        collision = unicodedata.normalize("NFC", safe).casefold()
        if collision in collision_keys or file.mode not in {0o644, 0o755}:
            raise PluginSourceReleaseError("plugin source archive path or mode is non-canonical")
        collision_keys.add(collision)
        normalized[safe] = file
    if any(
        parent.as_posix() in normalized
        for path in normalized
        for parent in PurePosixPath(path).parents
        if parent != PurePosixPath(".")
    ):
        raise PluginSourceReleaseError("plugin source archive contains a file/directory overlap")
    directories = _archive_directories(normalized)
    tar_buffer = io.BytesIO()
    try:
        with tarfile.open(
            fileobj=tar_buffer,
            mode="w",
            format=tarfile.USTAR_FORMAT,
            encoding="utf-8",
            errors="strict",
        ) as archive:
            root = tarfile.TarInfo(ARCHIVE_ROOT)
            _normalize_tar_info(
                root,
                mode=0o755,
                size=0,
                epoch=SOURCE_DATE_EPOCH,
                kind="directory",
            )
            archive.addfile(root)
            for directory in directories:
                info = tarfile.TarInfo(f"{ARCHIVE_ROOT}/{directory}")
                _normalize_tar_info(
                    info,
                    mode=0o755,
                    size=0,
                    epoch=SOURCE_DATE_EPOCH,
                    kind="directory",
                )
                archive.addfile(info)
            for path in sorted(normalized):
                file = normalized[path]
                info = tarfile.TarInfo(f"{ARCHIVE_ROOT}/{path}")
                _normalize_tar_info(
                    info,
                    mode=file.mode,
                    size=len(file.contents),
                    epoch=SOURCE_DATE_EPOCH,
                    kind="file",
                )
                archive.addfile(info, io.BytesIO(file.contents))
    except (OSError, tarfile.TarError, UnicodeError, ValueError) as exc:
        raise PluginSourceReleaseError("normalized plugin source tar construction failed") from exc
    raw_tar = tar_buffer.getvalue()
    compressed = io.BytesIO()
    try:
        with gzip.GzipFile(
            filename="",
            mode="wb",
            compresslevel=9,
            fileobj=compressed,
            mtime=SOURCE_DATE_EPOCH,
        ) as stream:
            stream.write(raw_tar)
    except OSError as exc:
        raise PluginSourceReleaseError("normalized plugin source gzip construction failed") from exc
    result = compressed.getvalue()
    if len(result) > _MAX_ARCHIVE_BYTES:
        raise PluginSourceReleaseError("plugin source archive exceeds the size limit")
    return result


def read_normalized_archive(raw: bytes) -> dict[str, ArchiveFile]:
    """Parse bounded bytes while rejecting aliases, links, extras, and gzip tails."""

    if not raw or len(raw) > _MAX_ARCHIVE_BYTES:
        raise PluginSourceReleaseError("plugin source archive size is invalid")
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        raw_tar = decompressor.decompress(raw, _MAX_TAR_BYTES + 1)
        if decompressor.unconsumed_tail or len(raw_tar) > _MAX_TAR_BYTES:
            raise PluginSourceReleaseError("plugin source archive exceeds its expansion limit")
        raw_tar += decompressor.flush(_MAX_TAR_BYTES + 1 - len(raw_tar))
    except zlib.error as exc:
        raise PluginSourceReleaseError(
            "plugin source archive is not one valid gzip stream"
        ) from exc
    if (
        len(raw_tar) > _MAX_TAR_BYTES
        or not decompressor.eof
        or decompressor.unused_data
        or decompressor.unconsumed_tail
    ):
        raise PluginSourceReleaseError("plugin source archive has trailing or excessive gzip data")
    files: dict[str, ArchiveFile] = {}
    directories: set[str] = set()
    collision_keys: set[str] = set()
    try:
        with tarfile.open(
            fileobj=io.BytesIO(raw_tar),
            mode="r:",
            encoding="utf-8",
            errors="strict",
        ) as archive:
            members = archive.getmembers()
            if not members or len(members) > MAX_ARCHIVE_FILES * 2:
                raise PluginSourceReleaseError("plugin source tar inventory is invalid")
            for member in members:
                if member.pax_headers or member.linkname or member.name == f"{ARCHIVE_ROOT}/":
                    raise PluginSourceReleaseError(
                        "plugin source tar member metadata is unsupported"
                    )
                if member.name == ARCHIVE_ROOT:
                    if not member.isdir() or directories:
                        raise PluginSourceReleaseError("plugin source tar root is invalid")
                    directories.add("")
                    continue
                prefix = f"{ARCHIVE_ROOT}/"
                if not member.name.startswith(prefix):
                    raise PluginSourceReleaseError("plugin source tar member escapes its root")
                relative = _safe_relative(member.name.removeprefix(prefix).removesuffix("/"))
                collision = unicodedata.normalize("NFC", relative).casefold()
                if collision in collision_keys:
                    raise PluginSourceReleaseError("plugin source tar repeats a path")
                collision_keys.add(collision)
                if member.isdir():
                    directories.add(relative)
                    continue
                if not member.isreg() or member.size < 0 or member.size > _MAX_TAR_BYTES:
                    raise PluginSourceReleaseError(
                        "plugin source tar contains a link or special entry"
                    )
                stream = archive.extractfile(member)
                if stream is None:
                    raise PluginSourceReleaseError("plugin source tar file is unreadable")
                contents = stream.read(member.size + 1)
                if len(contents) != member.size:
                    raise PluginSourceReleaseError("plugin source tar file is truncated")
                files[relative] = ArchiveFile(member.mode, contents)
    except (OSError, tarfile.TarError, UnicodeError) as exc:
        raise PluginSourceReleaseError("plugin source archive is not valid USTAR") from exc
    expected_directories = {"", *_archive_directories(files)}
    if "" not in directories or directories - expected_directories:
        raise PluginSourceReleaseError("plugin source tar directory inventory contains extras")
    if directories != expected_directories:
        raise PluginSourceReleaseError("plugin source tar directory inventory is incomplete")
    return files


def read_archive_file(path: Path) -> bytes:
    """Descriptor-read one canonical, stable, non-hardlinked archive file."""

    path = _canonical_archive_path(path)
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size <= 0
            or before.st_size > _MAX_ARCHIVE_BYTES
        ):
            raise PluginSourceReleaseError("plugin source artifact is not one private regular file")
        contents = bytearray()
        while len(contents) <= _MAX_ARCHIVE_BYTES:
            chunk = os.read(
                descriptor,
                min(1024 * 1024, _MAX_ARCHIVE_BYTES + 1 - len(contents)),
            )
            if not chunk:
                break
            contents.extend(chunk)
        after = os.fstat(descriptor)
        if len(contents) != before.st_size or _stable_file(before) != _stable_file(after):
            raise PluginSourceReleaseError("plugin source artifact changed while it was read")
        return bytes(contents)
    except OSError as exc:
        raise PluginSourceReleaseError("plugin source artifact is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def publish_file_no_replace(output: Path, contents: bytes) -> PublishedFileIdentity:
    """Atomically link one flushed private stage into an absent bound parent."""

    parent_descriptor = -1
    descriptor = -1
    temporary: str | None = None
    published = False
    try:
        parent_descriptor = os.open(
            output.parent,
            os.O_RDONLY
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
        parent_binding = _directory_binding(os.fstat(parent_descriptor))
        if _directory_binding(output.parent.lstat()) != parent_binding:
            raise PluginSourceReleaseError("plugin source artifact parent binding changed")
        for _attempt in range(16):
            candidate = f".{output.name}.stage-{secrets.token_hex(12)}"
            try:
                descriptor = os.open(
                    candidate,
                    os.O_RDWR
                    | os.O_CREAT
                    | os.O_EXCL
                    | getattr(os, "O_CLOEXEC", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                    dir_fd=parent_descriptor,
                )
                temporary = candidate
                break
            except FileExistsError:
                continue
        if descriptor < 0 or temporary is None:
            raise PluginSourceReleaseError("plugin source artifact stage name is unavailable")
        os.fchmod(descriptor, 0o600)
        view = memoryview(contents)
        written = 0
        while written < len(view):
            count = os.write(descriptor, view[written:])
            if count <= 0:
                raise PluginSourceReleaseError("plugin source artifact staging write failed")
            written += count
        os.fsync(descriptor)
        staged = os.fstat(descriptor)
        if (
            not stat.S_ISREG(staged.st_mode)
            or stat.S_IMODE(staged.st_mode) != 0o600
            or staged.st_nlink != 1
            or staged.st_uid != os.geteuid()
            or staged.st_dev != parent_binding[0]
            or staged.st_size != len(contents)
        ):
            raise PluginSourceReleaseError("plugin source artifact stage identity is invalid")
        if _directory_binding(output.parent.lstat()) != parent_binding:
            raise PluginSourceReleaseError("plugin source artifact parent binding changed")
        try:
            os.link(
                temporary,
                output.name,
                src_dir_fd=parent_descriptor,
                dst_dir_fd=parent_descriptor,
                follow_symlinks=False,
            )
        except FileExistsError as exc:
            raise PluginSourceReleaseError("plugin source artifact output already exists") from exc
        published = True
        if not _unlink_exact_descriptor_name(
            parent_descriptor,
            temporary,
            descriptor=descriptor,
        ):
            raise PluginSourceReleaseError(
                "plugin source artifact stage exact-inode cleanup failed"
            )
        temporary = None
        named = os.stat(output.name, dir_fd=parent_descriptor, follow_symlinks=False)
        final = os.fstat(descriptor)
        os.lseek(descriptor, 0, os.SEEK_SET)
        reread = bytearray()
        while chunk := os.read(descriptor, 1024 * 1024):
            reread.extend(chunk)
        if (
            _stable_file(named) != _stable_file(final)
            or final.st_nlink != 1
            or bytes(reread) != contents
            or _directory_binding(output.parent.lstat()) != parent_binding
        ):
            raise PluginSourceReleaseError("published plugin source artifact identity changed")
        return PublishedFileIdentity(
            parent_binding=parent_binding,
            file_device=final.st_dev,
            file_inode=final.st_ino,
        )
    except BaseException as exc:
        cleanup_ok = True
        if published and parent_descriptor >= 0 and descriptor >= 0:
            cleanup_ok = _unlink_exact_descriptor_name(
                parent_descriptor,
                output.name,
                descriptor=descriptor,
            )
        if temporary is not None and parent_descriptor >= 0 and descriptor >= 0:
            cleanup_ok = (
                _unlink_exact_descriptor_name(
                    parent_descriptor,
                    temporary,
                    descriptor=descriptor,
                )
                and cleanup_ok
            )
            temporary = None
        if not cleanup_ok:
            raise PluginSourceReleaseError(
                "plugin source artifact publication exact-inode cleanup failed"
            ) from exc
        if isinstance(exc, OSError):
            if exc.errno == errno.EEXIST:
                raise PluginSourceReleaseError(
                    "plugin source artifact output already exists"
                ) from exc
            raise PluginSourceReleaseError("plugin source artifact publication failed") from exc
        raise
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if parent_descriptor >= 0:
            os.close(parent_descriptor)


def rollback_published_file(output: Path, identity: PublishedFileIdentity) -> bool:
    """Remove only the exact inode linked by ``publish_file_no_replace``."""

    if not isinstance(output, Path) or type(identity) is not PublishedFileIdentity:
        return False
    parent_descriptor = -1
    try:
        if (
            output != output.expanduser().absolute()
            or output.parent.resolve(strict=True) != output.parent
        ):
            return False
        parent_descriptor = os.open(
            output.parent,
            os.O_RDONLY
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
        if (
            _directory_binding(os.fstat(parent_descriptor)) != identity.parent_binding
            or _directory_binding(output.parent.lstat()) != identity.parent_binding
        ):
            return False
        return _unlink_exact_identity(
            parent_descriptor,
            output.name,
            expected=(identity.file_device, identity.file_inode),
        )
    except OSError:
        return False
    finally:
        if parent_descriptor >= 0:
            os.close(parent_descriptor)


def _canonical_archive_path(path: Path) -> Path:
    if not isinstance(path, Path):
        raise PluginSourceReleaseError("plugin source artifact path must be a Path")
    expanded = path.expanduser()
    try:
        absolute = expanded.absolute()
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise PluginSourceReleaseError("plugin source artifact is unavailable") from exc
    if absolute != resolved:
        raise PluginSourceReleaseError("plugin source artifact path must be canonical")
    return resolved


def _normalize_tar_info(
    info: tarfile.TarInfo,
    *,
    mode: int,
    size: int,
    epoch: int,
    kind: str,
) -> None:
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = epoch
    info.mode = mode
    info.size = size
    info.type = tarfile.DIRTYPE if kind == "directory" else tarfile.REGTYPE


def _archive_directories(files: Mapping[str, object]) -> tuple[str, ...]:
    directories = {
        parent.as_posix()
        for path in files
        for parent in PurePosixPath(path).parents
        if parent != PurePosixPath(".")
    }
    return tuple(sorted(directories, key=lambda value: (len(PurePosixPath(value).parts), value)))


def _unlink_exact_descriptor_name(
    parent_descriptor: int,
    name: str,
    *,
    descriptor: int,
) -> bool:
    try:
        opened = os.fstat(descriptor)
        return _unlink_exact_identity(
            parent_descriptor,
            name,
            expected=(opened.st_dev, opened.st_ino),
        )
    except OSError:
        return False


def _unlink_exact_identity(
    parent_descriptor: int,
    name: str,
    *,
    expected: tuple[int, int],
) -> bool:
    """Best-effort conditional unlink under the trusted same-user host boundary."""

    try:
        named = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if (named.st_dev, named.st_ino) != expected:
        return False
    try:
        os.unlink(name, dir_fd=parent_descriptor)
        os.fsync(parent_descriptor)
    except OSError:
        return False
    return True


def _safe_relative(value: object) -> str:
    if type(value) is not str or _SAFE_PATH_PATTERN.fullmatch(value) is None:
        raise PluginSourceReleaseError("plugin source archive path is not canonical ASCII")
    path = PurePosixPath(value)
    if (
        not value
        or value != value.strip()
        or path.is_absolute()
        or value != path.as_posix()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise PluginSourceReleaseError("plugin source archive path is unsafe")
    return value


def _stable_file(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_nlink,
        status.st_uid,
        status.st_gid,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
        getattr(status, "st_flags", 0),
    )


def _directory_binding(status: os.stat_result) -> tuple[int, ...]:
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.geteuid():
        raise PluginSourceReleaseError("plugin source artifact parent is not a trusted directory")
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        getattr(status, "st_flags", 0),
    )


__all__ = (
    "ArchiveFile",
    "MAX_ARCHIVE_FILES",
    "PublishedFileIdentity",
    "publish_file_no_replace",
    "read_archive_file",
    "read_normalized_archive",
    "render_archive",
    "rollback_published_file",
)
