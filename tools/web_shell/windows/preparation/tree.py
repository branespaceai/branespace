"""Capture and materialize bounded disposable Windows build trees.

The root always has private native custody. Installer-created children may be
captured as untrusted bytes for wheel verification; only fresh writes produce
the final protected tree. This is build IO, not an application file service.
"""

from __future__ import annotations

import hashlib
import os
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path, PurePosixPath

from branespace.app.runtime.desktop.files import json_bytes, write_bytes
from branespace.bootstrap.windows.custody import create_private_directory, private_directory
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation.python_input import _path

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TREE_BYTES = 512 * 1024 * 1024
MAX_ENTRIES = 32768


@contextmanager
def build_workspace(root: Path, *, failure_file: str = "failure.json"):
    """Reserve a fresh private workspace and retain partial files on failure."""
    create_private_directory(root)
    try:
        yield
    except BaseException as error:
        with suppress(Exception):
            write_bytes(
                root / failure_file,
                json_bytes(
                    {"qualified": False, "error_type": type(error).__name__, "files_retained": True}
                ),
            )
        raise


def native_source_bytes(name: str, raw: bytes) -> bytes:
    """Normalize native build text across Git checkouts and preserve binary resources."""
    if PurePosixPath(name).suffix.lower() in {".c", ".h", ".manifest", ".ps1", ".rc"}:
        return raw.replace(b"\r\n", b"\n")
    return raw


def _facts(api, handle, *, private: bool):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    if private and api.security.inspect(handle) != "mutable":
        raise ReleaseValidationError("Windows build tree lost private file custody")
    return facts


def write_file(api, parent, name: str, raw: bytes) -> None:
    """Create one new protected file, including an empty module or RECORD marker."""
    if _path(name) != PurePosixPath(name).name or len(raw) > MAX_FILE_BYTES:
        raise ReleaseValidationError("Windows build file exceeds its bound")
    with api.security.descriptor("mutable") as security:
        handle = api.open(parent, name, directory=False, create=True, descriptor=security)
    try:
        api.write(handle, raw)
        api.flush(handle)
        facts = _facts(api, handle, private=True)
        if facts.size != len(raw) or api.read(handle, len(raw)) != raw:
            raise ReleaseValidationError("Windows build file readback differs")
    finally:
        api.close(handle)


def tree_paths(contents: dict[str, bytes | None]) -> set[str]:
    """Validate aliases and file/directory collisions before creating output."""
    directories, aliases, size = set(), {}, 0
    for name, raw in contents.items():
        parts = PurePosixPath(_path(name)).parts
        if raw is not None and (type(raw) is not bytes or len(raw) > MAX_FILE_BYTES):
            raise ReleaseValidationError("Windows build tree has an invalid file")
        size += len(raw) if raw is not None else 0
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            previous = aliases.setdefault(prefix.casefold(), prefix)
            if previous != prefix:
                raise ReleaseValidationError("Windows build tree aliases a path")
            if index < len(parts) or raw is None:
                directories.add(prefix)
    if (
        len(aliases) > MAX_ENTRIES
        or size > MAX_TREE_BYTES
        or any(name in contents and contents[name] is not None for name in directories)
    ):
        raise ReleaseValidationError("Windows build tree is conflicting or exceeds its bound")
    return directories


def write_tree(root: Path, contents: dict[str, bytes | None]) -> None:
    directories = tree_paths(contents)
    create_private_directory(root)
    with private_directory(root) as retained, ExitStack() as stack:
        api, handles = retained.api, {".": retained.handle}
        with api.security.descriptor("mutable") as security:
            for name in sorted(directories, key=lambda p: (p.count("/"), p)):
                path = PurePosixPath(name)
                handle = api.open(
                    handles[path.parent.as_posix()],
                    path.name,
                    directory=True,
                    create=True,
                    descriptor=security,
                )
                stack.callback(api.close, handle)
                _facts(api, handle, private=True)
                handles[name] = handle
        for name, raw in contents.items():
            if raw is not None:
                path = PurePosixPath(name)
                write_file(api, handles[path.parent.as_posix()], path.name, raw)
        for handle in reversed(tuple(handles.values())):
            api.flush(handle)


def read_tree(root: Path, *, private_children: bool = True) -> dict[str, bytes | None]:
    contents, total = {}, 0
    with private_directory(root) as retained:
        api = retained.api

        def visit(parent, prefix):
            nonlocal total
            before = _facts(api, parent, private=not prefix or private_children)
            current = root / prefix if prefix else root
            # Hints select the native open kind only. Native opens reject links,
            # changed types and extra streams; file handles deny write/delete.
            with os.scandir("\\\\?\\" + str(current)) as entries:
                kinds = {entry.name: entry.is_dir(follow_symlinks=False) for entry in entries}
            if set(kinds) != set(api.names(parent)):
                raise ReleaseValidationError("Windows build directory changed")
            for name, directory in kinds.items():
                relative = _path(f"{prefix}/{name}" if prefix else name)
                if len(contents) >= MAX_ENTRIES:
                    raise ReleaseValidationError("Windows build tree exceeds its entry bound")
                with api.opened(parent, name, directory=directory) as handle:
                    facts = _facts(api, handle, private=private_children)
                    if directory:
                        contents[relative] = None
                        visit(handle, relative)
                    else:
                        total += facts.size
                        if facts.size > MAX_FILE_BYTES or total > MAX_TREE_BYTES:
                            raise ReleaseValidationError(
                                "Windows build tree exceeds its byte bound"
                            )
                        raw = api.read(handle, MAX_FILE_BYTES)
                        if (
                            len(raw) != facts.size
                            or _facts(api, handle, private=private_children) != facts
                        ):
                            raise ReleaseValidationError(
                                "Windows build file changed during capture"
                            )
                        contents[relative] = raw
            if (
                set(kinds) != set(api.names(parent))
                or _facts(api, parent, private=not prefix or private_children) != before
            ):
                raise ReleaseValidationError("Windows build directory changed during capture")

        visit(retained.handle, "")
    tree_paths(contents)
    return contents


def inventory(contents: dict[str, bytes | None]) -> dict:
    return {
        name: {"directory": True}
        if raw is None
        else {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        for name, raw in contents.items()
    }
