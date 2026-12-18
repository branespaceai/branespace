"""Archive mutation helpers for focused plugin source release tests."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.plugin_source_release.archive_io import (
    ArchiveFile,
    read_normalized_archive,
    render_archive,
)
from tools.plugin_source_release.model import SOURCE_DATE_EPOCH


def archive_sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def rewrite_archive_file(raw: bytes, relative: str, contents: bytes) -> bytes:
    members = read_normalized_archive(raw)
    original = members[relative]
    members[relative] = ArchiveFile(original.mode, contents)
    return render_archive(members)


def rewrite_manifest_path(
    raw: bytes,
    path: tuple[str | int, ...],
    value: object,
) -> bytes:
    members = read_normalized_archive(raw)
    manifest = json.loads(members["manifest.json"].contents)
    parent = manifest
    for component in path[:-1]:
        parent = parent[component]
    parent[path[-1]] = value
    members["manifest.json"] = ArchiveFile(0o644, canonical_json_bytes(manifest))
    return render_archive(members)


def archive_files(path: Path) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(path.read_bytes())), mode="r:") as archive:
        result: dict[str, bytes] = {}
        for member in archive.getmembers():
            if not member.isfile():
                continue
            stream = archive.extractfile(member)
            assert stream is not None
            result[member.name.removeprefix("branespace-first-party-plugin-sources/")] = (
                stream.read()
            )
        return result


def _append_member(raw: bytes, extra: tarfile.TarInfo, content: io.BytesIO | None = None) -> bytes:
    original = gzip.decompress(raw)
    output = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(original), mode="r:") as source,
        tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as target,
    ):
        for member in source.getmembers():
            stream = source.extractfile(member) if member.isfile() else None
            target.addfile(member, stream)
        target.addfile(extra, content)
    compressed = io.BytesIO()
    with gzip.GzipFile(
        filename="",
        mode="wb",
        fileobj=compressed,
        mtime=SOURCE_DATE_EPOCH,
    ) as stream:
        stream.write(output.getvalue())
    return compressed.getvalue()


def archive_with_link(raw: bytes) -> bytes:
    link = tarfile.TarInfo("branespace-first-party-plugin-sources/extra-link")
    link.type = tarfile.SYMTYPE
    link.linkname = "manifest.json"
    link.mode = 0o777
    return _append_member(raw, link)


def archive_with_regular_member(raw: bytes, name: str) -> bytes:
    extra = tarfile.TarInfo(name)
    extra.type = tarfile.REGTYPE
    extra.mode = 0o644
    contents = b"extra\n"
    extra.size = len(contents)
    return _append_member(raw, extra, io.BytesIO(contents))


__all__ = (
    "archive_files",
    "archive_sha256",
    "archive_with_link",
    "archive_with_regular_member",
    "rewrite_archive_file",
    "rewrite_manifest_path",
)
