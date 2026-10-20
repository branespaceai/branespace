"""Local application inspection and native publication, never download authentication."""

from __future__ import annotations

import ctypes
import hashlib
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from .files import DesktopServiceError, directory, json_bytes
from .inputs import directory as application_directory

MAX_ENTRIES = 100_000
MAX_BYTES = 8 * 1024**3


def fingerprint(root: Path, *, flush: bool = False) -> str:
    """Bind file bytes, modes and contained relative links, not mutable Finder data.

    This detects changed local input; it does not authenticate its publisher or
    isolate a hostile process running as the same OS user.
    """
    directory(root)
    return _fingerprint(root, owner=os.getuid(), flush=flush)


def shared_fingerprint(root: Path) -> str:
    """Read the native package owner's immutable tree without granting writes.

    Package coordination retains native custody separately. Matching this digest
    proves bytes/ownership only, never download authenticity or idle consumers.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise DesktopServiceError("invalid_app_bundle")
    application_directory(root)
    return _fingerprint(root, owner=0, flush=False)


def _fingerprint(root: Path, *, owner: int, flush: bool) -> str:
    digest = hashlib.sha256()
    count = total = 0
    pending = [root]
    directories = []
    while pending:
        path = pending.pop()
        count += 1
        if count > MAX_ENTRIES:
            raise DesktopServiceError("invalid_app_bundle")
        before = path.lstat()
        if before.st_uid != owner or (not stat.S_ISLNK(before.st_mode) and before.st_mode & 0o022):
            raise DesktopServiceError("invalid_app_bundle")
        item = {"path": path.relative_to(root).as_posix(), "mode": stat.S_IMODE(before.st_mode)}
        if stat.S_ISDIR(before.st_mode):
            item["kind"] = "directory"
            directories.append(path)
            pending.extend(sorted(path.iterdir(), reverse=True))
        elif stat.S_ISLNK(before.st_mode):
            target = os.readlink(path)
            if Path(target).is_absolute() or not path.resolve(strict=True).is_relative_to(root):
                raise DesktopServiceError("invalid_app_bundle")
            item.update(kind="link", target=target)
        elif stat.S_ISREG(before.st_mode) and before.st_nlink == 1:
            total += before.st_size
            if total > MAX_BYTES:
                raise DesktopServiceError("invalid_app_bundle")
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                    raise DesktopServiceError("replacement_changed")
                content = hashlib.sha256()
                remaining = before.st_size
                while remaining:
                    block = stream.read(min(remaining, 1024 * 1024))
                    if not block:
                        raise DesktopServiceError("replacement_changed")
                    content.update(block)
                    remaining -= len(block)
                if stream.read(1):
                    raise DesktopServiceError("replacement_changed")
                item.update(kind="file", sha256=content.hexdigest())
                if flush:
                    os.fsync(stream.fileno())
        else:
            raise DesktopServiceError("invalid_app_bundle")
        after = path.lstat()
        if any(
            getattr(before, key) != getattr(after, key)
            for key in (
                "st_dev",
                "st_ino",
                "st_mode",
                "st_uid",
                "st_nlink",
                "st_size",
                "st_mtime_ns",
                "st_ctime_ns",
            )
        ):
            raise DesktopServiceError("replacement_changed")
        digest.update(json_bytes(item))
    if flush:
        for path in reversed(directories):
            sync_directory(path)
    return digest.hexdigest()


def identity(app: Path) -> str:
    directory(app)
    path = app / "Contents/Info.plist"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
        raise DesktopServiceError("invalid_app_bundle")
    value = plistlib.loads(path.read_bytes())
    if (
        type(value) is not dict
        or value.get("CFBundleExecutable") != "Branespace"
        or value.get("CFBundlePackageType") != "APPL"
        or type(value.get("CFBundleIdentifier")) is not str
        or not value["CFBundleIdentifier"].startswith("ai.branespace.desktop")
    ):
        raise DesktopServiceError("invalid_app_bundle")
    return value["CFBundleIdentifier"]


def run(command: list[str], *, user_home: Path, timeout: int) -> bytes:
    try:
        result = subprocess.run(
            command,
            cwd="/",
            env={"HOME": str(user_home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise DesktopServiceError("replacement_unverified") from error
    if result.returncode or len(result.stdout) > 8192:
        raise DesktopServiceError("replacement_unverified")
    return result.stdout


def verify(app: Path, *, user_home: Path) -> None:
    """Use that bundle's isolated interpreter; verification cannot initialize a home."""
    with tempfile.TemporaryDirectory(prefix="bs-check-", dir="/tmp") as temporary:
        home = Path(temporary).resolve() / "instance"
        resources = app / "Contents/Resources"
        output = run(
            [
                str(resources / "runtime/bin/python3.14"),
                "-I",
                "-B",
                "-m",
                "branespace",
                "shell",
                "desktop",
                "verify",
                "--resources",
                str(resources),
                "--home",
                str(home),
            ],
            user_home=user_home,
            timeout=120,
        )
        if output.strip() != b'{"state":"verified"}' or home.exists():
            raise DesktopServiceError("invalid_app_bundle")


def copy(source: Path, target: Path, *, user_home: Path) -> None:
    if target.exists() or target.is_symlink():
        raise DesktopServiceError("replacement_changed")
    if sys.platform == "linux":
        # The caller binds the source and staged trees with fingerprint before
        # any update preparation. Preserve contained links instead of following
        # them; regular files get fresh inodes and copy2 retains available metadata.
        shutil.copytree(source, target, symlinks=True)
        return
    # ditto retains resource forks, extended attributes (including quarantine)
    # and ACLs. Python's copytree alone does not promise macOS metadata custody.
    run(
        ["/usr/bin/ditto", "--rsrc", "--extattr", "--qtn", "--acl", str(source), str(target)],
        user_home=user_home,
        timeout=240,
    )


def require_unused(app: Path) -> None:
    """Conservative observation after owned settlement; never signal unknown PIDs."""
    try:
        result = subprocess.run(
            ["/bin/ps", "-axo", "command=", "-ww"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise DesktopServiceError("replacement_unverified") from error
    if result.returncode or len(result.stdout) > 4 * 1024**2:
        raise DesktopServiceError("replacement_unverified")
    if os.fsencode(str(app) + "/Contents/") in result.stdout:
        raise DesktopServiceError("app_in_use")


def swap(installed: Path, staged: Path) -> None:
    """One filesystem exchange: the previous bundle remains at the staging path.

    Darwin RENAME_SWAP and Linux RENAME_EXCHANGE are 0x2. Unsupported filesystems
    fail without a remove/rename fallback or an automatic reverse exchange.
    """
    if sys.platform == "linux":
        try:
            rename = ctypes.CDLL(None, use_errno=True).renameat2
        except AttributeError as error:
            raise DesktopServiceError("replacement_unverified") from error
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        arguments = (-100, os.fsencode(installed), -100, os.fsencode(staged), 0x2)  # AT_FDCWD
    elif sys.platform == "darwin":
        rename = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True).renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        arguments = (os.fsencode(installed), os.fsencode(staged), 0x2)
    else:
        raise DesktopServiceError("replacement_unverified")
    rename.restype = ctypes.c_int
    if rename(*arguments) != 0:
        raise DesktopServiceError("replacement_unverified")
    sync_directory(installed.parent)
    sync_directory(staged.parent)


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
