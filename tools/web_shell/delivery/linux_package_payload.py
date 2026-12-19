"""Read-only inventory and exact copying for disposable native Linux packages."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from itertools import chain
from pathlib import Path

from branespace.app.runtime.desktop.files import directory
from tools.release_foundation.errors import ReleaseValidationError

MAX_ENTRIES = 50_000
MAX_BYTES = 2 * 1024**3


def inventory(root: Path) -> dict[str, dict]:
    """Project shared install modes, retaining every directory, byte and link.

    This is local preparation evidence, not a replacement for release admission.
    The selected source must be stable and owned by this user or root; same-user
    concurrent mutation remains outside the preparation trust model.
    """
    if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
        raise ReleaseValidationError("Package input must be a canonical absolute directory")
    for parent in root.parents:
        info = parent.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid not in {0, os.getuid()}
            or info.st_mode & 0o022
            and not info.st_mode & stat.S_ISVTX
        ):
            raise ReleaseValidationError("Package input has an unsafe ancestor directory")
    records = {}
    total = 0
    for path in chain((root,), root.rglob("*")):
        info = path.lstat()
        name = path.relative_to(root).as_posix()
        if any(ord(c) < 32 or ord(c) == 127 for c in name):
            raise ReleaseValidationError("Package paths contain control characters")
        if info.st_uid not in {0, os.getuid()}:
            raise ReleaseValidationError("Package input has a foreign owner")
        if stat.S_ISLNK(info.st_mode):
            target = os.readlink(path)
            if (
                Path(target).is_absolute()
                or any(ord(c) < 32 or ord(c) == 127 for c in target)
                or not path.resolve(strict=True).is_relative_to(root)
            ):
                raise ReleaseValidationError("Package link escapes its application")
            record = {"link": target}
        elif info.st_mode & 0o7022:
            raise ReleaseValidationError("Package input has unsafe permissions")
        elif stat.S_ISDIR(info.st_mode):
            record = {"directory": True, "mode": 0o755}
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (before.st_dev, before.st_ino, before.st_mode, before.st_nlink) != (
                    info.st_dev,
                    info.st_ino,
                    info.st_mode,
                    1,
                ):
                    raise ReleaseValidationError("Package file changed during capture")
                total += before.st_size
                if total > MAX_BYTES:
                    raise ReleaseValidationError("Package input exceeds its byte limit")
                hasher = hashlib.sha256()
                remaining = before.st_size
                while remaining:
                    chunk = stream.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ReleaseValidationError("Package file was truncated during capture")
                    hasher.update(chunk)
                    remaining -= len(chunk)
                if stream.read(1):
                    raise ReleaseValidationError("Package file grew during capture")
                digest = hasher.hexdigest()
                after = os.fstat(stream.fileno())
                if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size,
                    after.st_mtime_ns,
                    after.st_ctime_ns,
                ):
                    raise ReleaseValidationError("Package file changed during capture")
            record = {
                "sha256": digest,
                "size": before.st_size,
                "mode": 0o755 if info.st_mode & 0o111 else 0o644,
            }
        else:
            raise ReleaseValidationError("Package input contains a special or multiply linked file")
        records[name] = record
        if len(records) > MAX_ENTRIES:
            raise ReleaseValidationError("Package input exceeds its entry limit")
    return dict(sorted(records.items()))


def inventory_digest(records: dict) -> str:
    return hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def copy_payload(source: Path, destination: Path, expected: dict) -> None:
    directory(destination.parent)
    # Fresh files/directories discard source xattrs/ACLs. copytree's directory
    # copystat would retain them even with copyfile selected for regular files.
    links = []
    for name, record in expected.items():
        target = destination / name
        if "directory" in record:
            target.mkdir(mode=0o755)
        elif "link" in record:
            # A link that leaves the tree and re-enters by its build name breaks on relocation.
            origin = source / Path(name).parent / record["link"]
            for parent in origin.parents:
                if parent.name == ".." and not parent.resolve(strict=True).is_relative_to(source):
                    raise ReleaseValidationError("Package link leaves its application")
            links.append((target, record["link"]))
        else:
            shutil.copyfile(source / name, target, follow_symlinks=False)
        if "link" not in record:
            target.chmod(record["mode"])
    for target, link in links:
        target.symlink_to(link)
    if inventory(destination) != expected or inventory(source) != expected:
        raise ReleaseValidationError("Application changed while preparing its package")
