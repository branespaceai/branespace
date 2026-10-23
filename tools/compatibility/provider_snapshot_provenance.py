#!/usr/bin/env python3
"""Verify Core test snapshots against exact external plugin Git commits."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

# Direct execution uses this tool directory as ``sys.path[0]``.  Bootstrap only the
# repository root and suppress bytecode before importing qualified code so the
# verification command cannot dirty either exact worktree itself.
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from branespace.kernel.domain.extensions.plugins import (  # noqa: E402
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (  # noqa: E402
    MAX_RUNTIME_ARTIFACT_FILE_BYTES,
    MAX_RUNTIME_ARTIFACT_PATHS,
    RuntimeArtifactFile,
    RuntimeArtifactValidationError,
    derive_runtime_artifact_revision,
    validate_runtime_artifact_digest,
    validate_runtime_artifact_path,
)
from branespace.kernel.services.extensions.plugins.activation import (  # noqa: E402
    manifest_contract_digest,
)
from tools.compatibility.compatibility_primitives import canonical_json_bytes  # noqa: E402
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.release_foundation.repository import (  # noqa: E402
    verify_exact_pinned_worktree,
)
from tools.release_foundation.source_coordinates import (  # noqa: E402
    SourcePin,
    locate_project_source,
)
from tools.release_lock_creation import git_capture  # noqa: E402

SCHEMA_ID = "branespace.test_plugin_interoperability_snapshot_provenance.v1"
SCHEMA_VERSION = 1
SNAPSHOT_ROLE = "test_only_external_plugin_interoperability"
PROVENANCE_RELATIVE_ROOT = PurePosixPath("tests/fixtures/plugin_catalog_provenance")
PLUGIN_CATALOG_RELATIVE_ROOT = PurePosixPath("tests/fixtures/plugin_catalog")
SNAPSHOT_NAMES = ("provider.ollama", "provider.openai")

_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")
_GIT_OBJECT_PATTERN = re.compile(r"[0-9a-f]{40}")
_MAX_PROVENANCE_BYTES = 1024 * 1024
_MAX_MANIFEST_BYTES = 262_144
_MAX_JSON_NUMERIC_TOKEN_BYTES = 128
_MAX_SNAPSHOT_FILES = MAX_RUNTIME_ARTIFACT_PATHS + 1


class ProviderSnapshotProvenanceError(ReleaseValidationError):
    """Raised with content-free context when snapshot provenance is invalid."""


@dataclass(frozen=True, slots=True)
class ProviderSnapshotCoordinates:
    """Three host-derived identities proved by one test snapshot receipt."""

    source_manifest_sha256: str
    activated_manifest_digest: str
    runtime_artifact_revision: str

    def public_mapping(self) -> dict[str, str]:
        return {
            "source_manifest_sha256": self.source_manifest_sha256,
            "activated_manifest_digest": self.activated_manifest_digest,
            "runtime_artifact_revision": self.runtime_artifact_revision,
        }


@dataclass(frozen=True, slots=True)
class _SnapshotSpec:
    source_role: str
    plugin_id: str
    fixture_root: PurePosixPath


@dataclass(frozen=True, slots=True)
class _ReceiptFile:
    path: str
    executable: bool
    size_bytes: int
    sha256: str


_SNAPSHOT_SPECS = {
    "provider.ollama": _SnapshotSpec(
        source_role="ollama_provider",
        plugin_id="ai.branespace.provider.ollama",
        fixture_root=PLUGIN_CATALOG_RELATIVE_ROOT / "provider.ollama",
    ),
    "provider.openai": _SnapshotSpec(
        source_role="openai_provider",
        plugin_id="ai.branespace.provider.openai",
        fixture_root=PLUGIN_CATALOG_RELATIVE_ROOT / "provider.openai",
    ),
}


def fixture_root_for_snapshot(snapshot: str) -> PurePosixPath:
    """Return the one closed Core fixture root admitted for a snapshot name."""

    return _snapshot_spec(snapshot).fixture_root


def verify_provider_snapshot_provenance(
    *,
    runtime_repository: Path,
    runtime_pin: str,
    snapshot: str,
    provider_repository: Path,
    provider_pin: str,
) -> ProviderSnapshotCoordinates:
    """Prove one Core test fixture is the exact manifest whitelist at ``provider_pin``."""

    spec = _snapshot_spec(snapshot)
    _require_commit(runtime_pin, label="Core runtime")
    _require_commit(provider_pin, label="provider origin")
    _require_absolute_repository(runtime_repository, label="Core runtime")
    _require_absolute_repository(provider_repository, label="provider origin")

    runtime_root = verify_exact_pinned_worktree(
        runtime_repository,
        runtime_pin,
        "Core runtime",
    )
    source_pin, provider_root = locate_project_source(
        spec.source_role,
        provider_repository,
        provider_pin,
    )
    provider_root = verify_exact_pinned_worktree(
        provider_root,
        provider_pin,
        "provider snapshot origin",
    )
    runtime = git_capture.ExactRepository(
        role="core_runtime",
        repository_id="branespace",
        root=runtime_root,
        commit=runtime_pin,
    )
    provider = git_capture.ExactRepository(
        role="provider_snapshot_origin",
        repository_id=source_pin.repository_id,
        root=provider_root,
        commit=provider_pin,
        source_subpath=source_pin.source_subpath,
    )

    receipt_source = git_capture.read_pinned_file(
        runtime,
        PROVENANCE_RELATIVE_ROOT / f"{snapshot}.json",
    )
    if receipt_source.executable or len(receipt_source.contents) > _MAX_PROVENANCE_BYTES:
        raise ProviderSnapshotProvenanceError(
            "provider snapshot provenance sidecar has an invalid mode or size"
        )
    receipt = _parse_strict_json_object(receipt_source.contents, label="provenance sidecar")
    files, recorded_revision = _validate_receipt(
        receipt,
        spec=spec,
        provider_pin=provider_pin,
        source_pin=source_pin,
    )

    manifest_source = git_capture.read_pinned_file(provider, PurePosixPath("plugin.json"))
    if manifest_source.executable or len(manifest_source.contents) > _MAX_MANIFEST_BYTES:
        raise ProviderSnapshotProvenanceError(
            "provider snapshot manifest has an invalid mode or size"
        )
    manifest_mapping = _parse_strict_json_object(
        manifest_source.contents,
        label="provider manifest",
    )
    try:
        manifest = PluginManifest.from_source_mapping(manifest_mapping)
    except PluginManifestValidationError as exc:
        raise ProviderSnapshotProvenanceError("provider snapshot manifest is invalid") from exc
    if manifest.id != spec.plugin_id or not manifest.runtime_artifacts:
        raise ProviderSnapshotProvenanceError(
            "provider snapshot manifest identity or runtime declaration is invalid"
        )

    whitelist = _manifest_snapshot_whitelist(manifest)
    if tuple(item.path for item in files) != whitelist:
        raise ProviderSnapshotProvenanceError(
            "provider snapshot receipt differs from the raw manifest whitelist"
        )
    fixture_inventory = _pinned_fixture_inventory(runtime, spec.fixture_root)
    if fixture_inventory != whitelist:
        raise ProviderSnapshotProvenanceError(
            "Core provider snapshot is not the exact manifest whitelist"
        )

    receipt_by_path = {item.path: item for item in files}
    runtime_artifacts: list[RuntimeArtifactFile] = []
    for relative in whitelist:
        provider_source = git_capture.read_pinned_file(provider, PurePosixPath(relative))
        fixture_source = git_capture.read_pinned_file(
            runtime,
            spec.fixture_root / relative,
        )
        receipt_file = receipt_by_path[relative]
        expected_digest = _digest(provider_source.contents)
        if (
            receipt_file.executable != provider_source.executable
            or receipt_file.size_bytes != len(provider_source.contents)
            or receipt_file.sha256 != expected_digest
            or fixture_source.executable != provider_source.executable
            or fixture_source.contents != provider_source.contents
        ):
            raise ProviderSnapshotProvenanceError(
                "Core provider snapshot bytes, mode, or receipt digest drifted"
            )
        if relative in manifest.runtime_artifacts:
            runtime_artifacts.append(
                RuntimeArtifactFile(
                    path=relative,
                    executable=provider_source.executable,
                    size_bytes=len(provider_source.contents),
                    content_digest=expected_digest,
                )
            )
    try:
        runtime_revision = derive_runtime_artifact_revision(
            plugin_id=manifest.id,
            artifacts=runtime_artifacts,
        )
    except RuntimeArtifactValidationError as exc:
        raise ProviderSnapshotProvenanceError(
            "provider snapshot runtime artifact identity is invalid"
        ) from exc
    if recorded_revision != runtime_revision:
        raise ProviderSnapshotProvenanceError("provider snapshot runtime artifact revision drifted")

    # Re-prove both HEAD/index/worktree coordinates after all Git-object and
    # fixture comparisons.  The receipt therefore cannot outlive either pin's
    # currentness during this verification operation.
    verify_exact_pinned_worktree(runtime_root, runtime_pin, "Core runtime")
    verify_exact_pinned_worktree(
        provider_root,
        provider_pin,
        "provider snapshot origin",
    )
    return ProviderSnapshotCoordinates(
        source_manifest_sha256=_digest(manifest_source.contents),
        activated_manifest_digest=manifest_contract_digest(manifest),
        runtime_artifact_revision=runtime_revision,
    )


def _validate_receipt(
    value: Mapping[str, object],
    *,
    spec: _SnapshotSpec,
    provider_pin: str,
    source_pin: SourcePin,
) -> tuple[tuple[_ReceiptFile, ...], str]:
    _require_closed_fields(
        value,
        {
            "schema_id",
            "schema_version",
            "snapshot_role",
            "origin",
            "fixture",
        },
        label="provider snapshot provenance sidecar",
    )
    if (
        value["schema_id"] != SCHEMA_ID
        or type(value["schema_id"]) is not str
        or value["schema_version"] != SCHEMA_VERSION
        or type(value["schema_version"]) is not int
        or value["snapshot_role"] != SNAPSHOT_ROLE
        or type(value["snapshot_role"]) is not str
    ):
        raise ProviderSnapshotProvenanceError("provider snapshot provenance protocol is invalid")
    origin = _require_mapping(value["origin"], label="provider snapshot origin")
    _require_closed_fields(
        origin,
        {"repository_id", "commit", "plugin_root"},
        label="provider snapshot origin",
    )
    if (
        type(origin["repository_id"]) is not str
        or origin["repository_id"] != source_pin.repository_id
        or type(origin["commit"]) is not str
        or origin["commit"] != provider_pin
        or type(origin["plugin_root"]) is not str
        or origin["plugin_root"] != source_pin.source_subpath
    ):
        raise ProviderSnapshotProvenanceError(
            "provider snapshot origin does not match its exact pin"
        )

    fixture = _require_mapping(value["fixture"], label="provider snapshot fixture")
    _require_closed_fields(
        fixture,
        {"root", "plugin_id", "files", "runtime_artifact_revision"},
        label="provider snapshot fixture",
    )
    if (
        type(fixture["root"]) is not str
        or fixture["root"] != spec.fixture_root.as_posix()
        or type(fixture["plugin_id"]) is not str
        or fixture["plugin_id"] != spec.plugin_id
    ):
        raise ProviderSnapshotProvenanceError("provider snapshot fixture identity is invalid")
    raw_files = fixture["files"]
    if type(raw_files) is not list or not 1 <= len(raw_files) <= _MAX_SNAPSHOT_FILES:
        raise ProviderSnapshotProvenanceError("provider snapshot fixture file inventory is invalid")
    files = tuple(_validate_receipt_file(item) for item in raw_files)
    paths = tuple(item.path for item in files)
    if paths != tuple(sorted(paths)) or len(paths) != len(set(paths)):
        raise ProviderSnapshotProvenanceError(
            "provider snapshot fixture paths are not unique canonical order"
        )
    try:
        recorded_revision = validate_runtime_artifact_digest(fixture["runtime_artifact_revision"])
    except RuntimeArtifactValidationError as exc:
        raise ProviderSnapshotProvenanceError(
            "provider snapshot runtime artifact revision is invalid"
        ) from exc
    return files, recorded_revision


def _validate_receipt_file(value: object) -> _ReceiptFile:
    item = _require_mapping(value, label="provider snapshot fixture file")
    _require_closed_fields(
        item,
        {"path", "executable", "size_bytes", "sha256"},
        label="provider snapshot fixture file",
    )
    try:
        path = validate_runtime_artifact_path(item["path"])
    except RuntimeArtifactValidationError as exc:
        raise ProviderSnapshotProvenanceError("provider snapshot fixture path is unsafe") from exc
    executable = item["executable"]
    size_bytes = item["size_bytes"]
    sha256 = item["sha256"]
    if (
        type(executable) is not bool
        or type(size_bytes) is not int
        or not 0 <= size_bytes <= MAX_RUNTIME_ARTIFACT_FILE_BYTES
        or type(sha256) is not str
        or _SHA256_PATTERN.fullmatch(sha256) is None
    ):
        raise ProviderSnapshotProvenanceError(
            "provider snapshot fixture file coordinates are invalid"
        )
    return _ReceiptFile(path, executable, size_bytes, sha256)


def _manifest_snapshot_whitelist(manifest: PluginManifest) -> tuple[str, ...]:
    declared = ("plugin.json", *manifest.runtime_artifacts, *manifest.migrations)
    if not 1 <= len(declared) <= _MAX_SNAPSHOT_FILES or len(declared) != len(set(declared)):
        raise ProviderSnapshotProvenanceError("provider snapshot manifest whitelist is invalid")
    try:
        validated = tuple(validate_runtime_artifact_path(path) for path in declared)
    except RuntimeArtifactValidationError as exc:
        raise ProviderSnapshotProvenanceError(
            "provider snapshot manifest whitelist contains an unsafe path"
        ) from exc
    return tuple(sorted(validated))


def _pinned_fixture_inventory(
    repository: git_capture.ExactRepository,
    fixture_root: PurePosixPath,
) -> tuple[str, ...]:
    raw = git_capture.git_bytes(
        repository.root,
        "ls-tree",
        "-r",
        "-z",
        "--full-tree",
        repository.commit,
        "--",
        fixture_root.as_posix(),
    )
    prefix = fixture_root.as_posix() + "/"
    paths: list[str] = []
    for record in (item for item in raw.split(b"\0") if item):
        try:
            metadata, encoded_path = record.split(b"\t", 1)
            mode, kind, object_id = metadata.split(b" ", 2)
            full_path = encoded_path.decode("utf-8")
            object_text = object_id.decode("ascii")
        except (UnicodeError, ValueError) as exc:
            raise ProviderSnapshotProvenanceError(
                "Core provider snapshot Git inventory is malformed"
            ) from exc
        if (
            mode not in {b"100644", b"100755"}
            or kind != b"blob"
            or _GIT_OBJECT_PATTERN.fullmatch(object_text) is None
            or not full_path.startswith(prefix)
        ):
            raise ProviderSnapshotProvenanceError("Core provider snapshot Git inventory is unsafe")
        relative = full_path.removeprefix(prefix)
        try:
            validated = validate_runtime_artifact_path(relative)
        except RuntimeArtifactValidationError as exc:
            raise ProviderSnapshotProvenanceError(
                "Core provider snapshot Git path is unsafe"
            ) from exc
        paths.append(validated)
    if not paths or len(paths) != len(set(paths)):
        raise ProviderSnapshotProvenanceError(
            "Core provider snapshot Git inventory is missing or duplicated"
        )
    return tuple(sorted(paths))


def _parse_strict_json_object(raw: bytes, *, label: str) -> dict[str, object]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("duplicate JSON object key")
            result[key] = item
        return result

    def bounded_int(token: str) -> int:
        if len(token) > _MAX_JSON_NUMERIC_TOKEN_BYTES:
            raise ValueError("JSON integer token is too large")
        return int(token)

    def bounded_float(token: str) -> float:
        if len(token) > _MAX_JSON_NUMERIC_TOKEN_BYTES:
            raise ValueError("JSON float token is too large")
        value = float(token)
        if not -float("inf") < value < float("inf"):
            raise ValueError("JSON float is not finite")
        return value

    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_int=bounded_int,
            parse_float=bounded_float,
            parse_constant=lambda _token: (_ for _ in ()).throw(ValueError("JSON constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise ProviderSnapshotProvenanceError(f"{label} is not strict JSON") from exc
    if type(value) is not dict:
        raise ProviderSnapshotProvenanceError(f"{label} must be one JSON object")
    return value


def _require_mapping(value: object, *, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise ProviderSnapshotProvenanceError(f"{label} must be one object")
    return value


def _require_closed_fields(
    value: Mapping[str, object],
    expected: set[str],
    *,
    label: str,
) -> None:
    if set(value) != expected or any(type(key) is not str for key in value):
        raise ProviderSnapshotProvenanceError(f"{label} fields are not closed")


def _snapshot_spec(snapshot: str) -> _SnapshotSpec:
    if type(snapshot) is not str or snapshot not in _SNAPSHOT_SPECS:
        raise ProviderSnapshotProvenanceError("provider snapshot name is unsupported")
    return _SNAPSHOT_SPECS[snapshot]


def _require_commit(value: str, *, label: str) -> None:
    if type(value) is not str or _COMMIT_PATTERN.fullmatch(value) is None:
        raise ProviderSnapshotProvenanceError(f"{label} pin must be lowercase 40-hex")


def _require_absolute_repository(value: Path, *, label: str) -> None:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ProviderSnapshotProvenanceError(f"{label} repository path must be absolute")


def _digest(contents: bytes) -> str:
    return "sha256:" + hashlib.sha256(contents).hexdigest()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify one Core test-only external plugin snapshot receipt."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    verify = subparsers.add_parser("verify", help="verify one exact provider snapshot")
    verify.add_argument("--runtime-pin", required=True)
    verify.add_argument("--snapshot", required=True, choices=SNAPSHOT_NAMES)
    verify.add_argument("--provider-repository", required=True, type=Path)
    verify.add_argument("--provider-pin", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command != "verify":
            raise ProviderSnapshotProvenanceError("provider snapshot command is unsupported")
        coordinates = verify_provider_snapshot_provenance(
            runtime_repository=REPOSITORY_ROOT,
            runtime_pin=args.runtime_pin,
            snapshot=args.snapshot,
            provider_repository=args.provider_repository,
            provider_pin=args.provider_pin,
        )
    except ReleaseValidationError as exc:
        print(f"provider snapshot provenance verification failed: {exc}", file=sys.stderr)
        return 1
    print(canonical_json_bytes(coordinates.public_mapping()).decode("utf-8"))
    return 0


__all__ = (
    "PLUGIN_CATALOG_RELATIVE_ROOT",
    "PROVENANCE_RELATIVE_ROOT",
    "ProviderSnapshotCoordinates",
    "ProviderSnapshotProvenanceError",
    "REPOSITORY_ROOT",
    "SCHEMA_ID",
    "SCHEMA_VERSION",
    "SNAPSHOT_NAMES",
    "SNAPSHOT_ROLE",
    "fixture_root_for_snapshot",
    "main",
    "verify_provider_snapshot_provenance",
)


if __name__ == "__main__":
    raise SystemExit(main())
