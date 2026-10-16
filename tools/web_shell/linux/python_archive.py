"""Private, case-sensitive extraction of the exact standalone CPython runtime."""

from __future__ import annotations

import hashlib
import io
import os
import posixpath
import stat
import tarfile
from pathlib import Path, PurePosixPath

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import native, python_input


def require_case_sensitive(directory: Path) -> None:
    """Terminfo includes distinct names differing only in case; never merge them."""
    first = directory / ".brane-case-probe"
    second = directory / ".BRANE-CASE-PROBE"
    first.write_bytes(b"case-sensitive extraction probe")
    try:
        if second.exists():
            raise ReleaseValidationError("Python extraction needs a case-sensitive filesystem")
    finally:
        first.unlink()


def _link_target(name: str, target: str) -> str:
    if (
        not target
        or len(target) > 1024
        or PurePosixPath(target).is_absolute()
        or "\\" in target
        or any(ord(c) < 32 or ord(c) == 127 for c in target)
    ):
        raise ReleaseValidationError("Python runtime link has an unsafe target")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
    if resolved == ".." or resolved.startswith("../"):
        raise ReleaseValidationError("Python runtime link escapes the runtime")
    return resolved


def extract_runtime(archive_path: Path, runtime: Path, *, architecture: str = "aarch64") -> None:
    """Extract install/ only, with links created last and no archive execution."""
    selected = python_input.input_for_architecture(architecture)
    native.private_directory(runtime.parent)
    contents = read_regular_input(archive_path, label="standalone Linux CPython archive")
    if hashlib.sha256(contents).hexdigest() != selected.source_sha256:
        raise ReleaseValidationError("standalone Linux CPython archive digest differs from its pin")
    runtime.mkdir(mode=0o700)
    require_case_sensitive(runtime)
    names: set[str] = set()
    links: dict[str, str] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(contents), mode="r|zst") as archive:
            for member in archive:
                name = python_input._path(member.name).as_posix()
                if name in names:
                    raise ReleaseValidationError("Python archive repeats an entry")
                names.add(name)
                total += member.size
                if (
                    len(names) > python_input.MAX_MEMBERS
                    or member.size < 0
                    or total > python_input.MAX_UNPACKED_BYTES
                ):
                    raise ReleaseValidationError("Python archive exceeds extraction bounds")
                if not (member.isfile() or member.isdir() or member.issym()):
                    raise ReleaseValidationError("Python archive has an unsupported entry")
                if not name.startswith("python/install/"):
                    continue
                relative = name.removeprefix("python/install/")
                destination = runtime / relative
                if member.mode & 0o7000:
                    raise ReleaseValidationError("Python runtime has an unexpected special mode")
                if member.issym():
                    _link_target(relative, member.linkname)
                    links[relative] = member.linkname
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                if member.isdir():
                    destination.mkdir(exist_ok=True)
                else:
                    with archive.extractfile(member) as source, destination.open("xb") as output:
                        remaining = member.size
                        while remaining:
                            chunk = source.read(min(1024 * 1024, remaining))
                            if not chunk:
                                raise ReleaseValidationError("Python runtime member is truncated")
                            output.write(chunk)
                            remaining -= len(chunk)
                    destination.chmod(0o700 if member.mode & 0o111 else 0o600)
        for name, target in links.items():
            if any(parent.as_posix() in links for parent in PurePosixPath(name).parents):
                raise ReleaseValidationError("Python runtime entry traverses an archive link")
            path = runtime / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
        for name in links:
            try:
                target = (runtime / name).resolve(strict=True)
            except (OSError, RuntimeError) as error:
                raise ReleaseValidationError("Python runtime link is dangling or cyclic") from error
            if not target.is_relative_to(runtime):
                raise ReleaseValidationError("Python runtime link resolves outside the runtime")
        for path in runtime.rglob("*"):
            if not path.is_symlink() and path.is_dir():
                path.chmod(0o700)
    except (tarfile.TarError, OSError, EOFError) as error:
        raise ReleaseValidationError("standalone Linux CPython extraction failed") from error


def runtime_inventory(runtime: Path) -> dict[str, dict]:
    """Record private bytes and link targets independently of the installation path."""
    records = {}
    for path in sorted(runtime.rglob("*")):
        info = path.lstat()
        relative = path.relative_to(runtime).as_posix()
        if stat.S_ISLNK(info.st_mode):
            records[relative] = {"link": os.readlink(path)}
        elif stat.S_ISDIR(info.st_mode):
            if stat.S_IMODE(info.st_mode) != 0o700:
                raise ReleaseValidationError("Python runtime directory is not private")
            records[relative] = {"directory": True}
        elif stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) in {0o600, 0o700}:
            captured = native.file_facts(path, label="Python runtime payload")
            records[relative] = {
                "sha256": captured.sha256,
                "bytes": captured.byte_count,
                "mode": stat.S_IMODE(info.st_mode),
            }
        else:
            raise ReleaseValidationError("Python runtime contains an unsafe payload entry")
    return records
