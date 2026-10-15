"""Private value objects shared by the release-legal generator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class ReleaseLegalError(RuntimeError):
    """A release input or generated compliance artifact is unsafe or incomplete."""


@dataclass(frozen=True, slots=True)
class ComplianceSpec:
    """Exact inputs for one isolated compliance evidence generation."""

    output: Path
    core_wheel: Path
    core_sdist: Path
    compatibility_lock: Path
    server_lock: Path
    dev_lock: Path
    wheelhouse: Path
    source_date_epoch: int
    document_namespace: str
    strict_public: bool = False
    redistribute_wheelhouse: bool = False
    core_source_license: Path | None = None
    core_source_notice: Path | None = None
    core_source_copyright: Path | None = None
    core_source_licensing: Path | None = None
    cargo_legal_corpus: Path | None = None


@dataclass(frozen=True, slots=True)
class ComplianceIdentity:
    """Published evidence identity without mutable input references."""

    output: Path
    manifest_sha256: str
    spdx_sha256: str
    notices_sha256: str
    legal_tree_sha256: str


@dataclass(frozen=True, slots=True)
class CapturedFile:
    path: Path
    contents: bytes
    sha256: str
    identity: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class LockCoordinate:
    name: str
    version: str
    filename: str
    sha256: str
    url: str | None


@dataclass(frozen=True, slots=True)
class LegalText:
    contents: bytes
    sha256: str
    kinds: tuple[str, ...]
    source_path: str


@dataclass(frozen=True, slots=True)
class WheelComponent:
    coordinate: LockCoordinate
    scope: str
    declared_license: str
    selected_license: str
    tags: tuple[str, ...]
    legal_texts: tuple[LegalText, ...]
    embedded_cyclonedx: bytes | None = None


@dataclass(frozen=True, slots=True)
class CoreArtifact:
    kind: str
    filename: str
    name: str
    version: str
    sha256: str
    size: int
    declared_license: str
    selected_license: str
    legal_texts: tuple[LegalText, ...]
    requires_python: str
    provides_extra: tuple[str, ...]
    requires_dist: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class QualifiedRelease:
    compatibility_lock_sha256: str
    core_source_commit: str


@dataclass(frozen=True, slots=True)
class CoreLegalEvidence:
    source_commit: str
    license_sha256: str
    notice_sha256: str
    copyright_sha256: str
    licensing_sha256: str


@dataclass(frozen=True, slots=True)
class CargoComponent:
    name: str
    version: str
    package_sha256: str
    purl: str
    bom_ref: str
    declared_license: str
    selected_license: str


@dataclass(frozen=True, slots=True)
class CargoInventory:
    exact_sbom: bytes
    exact_sbom_sha256: str
    required: tuple[CargoComponent, ...]
    excluded_count: int


@dataclass(frozen=True, slots=True)
class CargoLegalRecord:
    package_sha256: str
    selected_license: str
    text_sha256s: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CargoLegalCorpus:
    manifest_sha256: str
    records: tuple[CargoLegalRecord, ...]
    texts: tuple[LegalText, ...]


__all__ = (
    "CapturedFile",
    "CargoComponent",
    "CargoInventory",
    "CargoLegalCorpus",
    "CargoLegalRecord",
    "ComplianceIdentity",
    "ComplianceSpec",
    "CoreArtifact",
    "CoreLegalEvidence",
    "LegalText",
    "LockCoordinate",
    "QualifiedRelease",
    "ReleaseLegalError",
    "WheelComponent",
)
