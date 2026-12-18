"""Canonical SPDX, notices, legal tree, and manifest rendering."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from operator import itemgetter
from typing import cast
from urllib.parse import urlsplit

from tools.release_legal.model import (
    CargoComponent,
    CargoInventory,
    CargoLegalCorpus,
    CoreArtifact,
    CoreLegalEvidence,
    LegalText,
    QualifiedRelease,
    ReleaseLegalError,
    WheelComponent,
)

_SPDX_ID_SAFE = re.compile(r"[^A-Za-z0-9.-]+")


@dataclass(frozen=True, slots=True)
class RenderedEvidence:
    payloads: dict[str, bytes]
    spdx_sha256: str
    notices_sha256: str
    legal_tree_sha256: str


def render_evidence(
    *,
    core_wheel: CoreArtifact,
    core_sdist: CoreArtifact,
    runtime: tuple[WheelComponent, ...],
    build_only: tuple[WheelComponent, ...],
    cargo: CargoInventory,
    cargo_legal: CargoLegalCorpus | None,
    qualified: QualifiedRelease,
    core_legal: CoreLegalEvidence | None,
    server_lock_sha256: str,
    dev_lock_sha256: str,
    wheelhouse_tree_sha256: str,
    source_date_epoch: int,
    document_namespace: str,
    strict_public: bool,
    redistribute_wheelhouse: bool,
) -> RenderedEvidence:
    """Render every output from already captured immutable values."""

    if redistribute_wheelhouse:
        raise ReleaseLegalError("Python wheelhouse redistribution is unsupported")
    if (strict_public and core_legal is None) or (not strict_public and core_legal is not None):
        raise ReleaseLegalError("Core public legal evidence profile is inconsistent")
    created = _created(source_date_epoch)
    _document_namespace(document_namespace, strict_public=strict_public)
    pydantic = [item for item in runtime if item.coordinate.name == "pydantic-core"]
    if len(pydantic) != 1 or pydantic[0].embedded_cyclonedx != cargo.exact_sbom:
        raise ReleaseLegalError("pydantic-core Cargo inventory is not bound to the runtime wheel")
    legal_payloads, legal_records, legal_tree_digest = _legal_tree(
        core=(core_wheel, core_sdist),
        dependencies=(*runtime, *build_only),
        cargo_legal=cargo_legal,
    )
    spdx = _spdx_document(
        core_wheel=core_wheel,
        core_sdist=core_sdist,
        runtime=runtime,
        build_only=build_only,
        cargo=cargo,
        namespace=document_namespace,
        created=created,
        redistribute_wheelhouse=redistribute_wheelhouse,
    )
    spdx_bytes = canonical_json_bytes(spdx)
    notices_bytes = _third_party_notices(
        runtime=runtime,
        build_only=build_only,
        cargo=cargo,
        cargo_legal=cargo_legal,
    )
    provenance_path = "provenance/pydantic-core.cyclonedx.json"
    payloads: dict[str, bytes] = {
        "core.spdx.json": spdx_bytes,
        "THIRD_PARTY_NOTICES": notices_bytes,
        provenance_path: cargo.exact_sbom,
        **legal_payloads,
    }
    output_records = {
        name: _file_record(name, contents) for name, contents in sorted(payloads.items())
    }
    manifest = {
        "artifacts": {
            "core_sdist": _core_record(core_sdist),
            "core_wheel": _core_record(core_wheel),
        },
        "cargo": {
            "embedded_cyclonedx": output_records[provenance_path],
            "excluded_component_count": cargo.excluded_count,
            "legal_corpus": (
                None
                if cargo_legal is None
                else {
                    "complete": True,
                    "component_count": len(cargo_legal.records),
                    "manifest_sha256": cargo_legal.manifest_sha256,
                }
            ),
            "scope_basis": "CycloneDX required scope with all-targets=true",
            "static_component_count": len(cargo.required),
        },
        "coverage": {
            "excluded": [
                "browsers",
                "CPython runtime",
                "models",
                "Node runtime",
                "Ollama",
                "plugins",
                "Web Shell",
            ],
            "included": [
                "Branespace Core wheel and sdist",
                "locked Python runtime and build coordinates",
                "pydantic-core embedded all-target Cargo inventory",
            ],
        },
        "created": created,
        "dependency_locks": {
            "development": {"sha256": dev_lock_sha256},
            "server": {"sha256": server_lock_sha256},
        },
        "distribution": {
            "core_artifacts_redistributed": True,
            "cpython_runtime_redistributed": False,
            "node_runtime_redistributed": False,
            "wheelhouse_redistributed": redistribute_wheelhouse,
        },
        "document_namespace": document_namespace,
        "legal_texts": {
            "files": legal_records,
            "tree_sha256": legal_tree_digest,
        },
        "outputs": output_records,
        "profile": "strict_public" if strict_public else "rd_rehearsal",
        "qualification": {
            "compatibility_lock_sha256": qualified.compatibility_lock_sha256,
            "core_source_commit": qualified.core_source_commit,
            "public_core_legal": (
                None
                if core_legal is None
                else {
                    "copyright_sha256": core_legal.copyright_sha256,
                    "license_sha256": core_legal.license_sha256,
                    "licensing_sha256": core_legal.licensing_sha256,
                    "notice_sha256": core_legal.notice_sha256,
                    "source_commit": core_legal.source_commit,
                }
            ),
        },
        "schema_id": "branespace.core-release-legal",
        "schema_version": 1,
        "scopes": {
            "build_only": [_dependency_record(item) for item in build_only],
            "runtime": [_dependency_record(item) for item in runtime],
        },
        "source_date_epoch": source_date_epoch,
        "wheelhouse": {
            "file_count": len(runtime) + len(build_only),
            "tree_sha256": wheelhouse_tree_sha256,
        },
    }
    payloads["manifest.json"] = canonical_json_bytes(manifest)
    return RenderedEvidence(
        payloads=payloads,
        spdx_sha256=cast(str, output_records["core.spdx.json"]["sha256"]),
        notices_sha256=cast(str, output_records["THIRD_PARTY_NOTICES"]["sha256"]),
        legal_tree_sha256=legal_tree_digest,
    )


def canonical_json_bytes(value: object) -> bytes:
    try:
        return (
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ReleaseLegalError("release-legal value is not canonical JSON data") from exc


def _created(value: int) -> str:
    if type(value) is not int or value < 0 or value > 253_402_300_799:
        raise ReleaseLegalError("SOURCE_DATE_EPOCH is invalid")
    try:
        return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError) as exc:
        raise ReleaseLegalError("SOURCE_DATE_EPOCH is outside the supported UTC range") from exc


def _document_namespace(value: str, *, strict_public: bool) -> None:
    if type(value) is not str or not value or value != value.strip() or len(value) > 2048:
        raise ReleaseLegalError("SPDX document namespace is invalid")
    parsed = urlsplit(value)
    if (
        not parsed.scheme
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (strict_public and parsed.scheme != "https")
        or parsed.geturl() != value
    ):
        raise ReleaseLegalError("SPDX document namespace is not an exact public URI")


def _legal_tree(
    *,
    core: tuple[CoreArtifact, CoreArtifact],
    dependencies: tuple[WheelComponent, ...],
    cargo_legal: CargoLegalCorpus | None,
) -> tuple[dict[str, bytes], list[dict[str, object]], str]:
    payloads: dict[str, bytes] = {}
    kinds: defaultdict[str, set[str]] = defaultdict(set)
    origins: defaultdict[str, set[tuple[str, str, str]]] = defaultdict(set)

    def add(text: LegalText, *, component: str, scope: str) -> None:
        path = f"licenses/{text.sha256}.txt"
        prior = payloads.get(path)
        if prior is not None and prior != text.contents:
            raise ReleaseLegalError("legal-text SHA-256 collision detected")
        payloads[path] = text.contents
        kinds[text.sha256].update(text.kinds)
        origins[text.sha256].add((scope, component, text.source_path))

    for artifact in core:
        for text in artifact.legal_texts:
            add(text, component=f"branespace@{artifact.version}", scope="core")
    for component in dependencies:
        identity = f"{component.coordinate.name}@{component.coordinate.version}"
        for text in component.legal_texts:
            add(text, component=identity, scope=component.scope)
    if cargo_legal is not None:
        by_digest = {text.sha256: text for text in cargo_legal.texts}
        for record in cargo_legal.records:
            for text_sha256 in record.text_sha256s:
                add(
                    by_digest[text_sha256],
                    component=f"cargo-sha256:{record.package_sha256}",
                    scope="pydantic-core-static",
                )
    output_records: list[dict[str, object]] = []
    digest = hashlib.sha256()
    for sha256 in sorted(origins):
        path = f"licenses/{sha256}.txt"
        size = len(payloads[path])
        output_records.append(
            {
                "kinds": sorted(kinds[sha256]),
                "origins": [
                    {"component": identity, "scope": scope, "source_path": source_path}
                    for scope, identity, source_path in sorted(origins[sha256])
                ],
                "path": path,
                "sha256": sha256,
                "size": size,
            }
        )
        digest.update(path.encode("utf-8"))
        digest.update(f"\0{size}\0{sha256}\n".encode("ascii"))
    if not output_records:
        raise ReleaseLegalError("release-legal exact text tree is empty")
    return payloads, output_records, digest.hexdigest()


def _spdx_document(
    *,
    core_wheel: CoreArtifact,
    core_sdist: CoreArtifact,
    runtime: tuple[WheelComponent, ...],
    build_only: tuple[WheelComponent, ...],
    cargo: CargoInventory,
    namespace: str,
    created: str,
    redistribute_wheelhouse: bool,
) -> dict[str, object]:
    packages: list[dict[str, object]] = []
    relationships: list[dict[str, str]] = []

    wheel_id = _add_spdx_package(packages, core_wheel)
    sdist_id = _add_spdx_package(packages, core_sdist)
    for core_id in (wheel_id, sdist_id):
        relationships.append(
            {
                "relatedSpdxElement": core_id,
                "relationshipType": "DESCRIBES",
                "spdxElementId": "SPDXRef-DOCUMENT",
            }
        )
    dependency_ids: dict[str, str] = {}
    for component in (*runtime, *build_only):
        package_id = _add_spdx_package(packages, component, redistributed=redistribute_wheelhouse)
        dependency_ids[component.coordinate.name] = package_id
        relationship = (
            "RUNTIME_DEPENDENCY_OF" if component.scope == "runtime" else "BUILD_DEPENDENCY_OF"
        )
        if component.coordinate.name == "pip":
            relationship = "BUILD_TOOL_OF"
        relationships.append(
            {
                "relatedSpdxElement": wheel_id if component.scope == "runtime" else sdist_id,
                "relationshipType": relationship,
                "spdxElementId": package_id,
            }
        )
    pydantic_id = dependency_ids["pydantic-core"]
    for crate in cargo.required:
        package_id = _add_spdx_package(packages, crate)
        relationships.append(
            {
                "comment": "Declared required by pydantic-core's embedded all-target CycloneDX SBOM.",
                "relatedSpdxElement": package_id,
                "relationshipType": "STATIC_LINK",
                "spdxElementId": pydantic_id,
            }
        )
    return {
        "SPDXID": "SPDXRef-DOCUMENT",
        "creationInfo": {
            "created": created,
            "creators": ["Tool: branespace-release-legal/1"],
        },
        "dataLicense": "CC0-1.0",
        "documentNamespace": namespace,
        "name": f"branespace-core-{core_wheel.version}-release-compliance",
        "packages": sorted(packages, key=itemgetter("SPDXID")),
        "relationships": sorted(
            relationships, key=itemgetter("spdxElementId", "relationshipType", "relatedSpdxElement")
        ),
        "spdxVersion": "SPDX-2.3",
    }


def _add_spdx_package(
    packages: list[dict[str, object]],
    item: CoreArtifact | WheelComponent | CargoComponent,
    *,
    redistributed: bool = False,
) -> str:
    fields: dict[str, object]
    purpose = "LIBRARY"
    location = "NOASSERTION"
    if isinstance(item, CoreArtifact):
        prefix = f"Core-{item.kind}"
        name, version, digest = item.name, item.version, item.sha256
        purpose = "SOURCE" if item.kind == "sdist" else "APPLICATION"
        fields = {"packageFileName": item.filename}
    elif isinstance(item, WheelComponent):
        coordinate = item.coordinate
        prefix = f"Python-{coordinate.name}"
        name, version, digest = coordinate.name, coordinate.version, coordinate.sha256
        location = coordinate.url or "NOASSERTION"
        fields = {
            "comment": (
                f"Branespace scope={item.scope}; "
                f"wheelhouse_redistributed={str(redistributed).lower()}."
            ),
            "externalRefs": _package_reference(f"pkg:pypi/{name}@{version}"),
            "packageFileName": coordinate.filename,
        }
    else:
        prefix = f"Cargo-{item.name}"
        name, version, digest = item.name, item.version, item.package_sha256
        fields = {
            "comment": "Imported from the exact pydantic-core embedded CycloneDX SBOM.",
            "externalRefs": _package_reference(item.purl),
        }
    package_id = _spdx_id(f"{prefix}-{digest}")
    packages.append(
        {
            "SPDXID": package_id,
            "checksums": [{"algorithm": "SHA256", "checksumValue": digest}],
            "copyrightText": "NOASSERTION",
            "downloadLocation": location,
            "filesAnalyzed": False,
            "licenseConcluded": item.selected_license,
            "licenseDeclared": item.declared_license,
            "name": name,
            "primaryPackagePurpose": purpose,
            "supplier": "NOASSERTION",
            "versionInfo": version,
            **fields,
        }
    )
    return package_id


def _package_reference(purl: str) -> list[dict[str, str]]:
    return [
        {
            "referenceCategory": "PACKAGE-MANAGER",
            "referenceLocator": purl,
            "referenceType": "purl",
        }
    ]


def _third_party_notices(
    *,
    runtime: tuple[WheelComponent, ...],
    build_only: tuple[WheelComponent, ...],
    cargo: CargoInventory,
    cargo_legal: CargoLegalCorpus | None,
) -> bytes:
    lines = [
        "BRANESPACE CORE THIRD-PARTY NOTICES",
        "",
        "Scope: Core's locked Python coordinates and pydantic-core's exact embedded Cargo SBOM.",
        "The Python wheelhouse is recorded as external provenance, not redistributed.",
        "This document does not cover CPython, Node, browsers, Web Shell, Ollama, models, or plugins.",
        "",
        "RUNTIME PYTHON DEPENDENCIES",
        "",
        *(_notice_line(item) for item in runtime),
        "",
        "BUILD-ONLY PYTHON DEPENDENCIES",
        "",
        *(_notice_line(item) for item in build_only),
        "",
        "PYDANTIC-CORE STATIC CARGO INVENTORY",
        "",
        f"Embedded CycloneDX SHA-256: {cargo.exact_sbom_sha256}",
        f"Required/all-target components: {len(cargo.required)}",
        f"Excluded build components: {cargo.excluded_count}",
        "Exact crate legal corpus: " + ("complete" if cargo_legal is not None else "not supplied"),
        "",
    ]
    lines.extend(
        f"- {item.name} {item.version}; package_sha256={item.package_sha256}; "
        f"declared={item.declared_license}; selected={item.selected_license}"
        for item in cargo.required
    )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _notice_line(item: WheelComponent) -> str:
    return (
        f"- {item.coordinate.name} {item.coordinate.version}; "
        f"wheel_sha256={item.coordinate.sha256}; declared={item.declared_license}; "
        f"selected={item.selected_license}"
    )


def _core_record(artifact: CoreArtifact) -> dict[str, object]:
    return {
        "declared_license": artifact.declared_license,
        "filename": artifact.filename,
        "name": artifact.name,
        "selected_license": artifact.selected_license,
        "provides_extra": list(artifact.provides_extra),
        "requires_dist": list(artifact.requires_dist),
        "requires_python": artifact.requires_python,
        "sha256": artifact.sha256,
        "size": artifact.size,
        "version": artifact.version,
    }


def _dependency_record(component: WheelComponent) -> dict[str, object]:
    return {
        "declared_license": component.declared_license,
        "filename": component.coordinate.filename,
        "name": component.coordinate.name,
        "selected_license": component.selected_license,
        "sha256": component.coordinate.sha256,
        "source_url": component.coordinate.url,
        "tags": list(component.tags),
        "version": component.coordinate.version,
    }


def _file_record(path: str, contents: bytes) -> dict[str, object]:
    return {
        "path": path,
        "sha256": hashlib.sha256(contents).hexdigest(),
        "size": len(contents),
    }


def _spdx_id(value: str) -> str:
    result = _SPDX_ID_SAFE.sub("-", value).strip("-")
    if not result:
        raise ReleaseLegalError("SPDX package identifier is invalid")
    return f"SPDXRef-{result}"


__all__ = ("RenderedEvidence", "canonical_json_bytes", "render_evidence")
