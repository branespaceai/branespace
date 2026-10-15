"""Recover missing standalone-Python notices from exact upstream source inputs.

The upstream build manifest and component archives are immutable inputs. Nothing
is downloaded or executed, and no license-policy or publication decision is made.
"""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError

BUILD_COMMIT = "9e40cba825ca0997a01cab9f60a0b15ffb976af2"
MANIFEST_SHA256 = "0a176490488b79448ef66087e480bf0966c8450849ff0c168a9a26cd1756abea"
MANIFEST_URL = (
    "https://github.com/astral-sh/python-build-standalone/blob/"
    f"{BUILD_COMMIT}/pythonbuild/downloads.json"
)
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_MEMBERS = 1500
MAX_UNPACKED_BYTES = 32 * 1024 * 1024
MAX_NOTICE_BYTES = 64 * 1024


@dataclass(frozen=True)
class NoticeSource:
    name: str
    version: str
    sha256: str
    size: int
    license_ids: tuple[str, ...]
    notice_members: tuple[tuple[str, str], ...]

    @property
    def root(self) -> str:
        return f"cpython-source-deps-{self.name}-{self.version}"

    @property
    def url(self) -> str:
        return (
            "https://github.com/python/cpython-source-deps/archive/refs/tags/"
            f"{self.name}-{self.version}.tar.gz"
        )


SOURCES = (
    NoticeSource(
        "zstd",
        "1.5.7",
        "f24b52470d12f466e9fa4fcc94e6c530625ada51d7b36de7fdc6ed7e6f499c8e",
        2440298,
        ("BSD-3-Clause",),
        (("LICENSE", "LICENSE.zstd.txt"), ("COPYING", "LICENSE.zstd.COPYING.txt")),
    ),
    NoticeSource(
        "zlib-ng",
        "2.2.4",
        "00bbd88709bc416cb96160ab61d3e1c8f76e106799af7328d0fe434dc7dd5004",
        2415819,
        ("Zlib",),
        (("LICENSE.md", "LICENSE.zlib-ng.txt"),),
    ),
)


@dataclass(frozen=True)
class NoticeInputs:
    build_manifest: Path
    zstd_source: Path
    zlib_ng_source: Path


@dataclass(frozen=True)
class NoticeSupplement:
    manifest: bytes
    licenses: dict[str, bytes]
    report: dict[str, object]


def _notices(contents: bytes, spec: NoticeSource) -> tuple[dict[str, bytes], dict[str, object]]:
    requested = {
        f"{spec.root}/{member}": f"licenses/{name}" for member, name in spec.notice_members
    }
    captured: dict[str, bytes] = {}
    records: dict[str, object] = {}
    names: set[str] = set()
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(contents), mode="r|gz") as archive:
            for member in archive:
                path = PurePosixPath(member.name)
                if (
                    path.as_posix() != member.name
                    or path.is_absolute()
                    or ".." in path.parts
                    or not path.parts
                    or path.parts[0] != spec.root
                    or "\\" in member.name
                    or any(ord(c) < 32 or ord(c) == 127 for c in member.name)
                    or len(member.name) > 1024
                    or member.name in names
                ):
                    raise ReleaseValidationError("Python notice source has a noncanonical entry")
                names.add(member.name)
                total += member.size
                if len(names) > MAX_MEMBERS or member.size < 0 or total > MAX_UNPACKED_BYTES:
                    raise ReleaseValidationError("Python notice source exceeds inspection bounds")
                if not (member.isfile() or member.isdir() or member.issym()):
                    raise ReleaseValidationError("Python notice source has an unsupported entry")
                if member.name not in requested:
                    continue
                if not member.isfile() or not 0 < member.size <= MAX_NOTICE_BYTES:
                    raise ReleaseValidationError(
                        "Python source notice must be a bounded regular file"
                    )
                with archive.extractfile(member) as stream:
                    raw = stream.read(MAX_NOTICE_BYTES + 1)
                text = raw.decode("utf-8")
                if len(raw) != member.size or not text.strip() or "\0" in text:
                    raise ReleaseValidationError(
                        "Python source notice is empty, binary or truncated"
                    )
                destination = requested[member.name]
                captured[destination] = raw
                records[destination] = {
                    "source_member": member.name,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "bytes": len(raw),
                }
    except (tarfile.TarError, OSError, EOFError, UnicodeError) as error:
        raise ReleaseValidationError("Python notice source is unreadable") from error
    if set(captured) != set(requested.values()):
        raise ReleaseValidationError("Python source archive lacks an expected notice")
    return captured, records


def inspect_source_notices(inputs: NoticeInputs) -> NoticeSupplement:
    manifest = read_regular_input(inputs.build_manifest, label="Python build download manifest")
    if len(manifest) > 256 * 1024 or hashlib.sha256(manifest).hexdigest() != MANIFEST_SHA256:
        raise ReleaseValidationError("Python build manifest differs from its exact source pin")
    try:
        entries = json.loads(manifest, object_pairs_hook=json_object_without_duplicate_keys)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ReleaseValidationError("Python build manifest is not unique-key JSON") from error
    if not isinstance(entries, dict):
        raise ReleaseValidationError("Python build manifest is not an object")
    paths = {"zstd": inputs.zstd_source, "zlib-ng": inputs.zlib_ng_source}
    licenses: dict[str, bytes] = {}
    components = {}
    for spec in SOURCES:
        expected = {
            "url": spec.url,
            "size": spec.size,
            "sha256": spec.sha256,
            "version": spec.version,
            "licenses": list(spec.license_ids),
            "license_file": f"LICENSE.{spec.name}.txt",
        }
        entry = entries.get(spec.name)
        if not isinstance(entry, dict) or any(entry.get(k) != v for k, v in expected.items()):
            raise ReleaseValidationError("Python component differs from its pinned build manifest")
        contents = read_regular_input(paths[spec.name], label="Python native dependency source")
        if (
            not 0 < len(contents) <= MAX_SOURCE_BYTES
            or len(contents) != spec.size
            or hashlib.sha256(contents).hexdigest() != spec.sha256
        ):
            raise ReleaseValidationError("Python native dependency source differs from its pin")
        texts, records = _notices(contents, spec)
        licenses.update(texts)
        components[spec.name] = {**expected, "retained_notices": records}
    return NoticeSupplement(
        manifest,
        licenses,
        {
            "build_commit": BUILD_COMMIT,
            "build_manifest": {"url": MANIFEST_URL, "sha256": MANIFEST_SHA256},
            "components": components,
            "license_policy_approved": False,
            "limits": [
                "Source notices supplement missing texts; the upstream PYTHON.json stays unchanged.",
                "License identifiers are upstream declarations, not a redistribution decision.",
                "The zstd alternative COPYING text is retained alongside its declared BSD notice.",
            ],
        },
    )
