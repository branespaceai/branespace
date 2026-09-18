"""Authenticated npm cacache tarball capture for Web Shell legal evidence."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
import tarfile
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.web_shell.legal.web_shell_legal_support import (
    FileRecord,
    LegalInputError,
    canonical_existing_path,
    capture_regular_file,
    digest,
    record_tree_digest,
)

MAX_TARBALL_BYTES = 128 * 1024 * 1024
MAX_PACKAGE_BYTES = 256 * 1024 * 1024
MAX_PACKAGE_FILES = 50_000
_SHA512_INTEGRITY = re.compile(r"sha512-([A-Za-z0-9+/]{86}==)\Z")


@dataclass(frozen=True, slots=True)
class AuthenticatedTarball:
    """One lock-addressed npm tarball and its safely decoded package tree."""

    cache_path: str
    files: tuple[FileRecord, ...]
    integrity: str
    retained: dict[str, bytes]
    size: int
    tarball_sha256: str
    tree_sha256: str

    def cache_record(
        self,
        *,
        lock_path: str,
        name: str,
        version: str,
        resolved: str,
        scope: str,
    ) -> dict[str, object]:
        return {
            "integrity": self.integrity,
            "lock_path": lock_path,
            "name": name,
            "resolved": resolved,
            "scope": scope,
            "sha256": self.tarball_sha256,
            "size": self.size,
            "version": version,
        }


def capture_authenticated_tarball(
    npm_cache: Path,
    *,
    integrity: str,
    role: str,
    retain: Callable[[str], bool],
) -> AuthenticatedTarball:
    """Read one cacache content object addressed and authenticated by lock SRI."""

    cache = canonical_existing_path(npm_cache, role="npm cache")
    raw_integrity = integrity_bytes(integrity)
    integrity_hex = raw_integrity.hex()
    relative = PurePosixPath(
        "_cacache",
        "content-v2",
        "sha512",
        integrity_hex[:2],
        integrity_hex[2:4],
        integrity_hex[4:],
    )
    absolute = cache.joinpath(*relative.parts)
    try:
        tarball = capture_regular_file(absolute, role=role, maximum=MAX_TARBALL_BYTES)
    except LegalInputError as exc:
        raise LegalInputError(f"{role} is absent or unsafe in the exact npm cache") from exc
    if hashlib.sha512(tarball).digest() != raw_integrity:
        raise LegalInputError(f"{role} differs from its lock SHA-512 integrity")
    files, retained = _decode_package_tarball(tarball, role=role, retain=retain)
    return AuthenticatedTarball(
        cache_path=relative.as_posix(),
        files=files,
        integrity=integrity,
        retained=retained,
        size=len(tarball),
        tarball_sha256=digest(tarball),
        tree_sha256=record_tree_digest(files),
    )


def integrity_bytes(value: object) -> bytes:
    """Return exact SHA-512 SRI bytes after canonical-base64 validation."""

    if type(value) is not str:
        raise LegalInputError("npm integrity is not exact SHA-512")
    match = _SHA512_INTEGRITY.fullmatch(value)
    if match is None:
        raise LegalInputError("npm integrity is not exact SHA-512")
    try:
        raw = base64.b64decode(match.group(1), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise LegalInputError("npm integrity is not canonical base64") from exc
    if len(raw) != 64 or base64.b64encode(raw).decode("ascii") != match.group(1):
        raise LegalInputError("npm integrity is not exact SHA-512")
    return raw


def _decode_package_tarball(
    contents: bytes,
    *,
    role: str,
    retain: Callable[[str], bool],
) -> tuple[tuple[FileRecord, ...], dict[str, bytes]]:
    if len(contents) < 18 or contents[:3] != b"\x1f\x8b\x08":
        raise LegalInputError(f"{role} is not an npm gzip tarball")
    records: list[FileRecord] = []
    retained: dict[str, bytes] = {}
    paths: set[str] = set()
    collision_keys: set[str] = set()
    package_root: str | None = None
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(contents), mode="r:gz", errorlevel=2) as archive:
            for member in archive:
                root, relative = _member_path(member, role=role)
                if package_root is None:
                    package_root = root
                elif root != package_root:
                    raise LegalInputError(f"{role} contains multiple package roots")
                if relative is None:
                    continue
                if not member.isreg() or member.sparse is not None:
                    raise LegalInputError(f"{role} contains a nonregular package member")
                if member.size < 0 or member.size > MAX_PACKAGE_BYTES:
                    raise LegalInputError(f"{role} contains an oversized package member")
                collision = unicodedata.normalize("NFC", relative).casefold()
                if relative in paths or collision in collision_keys:
                    raise LegalInputError(f"{role} contains duplicate or aliased package paths")
                paths.add(relative)
                collision_keys.add(collision)
                total += member.size
                if len(paths) > MAX_PACKAGE_FILES or total > MAX_PACKAGE_BYTES:
                    raise LegalInputError(f"{role} exceeds its decoded package bounds")
                stream = archive.extractfile(member)
                if stream is None:
                    raise LegalInputError(f"{role} package member cannot be read")
                payload = stream.read(member.size + 1)
                if len(payload) != member.size:
                    raise LegalInputError(f"{role} package member size differs")
                record = FileRecord(relative, len(payload), digest(payload))
                records.append(record)
                if retain(relative):
                    retained[relative] = payload
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise LegalInputError(f"{role} npm tarball is malformed") from exc
    ordered = tuple(sorted(records, key=lambda item: item.path))
    if not ordered or "package.json" not in {record.path for record in ordered}:
        raise LegalInputError(f"{role} npm tarball omits package.json")
    return ordered, dict(sorted(retained.items()))


def _member_path(member: tarfile.TarInfo, *, role: str) -> tuple[str, str | None]:
    name = member.name
    if (
        type(name) is not str
        or not name
        or "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or member.islnk()
        or member.issym()
        or member.ischr()
        or member.isblk()
        or member.isfifo()
    ):
        raise LegalInputError(f"{role} contains an unsafe package member")
    pure = PurePosixPath(name)
    if pure.as_posix() != name.rstrip("/") or any(part in {"", ".", ".."} for part in pure.parts):
        raise LegalInputError(f"{role} contains an ambiguous package path")
    if not pure.parts:
        raise LegalInputError(f"{role} contains a member outside the package root")
    root = pure.parts[0]
    _safe_relative(root, role=role)
    if len(pure.parts) == 1:
        if member.isdir():
            return root, None
        raise LegalInputError(f"{role} package root member is invalid")
    relative = PurePosixPath(*pure.parts[1:]).as_posix()
    _safe_relative(relative, role=role)
    if member.isdir():
        return root, None
    return root, relative


def _safe_relative(value: str, *, role: str) -> None:
    try:
        encoded = value.encode("utf-8")
    except UnicodeError as exc:
        raise LegalInputError(f"{role} package path is not UTF-8") from exc
    pure = PurePosixPath(value)
    if (
        not value
        or len(encoded) > 4096
        or len(pure.parts) > 64
        or pure.is_absolute()
        or pure.as_posix() != value
        or any(
            part in {"", ".", ".."}
            or len(part.encode("utf-8")) > 255
            or any(ord(character) < 0x20 or ord(character) == 0x7F for character in part)
            for part in pure.parts
        )
    ):
        raise LegalInputError(f"{role} contains an unsafe package path")
