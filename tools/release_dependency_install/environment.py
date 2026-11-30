"""Filesystem-only custody for operator-created release virtual environments."""

from __future__ import annotations

import configparser
import ctypes
import io
import os
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
import zipfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_process_no_output
from tools.release_foundation.python_environment import (
    locked_wheel_scripts,
    validate_locked_pth_policy,
    validate_site_packages_inventory,
)
from tools.release_foundation.trusted_tools import sanitized_release_environment

_MAX_FRESH_ENTRIES = 64
_MAX_INSTALLED_ENTRIES = 32_768
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_FRESH_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_INSTALLED_TOTAL_BYTES = 512 * 1024 * 1024
_MAX_RECORD_BYTES = 16 * 1024 * 1024
_VERSION = "3.14"
_QUALIFIED_BASE = Path("/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14")
_SAFE_PREFIX_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,63})")
_SAFE_LAUNCHER_PATH = re.compile(r"/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class _Entry:
    relative: str
    kind: str
    identity: tuple[int, ...]
    payload: bytes
    xattrs: tuple[tuple[str, bytes], ...]


@dataclass(frozen=True, slots=True)
class FreshEnvironment:
    """One exact, empty, without-pip virtual-environment snapshot."""

    python: Path
    prefix: Path
    site_packages: Path
    base_executable: Path
    prefix_identity: tuple[int, ...]
    prefix_xattrs: tuple[tuple[str, bytes], ...]
    entries: tuple[_Entry, ...]


def inspect_fresh_environment(python: Path) -> FreshEnvironment:
    """Require an exact private CPython 3.14 venv before executing its launcher."""

    launcher = _canonical_launcher_argument(python)
    prefix = launcher.parent.parent
    if prefix.name in {"", ".", ".."} or _SAFE_PREFIX_NAME.fullmatch(prefix.name) is None:
        raise ReleaseValidationError("release Python environment name is unsafe")
    _require_private_prefix(prefix)
    base_executable = qualified_base_executable()
    prefix_identity, prefix_xattrs, entries = _stable_scan(
        prefix,
        maximum_entries=_MAX_FRESH_ENTRIES,
    )
    site_packages = prefix / "lib" / f"python{_VERSION}" / "site-packages"
    expected_directories = {
        "bin",
        "include",
        "lib",
        f"lib/python{_VERSION}",
        f"lib/python{_VERSION}/site-packages",
    }
    actual_directories = {entry.relative for entry in entries if entry.kind == "directory"}
    if actual_directories != expected_directories:
        raise ReleaseValidationError("release Python environment inventory is not fresh")
    if any(entry.relative.startswith(f"lib/python{_VERSION}/site-packages/") for entry in entries):
        raise ReleaseValidationError("release Python site-packages is not empty")

    with _reference_environment(prefix.name, base_executable=base_executable) as reference:
        reference_identity, reference_xattrs, reference_entries = _stable_scan(
            reference,
            maximum_entries=_MAX_FRESH_ENTRIES,
        )
        if (
            stat.S_IMODE(prefix_identity[2]) != 0o700
            or stat.S_IMODE(reference_identity[2]) & 0o7022
            or _xattr_policy(prefix_xattrs) != _xattr_policy(reference_xattrs)
        ):
            raise ReleaseValidationError("release Python environment metadata is not pristine")
        _compare_fresh_entries(
            entries,
            reference_entries,
            prefix=prefix,
            reference=reference,
        )
    launcher_entry = _entry(entries, "bin/python")
    if launcher_entry.kind != "symlink" or launcher.resolve(strict=True) != base_executable:
        raise ReleaseValidationError(
            "release Python launcher does not resolve to qualified CPython"
        )
    return FreshEnvironment(
        python=launcher,
        prefix=prefix,
        site_packages=site_packages,
        base_executable=base_executable,
        prefix_identity=prefix_identity,
        prefix_xattrs=prefix_xattrs,
        entries=entries,
    )


def validate_installed_environment(
    snapshot: FreshEnvironment,
    *,
    expected_packages: Mapping[str, str],
    locked_wheels: Mapping[str, object],
) -> None:
    """Require frozen venv bytes, an exact site closure, and archive-bound launchers."""

    allowed_locked_pth = validate_locked_pth_policy(
        expected_packages=expected_packages,
        locked_wheels=locked_wheels,
    )

    validate_site_packages_inventory(
        snapshot.site_packages,
        expected_packages=expected_packages,
        locked_wheels=locked_wheels,
        allowed_locked_pth=allowed_locked_pth,
    )
    prefix_identity, prefix_xattrs, current = _stable_scan(
        snapshot.prefix,
        maximum_entries=_MAX_INSTALLED_ENTRIES,
    )
    if prefix_identity != snapshot.prefix_identity or prefix_xattrs != snapshot.prefix_xattrs:
        raise ReleaseValidationError("release Python environment root changed")
    original = {entry.relative: entry for entry in snapshot.entries}
    current_by_path = {entry.relative: entry for entry in current}
    new_bin: dict[str, _Entry] = {}
    site_prefix = f"lib/python{_VERSION}/site-packages/"
    for relative, entry in current_by_path.items():
        old = original.get(relative)
        if old is not None:
            if old.kind == "directory":
                if entry.kind != "directory" or entry.identity[:5] != old.identity[:5]:
                    raise ReleaseValidationError("release Python environment authority changed")
            elif entry != old:
                raise ReleaseValidationError("release Python environment bootstrap bytes changed")
            continue
        if relative.startswith(site_prefix):
            continue
        if (
            entry.kind == "file"
            and "/" not in relative.removeprefix("bin/")
            and relative.startswith("bin/")
        ):
            new_bin[relative.removeprefix("bin/")] = entry
            continue
        raise ReleaseValidationError("release Python environment contains foreign material")
    if set(original) - set(current_by_path):
        raise ReleaseValidationError("release Python environment bootstrap material is missing")
    _validate_installed_scripts(
        snapshot,
        new_bin=new_bin,
        locked_wheels=locked_wheels,
    )
    final_identity, final_xattrs, final = _stable_scan(
        snapshot.prefix,
        maximum_entries=_MAX_INSTALLED_ENTRIES,
    )
    if final_identity != prefix_identity or final_xattrs != prefix_xattrs or final != current:
        raise ReleaseValidationError("release Python environment changed during validation")


@contextmanager
def private_install_home() -> Iterator[Path]:
    """Yield disposable private HOME/cache/temp state for the pip bootstrap."""

    root = Path(tempfile.mkdtemp(prefix="branespace-release-install-home-")).resolve()
    os.chmod(root, 0o700)
    for relative in (".cache", ".config", ".local", ".local/share", "tmp"):
        root.joinpath(relative).mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        yield root
    finally:
        _remove_private_tree(root)


def install_environment_variables(home: Path) -> dict[str, str]:
    """Return a non-ambient, cache-free environment for the frozen pip process."""

    environment = sanitized_release_environment()
    environment.update(
        {
            "HOME": str(home),
            "PIP_CONFIG_FILE": "/dev/null",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_CACHE_DIR": "1",
            "PIP_NO_INDEX": "1",
            "PIP_REQUIRE_VIRTUALENV": "1",
            "PYTHONHASHSEED": "0",
            "PYTHONNOUSERSITE": "1",
            "TMPDIR": str(home / "tmp"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
        }
    )
    return environment


def _canonical_launcher_text(path: Path) -> str:
    if not isinstance(path, Path) or not path.is_absolute():
        raise ReleaseValidationError("release Python launcher must be an absolute path")
    launcher = Path(os.path.abspath(path))
    raw = str(launcher)
    if (
        launcher != path
        or launcher.name != "python"
        or launcher.parent.name != "bin"
        or len(raw.encode("ascii", errors="ignore")) != len(raw)
        or len(raw) > 240
        or _SAFE_LAUNCHER_PATH.fullmatch(raw) is None
    ):
        raise ReleaseValidationError("release Python launcher path is not canonical")
    return raw


def _canonical_launcher_argument(path: Path) -> Path:
    launcher = Path(_canonical_launcher_text(path))
    try:
        status = launcher.lstat()
    except OSError as exc:
        raise ReleaseValidationError("release Python launcher is unavailable") from exc
    if not stat.S_ISLNK(status.st_mode) or status.st_uid != os.geteuid():
        raise ReleaseValidationError("release Python launcher identity is unsafe")
    return launcher


def _require_private_prefix(prefix: Path) -> None:
    try:
        resolved = prefix.resolve(strict=True)
        status = prefix.lstat()
    except OSError as exc:
        raise ReleaseValidationError("release Python environment is unavailable") from exc
    if (
        resolved != prefix
        or not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise ReleaseValidationError("release Python environment is not canonical and private")


def qualified_base_executable() -> Path:
    raw = getattr(sys, "_base_executable", "")
    if type(raw) is not str or not raw:
        raise ReleaseValidationError("qualified base Python is unavailable")
    try:
        path = Path(raw).resolve(strict=True)
        status = path.stat()
    except OSError as exc:
        raise ReleaseValidationError("qualified base Python is unavailable") from exc
    if (
        path != _QUALIFIED_BASE
        or not stat.S_ISREG(status.st_mode)
        or status.st_uid != 0
        or stat.S_IMODE(status.st_mode) & 0o002
        or not stat.S_IMODE(status.st_mode) & 0o100
    ):
        raise ReleaseValidationError("qualified base Python identity is unsafe")
    return path


@contextmanager
def _reference_environment(name: str, *, base_executable: Path) -> Iterator[Path]:
    parent = Path(tempfile.mkdtemp(prefix="branespace-release-venv-reference-")).resolve()
    os.chmod(parent, 0o700)
    reference = parent / name
    environment = sanitized_release_environment()
    environment.update({"HOME": str(parent), "TMPDIR": str(parent)})
    try:
        run_process_no_output(
            (
                str(base_executable),
                "-I",
                "-S",
                "-B",
                "-c",
                (
                    "import os,runpy,sys;"
                    "os.umask(0o077);"
                    "sys.argv=['venv','--without-pip',sys.argv[1]];"
                    "runpy.run_module('venv',run_name='__main__')"
                ),
                str(reference),
            ),
            cwd=parent,
            environment=environment,
            timeout_seconds=60,
            label="reference without-pip virtual environment creation",
        )
        yield reference
    finally:
        _remove_private_tree(parent)


def _compare_fresh_entries(
    candidate: tuple[_Entry, ...],
    reference_entries: tuple[_Entry, ...],
    *,
    prefix: Path,
    reference: Path,
) -> None:
    by_path = {entry.relative: entry for entry in candidate}
    expected = {entry.relative: entry for entry in reference_entries}
    if set(by_path) != set(expected):
        raise ReleaseValidationError("release Python environment inventory is not fresh")
    old = str(reference).encode("utf-8")
    new = str(prefix).encode("utf-8")
    for relative, expected_entry in expected.items():
        found = by_path[relative]
        if found.kind != expected_entry.kind:
            raise ReleaseValidationError("release Python environment inventory is not fresh")
        if stat.S_IMODE(found.identity[2]) != stat.S_IMODE(expected_entry.identity[2]):
            raise ReleaseValidationError("release Python environment metadata is not pristine")
        if found.kind == "file":
            expected_payload = expected_entry.payload.replace(old, new)
            if found.payload != expected_payload:
                raise ReleaseValidationError("release Python environment bytes are not pristine")
        elif found.kind == "symlink" and found.payload != expected_entry.payload:
            raise ReleaseValidationError("release Python environment launcher links are invalid")


def _stable_scan(
    root: Path,
    *,
    maximum_entries: int,
) -> tuple[tuple[int, ...], tuple[tuple[str, bytes], ...], tuple[_Entry, ...]]:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    descriptor = -1
    try:
        named = root.lstat()
        descriptor = os.open(root, flags)
        opened = os.fstat(descriptor)
        if _identity(named) != _identity(opened):
            raise ReleaseValidationError("release Python environment root identity is ambiguous")
        root_xattrs = _descriptor_xattrs(descriptor)
        entries = _scan_directory(
            descriptor,
            relative_prefix="",
            maximum_entries=maximum_entries,
        )
        terminal_entries = _scan_directory(
            descriptor,
            relative_prefix="",
            maximum_entries=maximum_entries,
        )
        if terminal_entries != entries:
            raise ReleaseValidationError(
                "release Python environment changed between full snapshots"
            )
        terminal = os.fstat(descriptor)
        named_terminal = root.lstat()
        if (
            _identity(opened) != _identity(terminal)
            or _identity(terminal) != _identity(named_terminal)
            or _descriptor_xattrs(descriptor) != root_xattrs
        ):
            raise ReleaseValidationError("release Python environment root changed")
    except OSError as exc:
        raise ReleaseValidationError("release Python environment could not be scanned") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    _validate_xattr_closure(root_xattrs, entries)
    return _identity(terminal), root_xattrs, entries


def _scan_directory(
    descriptor: int,
    *,
    relative_prefix: str,
    maximum_entries: int,
) -> tuple[_Entry, ...]:
    entries: list[_Entry] = []
    normalized: set[str] = set()
    initial_identity, children = _stable_directory_inventory(descriptor)
    for name, status in children:
        relative = name if not relative_prefix else f"{relative_prefix}/{name}"
        if (
            not name
            or "/" in name
            or "\\" in name
            or "\x00" in name
            or name in {".", ".."}
            or name != unicodedata.normalize("NFC", name)
            or name.casefold() in normalized
        ):
            raise ReleaseValidationError("release Python environment path is unsafe")
        normalized.add(name.casefold())
        kind: str
        payload = b""
        child_entries: tuple[_Entry, ...] = ()
        child_descriptor = -1
        try:
            if stat.S_ISDIR(status.st_mode):
                kind = "directory"
                child_descriptor = _open_child_directory(descriptor, name, expected=status)
                xattrs = _descriptor_xattrs(child_descriptor)
                child_entries = _scan_directory(
                    child_descriptor,
                    relative_prefix=relative,
                    maximum_entries=maximum_entries,
                )
                terminal = os.fstat(child_descriptor)
            elif stat.S_ISREG(status.st_mode):
                kind = "file"
                child_descriptor = _open_child_file(descriptor, name, expected=status)
                xattrs = _descriptor_xattrs(child_descriptor)
                payload = _read_descriptor(child_descriptor, maximum=_MAX_FILE_BYTES)
                terminal = os.fstat(child_descriptor)
            elif stat.S_ISLNK(status.st_mode):
                kind = "symlink"
                child_descriptor = _open_child_symlink(descriptor, name, expected=status)
                xattrs = _descriptor_xattrs(child_descriptor)
                try:
                    payload = os.readlink(name, dir_fd=descriptor).encode()
                except (OSError, UnicodeError) as exc:
                    raise ReleaseValidationError(
                        "release Python environment link is invalid"
                    ) from exc
                terminal = os.fstat(child_descriptor)
            else:
                raise ReleaseValidationError("release Python environment contains a special file")
            named_terminal = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if _identity(status) != _identity(terminal) or _identity(terminal) != _identity(
                named_terminal
            ):
                raise ReleaseValidationError("release Python environment entry changed")
        finally:
            if child_descriptor >= 0:
                os.close(child_descriptor)
        _validate_entry_authority(status, kind=kind)
        entries.append(_Entry(relative, kind, _identity(status), payload, xattrs))
        entries.extend(child_entries)
        total_bytes = sum(len(entry.payload) for entry in entries)
        maximum_total = (
            _MAX_FRESH_TOTAL_BYTES
            if maximum_entries == _MAX_FRESH_ENTRIES
            else _MAX_INSTALLED_TOTAL_BYTES
        )
        if len(entries) > maximum_entries or total_bytes > maximum_total:
            raise ReleaseValidationError("release Python environment inventory exceeds its bound")
    terminal_identity, terminal_children = _stable_directory_inventory(descriptor)
    if terminal_identity != initial_identity or tuple(
        (name, _identity(status)) for name, status in terminal_children
    ) != tuple((name, _identity(status)) for name, status in children):
        raise ReleaseValidationError("release Python environment directory changed")
    return tuple(entries)


def _stable_directory_inventory(
    descriptor: int,
) -> tuple[tuple[int, ...], tuple[tuple[str, os.stat_result], ...]]:
    expected = _identity(os.fstat(descriptor))
    results: list[tuple[tuple[str, tuple[int, ...]], ...]] = []
    statuses: tuple[tuple[str, os.stat_result], ...] = ()
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    for _attempt in range(2):
        listing = os.open(".", flags, dir_fd=descriptor)
        try:
            if _identity(os.fstat(listing)) != expected:
                raise ReleaseValidationError("release Python directory identity changed")
            with os.scandir(listing) as iterator:
                names = tuple(sorted(entry.name for entry in iterator))
            statuses = tuple(
                (name, os.stat(name, dir_fd=descriptor, follow_symlinks=False)) for name in names
            )
            if _identity(os.fstat(listing)) != expected:
                raise ReleaseValidationError("release Python directory identity changed")
        finally:
            os.close(listing)
        results.append(tuple((name, _identity(status)) for name, status in statuses))
    if results[0] != results[1]:
        raise ReleaseValidationError("release Python directory inventory is unstable")
    return expected, statuses


def _open_child_directory(
    parent: int,
    name: str,
    *,
    expected: os.stat_result,
) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    return _open_child(parent, name, flags=flags, expected=expected)


def _open_child_file(parent: int, name: str, *, expected: os.stat_result) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    return _open_child(parent, name, flags=flags, expected=expected)


def _open_child_symlink(parent: int, name: str, *, expected: os.stat_result) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_SYMLINK", 0)
    if not flags & getattr(os, "O_SYMLINK", 0):
        raise ReleaseValidationError("descriptor-safe symlink inspection is unavailable")
    return _open_child(parent, name, flags=flags, expected=expected)


def _open_child(
    parent: int,
    name: str,
    *,
    flags: int,
    expected: os.stat_result,
) -> int:
    descriptor = -1
    try:
        descriptor = os.open(name, flags, dir_fd=parent)
        found = os.fstat(descriptor)
    except OSError as exc:
        if descriptor >= 0:
            os.close(descriptor)
        raise ReleaseValidationError("release Python environment entry is unavailable") from exc
    if _identity(found) != _identity(expected):
        os.close(descriptor)
        raise ReleaseValidationError("release Python environment entry identity is ambiguous")
    return descriptor


def _validate_entry_authority(status: os.stat_result, *, kind: str) -> None:
    permissions = stat.S_IMODE(status.st_mode)
    if status.st_uid != os.geteuid() or status.st_nlink != 1 and kind != "directory":
        raise ReleaseValidationError("release Python environment entry identity is unsafe")
    if kind != "symlink" and permissions & 0o7022:
        raise ReleaseValidationError("release Python environment entry mode is unsafe")
    if kind == "file" and status.st_size > _MAX_FILE_BYTES:
        raise ReleaseValidationError("release Python environment file exceeds its bound")


def _identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
        getattr(status, "st_flags", 0),
    )


def _read_descriptor(descriptor: int, *, maximum: int) -> bytes:
    try:
        before = os.fstat(descriptor)
        os.lseek(descriptor, 0, os.SEEK_SET)
        chunks: list[bytes] = []
        remaining = maximum + 1
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(descriptor)
    except OSError as exc:
        raise ReleaseValidationError("release Python environment file could not be read") from exc
    contents = b"".join(chunks)
    if len(contents) > maximum or _identity(before) != _identity(after):
        raise ReleaseValidationError("release Python environment file changed while read")
    return contents


def _descriptor_xattrs(descriptor: int) -> tuple[tuple[str, bytes], ...]:
    if sys.platform != "darwin":
        raise ReleaseValidationError("qualified xattr custody requires macOS")
    libc = ctypes.CDLL(None, use_errno=True)
    flistxattr = libc.flistxattr
    flistxattr.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int)
    flistxattr.restype = ctypes.c_ssize_t
    size = flistxattr(descriptor, None, 0, 0)
    if size < 0:
        error = ctypes.get_errno()
        raise ReleaseValidationError("release Python xattr inventory is unavailable") from OSError(
            error,
            os.strerror(error),
        )
    if size == 0:
        return ()
    if size > 64 * 1024:
        raise ReleaseValidationError("release Python xattr inventory exceeds its bound")
    names_buffer = ctypes.create_string_buffer(size)
    found = flistxattr(descriptor, names_buffer, size, 0)
    if found != size:
        raise ReleaseValidationError("release Python xattr inventory changed")
    try:
        names = tuple(
            part.decode("utf-8") for part in names_buffer.raw[:found].split(b"\0") if part
        )
    except UnicodeError as exc:
        raise ReleaseValidationError("release Python xattr name is invalid") from exc
    if len(names) != len(set(names)):
        raise ReleaseValidationError("release Python xattr inventory is ambiguous")
    fgetxattr = libc.fgetxattr
    fgetxattr.argtypes = (
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_uint32,
        ctypes.c_int,
    )
    fgetxattr.restype = ctypes.c_ssize_t
    result: list[tuple[str, bytes]] = []
    for name in sorted(names):
        encoded = name.encode("utf-8")
        value_size = fgetxattr(descriptor, encoded, None, 0, 0, 0)
        if value_size < 0 or value_size > 64 * 1024:
            raise ReleaseValidationError("release Python xattr value is unavailable")
        value_buffer = ctypes.create_string_buffer(value_size or 1)
        value_found = fgetxattr(
            descriptor,
            encoded,
            value_buffer,
            value_size,
            0,
            0,
        )
        if value_found != value_size:
            raise ReleaseValidationError("release Python xattr value changed")
        result.append((name, value_buffer.raw[:value_found]))
    if flistxattr(descriptor, None, 0, 0) != size:
        raise ReleaseValidationError("release Python xattr inventory changed")
    return tuple(result)


def _validate_xattr_closure(
    root_xattrs: tuple[tuple[str, bytes], ...],
    entries: tuple[_Entry, ...],
) -> None:
    allowed = {(), root_xattrs}
    if root_xattrs and (
        len(root_xattrs) != 1
        or root_xattrs[0][0] != "com.apple.provenance"
        or len(root_xattrs[0][1]) != 11
    ):
        raise ReleaseValidationError("release Python environment xattr policy is invalid")
    if any(entry.xattrs not in allowed for entry in entries):
        raise ReleaseValidationError("release Python environment contains foreign xattrs")


def _xattr_policy(value: tuple[tuple[str, bytes], ...]) -> tuple[tuple[str, int], ...]:
    return tuple((name, len(contents)) for name, contents in value)


def _validate_installed_scripts(
    snapshot: FreshEnvironment,
    *,
    new_bin: Mapping[str, _Entry],
    locked_wheels: Mapping[str, object],
) -> None:
    expected: dict[str, bytes] = {}
    ruff = locked_wheels.get("ruff")
    if ruff is not None:
        scripts = dict(locked_wheel_scripts(ruff))
        if set(scripts) != {"ruff"}:
            raise ReleaseValidationError("locked Ruff script inventory is invalid")
        expected["ruff"] = scripts["ruff"]
    core = locked_wheels.get("branespace")
    if core is not None:
        contents = getattr(core, "contents", None)
        if type(contents) is not bytes:
            raise ReleaseValidationError("locked Core wheel is invalid")
        expected["branespace"] = core_launcher_bytes(contents, python=snapshot.python)
    if set(new_bin) != set(expected):
        raise ReleaseValidationError("installed script inventory is invalid")
    for name, payload in expected.items():
        entry = new_bin[name]
        if (
            entry.payload != payload
            or stat.S_IMODE(entry.identity[2]) != 0o755
            or entry.xattrs not in {(), snapshot.prefix_xattrs}
        ):
            raise ReleaseValidationError("installed script launcher is invalid")


def core_launcher_bytes(
    wheel_bytes: bytes, *, python: Path, disable_bytecode: bool = True
) -> bytes:
    """Render the installed launcher or the pinned pip wrapper recorded before replacement."""
    launcher = _canonical_launcher_text(python)
    try:
        with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as archive:
            names = tuple(
                name
                for name in archive.namelist()
                if name.endswith(".dist-info/entry_points.txt") and name.count("/") == 1
            )
            if len(names) != 1:
                raise ReleaseValidationError("locked Core entry point inventory is invalid")
            descriptor = archive.read(names[0]).decode("utf-8")
    except (UnicodeError, ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise ReleaseValidationError("locked Core entry point inventory is invalid") from exc
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    try:
        parser.read_string(descriptor)
    except configparser.Error as exc:
        raise ReleaseValidationError("locked Core entry point inventory is invalid") from exc
    if "console_scripts" not in parser or dict(parser["console_scripts"]) != {
        "branespace": "branespace.app.cli.main:main"
    }:
        raise ReleaseValidationError("locked Core entry point inventory is invalid")
    bytecode_setting = "sys.dont_write_bytecode = True\n" if disable_bytecode else ""
    return (
        f"#!{launcher}\n"
        "import sys\n"
        f"{bytecode_setting}"
        "from branespace.app.cli.main import main\n"
        "if __name__ == '__main__':\n"
        "    sys.argv[0] = sys.argv[0].removesuffix('.exe')\n"
        "    sys.exit(main())\n"
    ).encode()


def _entry(entries: tuple[_Entry, ...], relative: str) -> _Entry:
    matches = tuple(entry for entry in entries if entry.relative == relative)
    if len(matches) != 1:
        raise ReleaseValidationError("release Python environment inventory is incomplete")
    return matches[0]


def _remove_private_tree(root: Path) -> None:
    try:
        status = root.lstat()
        resolved = root.resolve(strict=True)
    except OSError:
        return
    if (
        resolved != root
        or not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise ReleaseValidationError("private installer workspace cleanup was refused")
    try:
        shutil.rmtree(root)
    except OSError as exc:
        raise ReleaseValidationError("private installer workspace cleanup failed") from exc


__all__ = (
    "FreshEnvironment",
    "core_launcher_bytes",
    "inspect_fresh_environment",
    "install_environment_variables",
    "private_install_home",
    "qualified_base_executable",
    "validate_installed_environment",
)
