"""Archive mutation helpers for focused plugin source release tests."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from collections.abc import Callable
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


def rewrite_manifest(
    raw: bytes,
    mutate: Callable[[dict[str, object]], object],
) -> bytes:
    members = read_normalized_archive(raw)
    manifest = json.loads(members["manifest.json"].contents)
    mutate(manifest)
    members["manifest.json"] = ArchiveFile(0o644, canonical_json_bytes(manifest))
    return render_archive(members)


def rewrite_manifest_path(
    raw: bytes,
    path: tuple[str | int, ...],
    value: object,
) -> bytes:
    def mutate(manifest: dict[str, object]) -> None:
        parent: object = manifest
        for component in path[:-1]:
            parent = parent[component]  # type: ignore[index]
        parent[path[-1]] = value  # type: ignore[index]

    return rewrite_manifest(raw, mutate)


def runtime_dependency_manifest_mutations(raw: bytes) -> dict[str, bytes]:
    return {
        "dependency-declaration": rewrite_manifest_path(
            raw,
            (
                "repositories",
                1,
                "runtime_dependencies",
                "declaration",
                "declared_external_python_distributions",
            ),
            ["requests"],
        ),
        "qualification-binding": rewrite_manifest_path(
            raw,
            (
                "repositories",
                1,
                "runtime_dependencies",
                "qualification_binding",
                "repository_commit",
            ),
            "a" * 40,
        ),
    }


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


def archive_with_link(raw: bytes) -> bytes:
    original = gzip.decompress(raw)
    output = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(original), mode="r:") as source,
        tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as target,
    ):
        for member in source.getmembers():
            stream = source.extractfile(member) if member.isfile() else None
            target.addfile(member, stream)
        link = tarfile.TarInfo("branespace-first-party-plugin-sources/extra-link")
        link.type = tarfile.SYMTYPE
        link.linkname = "manifest.json"
        link.mode = 0o777
        target.addfile(link)
    compressed = io.BytesIO()
    with gzip.GzipFile(
        filename="",
        mode="wb",
        fileobj=compressed,
        mtime=SOURCE_DATE_EPOCH,
    ) as stream:
        stream.write(output.getvalue())
    return compressed.getvalue()


def archive_with_regular_member(raw: bytes, name: str) -> bytes:
    original = gzip.decompress(raw)
    output = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(original), mode="r:") as source,
        tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as target,
    ):
        for member in source.getmembers():
            stream = source.extractfile(member) if member.isfile() else None
            target.addfile(member, stream)
        extra = tarfile.TarInfo(name)
        extra.type = tarfile.REGTYPE
        extra.mode = 0o644
        extra.size = 6
        target.addfile(extra, io.BytesIO(b"extra\n"))
    compressed = io.BytesIO()
    with gzip.GzipFile(
        filename="",
        mode="wb",
        fileobj=compressed,
        mtime=SOURCE_DATE_EPOCH,
    ) as stream:
        stream.write(output.getvalue())
    return compressed.getvalue()


__all__ = (
    "archive_files",
    "archive_sha256",
    "archive_with_link",
    "archive_with_regular_member",
    "rewrite_archive_file",
    "rewrite_manifest",
    "rewrite_manifest_path",
    "runtime_dependency_manifest_mutations",
)
