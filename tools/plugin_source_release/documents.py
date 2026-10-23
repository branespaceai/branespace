"""Canonical public projection, SPDX, notices, and closed artifact manifest rendering."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.plugin_source_release.model import (
    AGPL_3_ONLY_LICENSE_SHA256,
    ARCHIVE_PROFILE,
    CATALOG_TREE_DIGEST_PROTOCOL,
    PROJECTION_PATH,
    PROJECTION_SCHEMA_ID,
    PROJECTION_SCHEMA_VERSION,
    ROLE_CONTRACTS,
    RUNTIME_DEPENDENCY_DECLARATION_PROTOCOL,
    RUNTIME_QUALIFICATION_PROTOCOL,
    SCHEMA_ID,
    SCHEMA_VERSION,
    SOURCE_DATE_EPOCH,
    SOURCE_TREE_DIGEST_PROTOCOL,
    SPDX_NAMESPACE_BASE,
    SPDX_PATH,
    THIRD_PARTY_NOTICES_PATH,
    CapturedFile,
    PluginSourceReleaseError,
    RepositoryCapture,
)


def derive_public_compatibility_projection(
    lock: Mapping[str, object],
    *,
    full_lock_sha256: str,
) -> dict[str, object]:
    """Remove private qualification material while retaining install correlations."""

    source_pins = _mapping(lock["source_pins"], "source_pins")
    catalogs = _mapping(lock["catalogs"], "catalogs")
    plugins = _mapping(lock["plugins"], "plugins")
    sidecars = _mapping(lock["provider_sidecars"], "provider_sidecars")
    return {
        "schema_id": PROJECTION_SCHEMA_ID,
        "schema_version": PROJECTION_SCHEMA_VERSION,
        "full_compatibility_lock_sha256": full_lock_sha256,
        "release": dict(_mapping(lock["release"], "release")),
        "source_pins": {
            contract.role: dict(_mapping(source_pins[contract.role], contract.role))
            for contract in ROLE_CONTRACTS
        },
        "catalogs": {
            "digest_protocol": catalogs["digest_protocol"],
            **{
                contract.role: dict(_mapping(catalogs[contract.role], contract.role))
                for contract in ROLE_CONTRACTS
            },
        },
        "plugins": {
            contract.plugin_key: dict(_mapping(plugins[contract.plugin_key], contract.plugin_key))
            for contract in ROLE_CONTRACTS
        },
        "provider_sidecars": {
            role: dict(_mapping(record, role)) for role, record in sorted(sidecars.items())
        },
    }


def derive_spdx_document_namespace(
    release: Mapping[str, object],
    *,
    full_lock_sha256: str,
) -> str:
    """Derive the one SPDX namespace bound to release version and full lock bytes."""

    version = _text(release.get("version"), "release version")
    lock_digest = _digest_hex(full_lock_sha256, "full compatibility lock digest")
    namespace = f"{SPDX_NAMESPACE_BASE}/{quote(version, safe='')}/{lock_digest}"
    _validate_document_namespace(namespace)
    return namespace


def repository_manifest_records(
    captures: Sequence[RepositoryCapture],
    *,
    full_lock_sha256: str,
    core_wheel: Mapping[str, object],
) -> list[dict[str, object]]:
    """Render complete source and catalog inventories without an umbrella plugin identity."""

    if tuple(capture.contract for capture in captures) != ROLE_CONTRACTS:
        raise PluginSourceReleaseError("repository captures are not in frozen role order")
    return [
        {
            "role": capture.contract.role,
            "repository_id": capture.repository.repository_id,
            "commit": capture.repository.commit,
            **(
                {"source_subpath": capture.repository.source_subpath}
                if capture.repository.source_subpath != "."
                else {}
            ),
            "git_tree_sha1": capture.git_tree_sha1,
            "plugin_key": capture.contract.plugin_key,
            "plugin_id": capture.plugin_record["plugin_id"],
            "plugin_version": capture.plugin_record["plugin_version"],
            "source_root": f"sources/{capture.contract.role}",
            "source_tree_sha256": capture.source_tree_sha256,
            "source_files_count": len(capture.source_files),
            "source_total_size": sum(len(file.contents) for file in capture.source_files),
            "source_files": [_file_record(file) for file in capture.source_files],
            "catalog_root": capture.catalog_path,
            "catalog_tree_sha256": capture.catalog_tree_sha256,
            "catalog_files": [_file_record(file) for file in capture.catalog_files],
            "runtime_dependencies": runtime_dependency_record(
                capture.contract,
                corroboration=capture.runtime_import_corroboration,
                full_lock_sha256=full_lock_sha256,
                core_wheel=core_wheel,
                repository_commit=capture.repository.commit,
                source_pin=capture.repository.source_pin.as_dict(),
                git_tree_sha1=capture.git_tree_sha1,
                source_tree_sha256=capture.source_tree_sha256,
                runtime_artifact_revision=_text(
                    capture.plugin_record.get("runtime_artifact_revision"),
                    "runtime artifact revision",
                ),
            ),
            "external_prerequisites": [
                dict(item) for item in capture.contract.external_prerequisites
            ],
        }
        for capture in captures
    ]


def runtime_dependency_record(
    contract: object,
    *,
    corroboration: Mapping[str, object],
    full_lock_sha256: str,
    core_wheel: Mapping[str, object],
    repository_commit: str,
    git_tree_sha1: str,
    source_tree_sha256: str,
    runtime_artifact_revision: str,
    source_pin: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Bind an owner declaration and static corroboration to required qualification."""

    from tools.plugin_source_release.model import RoleContract

    if type(contract) is not RoleContract:
        raise PluginSourceReleaseError("runtime dependency role contract is invalid")
    from tools.release_foundation.source_coordinates import SourcePin

    coordinate = SourcePin.parse(
        contract.role,
        source_pin
        if source_pin is not None
        else {
            "repository_id": contract.repository_id,
            "commit": repository_commit,
        },
    )
    corroboration_digest = _text(
        corroboration.get("record_sha256"),
        "static corroboration digest",
    )
    return {
        "declaration": {
            "protocol": RUNTIME_DEPENDENCY_DECLARATION_PROTOCOL,
            "authority": "branespace_release_owner",
            "scope": "manifest_declared_python_runtime_artifacts",
            "host_provided_python_import_roots": ["branespace"],
            "interpreter_provided": "qualified_cpython_standard_library",
            "declared_external_python_distributions": list(
                contract.declared_external_python_distributions
            ),
            "declared_external_python_import_roots": list(
                contract.declared_external_python_import_roots
            ),
        },
        "static_corroboration": dict(corroboration),
        "qualification_binding": {
            "protocol": RUNTIME_QUALIFICATION_PROTOCOL,
            "status": "required_external_evidence",
            "qualification_authority": "held_full_compatibility_lock_release_procedure",
            "descriptive_verifier_path": "scripts/verify.py",
            "verifier_mode": "installed_core",
            "role": contract.role,
            "repository_id": coordinate.repository_id,
            **(
                {"source_subpath": coordinate.source_subpath}
                if coordinate.source_subpath != "."
                else {}
            ),
            "plugin_id": contract.plugin_id,
            "full_compatibility_lock_sha256": full_lock_sha256,
            "host_provided_core_wheel": dict(core_wheel),
            "repository_commit": repository_commit,
            "git_tree_sha1": git_tree_sha1,
            "source_tree_sha256": source_tree_sha256,
            "runtime_artifact_revision": runtime_artifact_revision,
            "static_corroboration_sha256": corroboration_digest,
        },
    }


def render_spdx(
    repository_records: Sequence[Mapping[str, object]],
    *,
    release: Mapping[str, object],
    document_namespace: str,
) -> bytes:
    """Render the bounded SPDX 2.3 package inventory for redistributed first-party code."""

    _validate_document_namespace(document_namespace)
    version = release.get("version")
    if type(version) is not str or not version:
        raise PluginSourceReleaseError("release version is unavailable for SPDX")
    packages: list[dict[str, object]] = [
        {
            "SPDXID": "SPDXRef-PluginSourceCollection",
            "name": "branespace-first-party-plugin-sources",
            "versionInfo": version,
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": "AGPL-3.0-only",
            "licenseDeclared": "AGPL-3.0-only",
            "copyrightText": "NOASSERTION",
        }
    ]
    relationships: list[dict[str, str]] = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": "SPDXRef-PluginSourceCollection",
        }
    ]
    for record in repository_records:
        role = _text(record.get("role"), "repository role")
        package_id = f"SPDXRef-Plugin-{role.replace('_', '-')}"
        packages.append(
            {
                "SPDXID": package_id,
                "name": _text(record.get("plugin_id"), "plugin identity"),
                "versionInfo": _text(record.get("plugin_version"), "plugin version"),
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": False,
                "checksums": [
                    {
                        "algorithm": "SHA256",
                        "checksumValue": _digest_hex(
                            record.get("source_tree_sha256"),
                            "source tree digest",
                        ),
                    }
                ],
                "licenseConcluded": "AGPL-3.0-only",
                "licenseDeclared": "AGPL-3.0-only",
                "copyrightText": "NOASSERTION",
            }
        )
        relationships.append(
            {
                "spdxElementId": "SPDXRef-PluginSourceCollection",
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": package_id,
            }
        )
    document = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "Branespace first-party plugin source release",
        "documentNamespace": document_namespace,
        "creationInfo": {
            "created": datetime.fromtimestamp(SOURCE_DATE_EPOCH, tz=UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            "creators": ["Tool: branespace-plugin-source-release"],
        },
        "packages": packages,
        "relationships": relationships,
    }
    return canonical_json_bytes(document)


def render_third_party_notices(
    repository_records: Sequence[Mapping[str, object]],
    *,
    license_sha256: str,
    notice_sha256: str,
) -> bytes:
    """State redistributed and deliberately external material without overclaiming."""

    lines = [
        "Branespace first-party plugin source release",
        "==============================================",
        "",
        "The seven source trees in this archive are first-party Branespace plugins",
        "distributed under the shared AGPL-3.0-only policy identified below.",
        "",
        f"Shared AGPL-3.0-only license text: {license_sha256}",
        f"Owner NOTICE text: {notice_sha256}",
        "",
        "The release owner declares no external Python distribution requirement for",
        "these exact seven manifest-declared runtime-artifact sets. Static import",
        "inspection only corroborates that declaration; repo-owned installed-Core",
        "qualification remains required and is bound in the archive manifest.",
        "No third-party Python package is redistributed in this archive.",
        "The following operator-provided prerequisites are explicitly external and",
        "are not included in this archive:",
    ]
    prerequisites = [
        (_text(record.get("role"), "repository role"), prerequisite)
        for record in repository_records
        for prerequisite in _sequence(
            record.get("external_prerequisites"),
            "external prerequisites",
        )
    ]
    if not prerequisites:
        lines.append("- None.")
    for role, prerequisite_value in prerequisites:
        prerequisite = _mapping(prerequisite_value, "external prerequisite")
        if prerequisite.get("redistributed") is not False:
            raise PluginSourceReleaseError("external prerequisite is not marked non-redistributed")
        lines.append(
            f"- {role}: {_text(prerequisite.get('description'), 'prerequisite description')}"
        )
    lines.extend(("", "Pinned source identities (transport location is external):"))
    for record in repository_records:
        lines.append(
            "- "
            + _text(record.get("role"), "repository role")
            + ": "
            + _text(record.get("repository_id"), "repository identity")
            + " @ "
            + _text(record.get("commit"), "repository commit")
            + (
                " / " + _text(record["source_subpath"], "source subpath")
                if "source_subpath" in record
                else ""
            )
        )
    lines.append("")
    return "\n".join(lines).encode("utf-8")


def render_manifest(
    *,
    repository_records: Sequence[Mapping[str, object]],
    full_lock_sha256: str,
    projection_sha256: str,
    document_namespace: str,
    license_path: str,
    license_sha256: str,
    notice_path: str,
    notice_sha256: str,
    spdx_sha256: str,
    third_party_notices_sha256: str,
) -> bytes:
    """Render the exact closed inventory and every non-source artifact coordinate."""

    if license_sha256 != AGPL_3_ONLY_LICENSE_SHA256:
        raise PluginSourceReleaseError("manifest license is not the approved AGPL-3.0-only text")
    manifest = {
        "schema_id": SCHEMA_ID,
        "schema_version": SCHEMA_VERSION,
        "distribution_kind": "first_party_source_and_installable_catalog_transport",
        "archive_profile": ARCHIVE_PROFILE,
        "source_tree_digest_protocol": SOURCE_TREE_DIGEST_PROTOCOL,
        "catalog_tree_digest_protocol": CATALOG_TREE_DIGEST_PROTOCOL,
        "source_date_epoch": SOURCE_DATE_EPOCH,
        "compatibility": {
            "full_lock_sha256": full_lock_sha256,
            "projection_path": PROJECTION_PATH,
            "projection_sha256": projection_sha256,
        },
        "repositories": list(repository_records),
        "legal": {
            "license_expression": "AGPL-3.0-only",
            "shared_license": {"path": license_path, "sha256": license_sha256},
            "shared_notice": {"path": notice_path, "sha256": notice_sha256},
            "spdx": {"path": SPDX_PATH, "sha256": spdx_sha256},
            "third_party_notices": {
                "path": THIRD_PARTY_NOTICES_PATH,
                "sha256": third_party_notices_sha256,
            },
            "spdx_document_namespace": document_namespace,
        },
    }
    if "plugin_id" in manifest or "plugin_version" in manifest:
        raise PluginSourceReleaseError(
            "source collection must not acquire an umbrella plugin identity"
        )
    return canonical_json_bytes(manifest)


def digest_addressed_text_path(contents: bytes) -> str:
    return f"legal/texts/{hashlib.sha256(contents).hexdigest()}.txt"


def sha256(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


def _file_record(file: CapturedFile) -> dict[str, object]:
    return {
        "path": file.relative,
        "git_mode": "100755" if file.mode == 0o755 else "100644",
        "size": len(file.contents),
        "sha256": file.sha256,
    }


def _validate_document_namespace(value: str) -> None:
    try:
        value.encode("ascii")
        parsed = urlsplit(value)
        port = parsed.port
    except (UnicodeError, ValueError) as exc:
        raise PluginSourceReleaseError("SPDX document namespace is invalid") from exc
    if (
        value != value.strip()
        or any(character.isspace() or ord(character) < 0x20 for character in value)
        or parsed.scheme != "https"
        or parsed.hostname is None
        or port is not None
        or parsed.username is not None
        or parsed.password is not None
        or not parsed.path.startswith("/")
        or parsed.query
        or parsed.fragment
    ):
        raise PluginSourceReleaseError("SPDX document namespace must be one absolute HTTPS URI")


def _digest_hex(value: object, label: str) -> str:
    text = _text(value, label)
    if not text.startswith("sha256:") or len(text) != 71:
        raise PluginSourceReleaseError(f"{label} is invalid")
    try:
        bytes.fromhex(text.removeprefix("sha256:"))
    except ValueError as exc:
        raise PluginSourceReleaseError(f"{label} is invalid") from exc
    return text.removeprefix("sha256:")


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise PluginSourceReleaseError(f"{label} is not an exact object")
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    if type(value) is not list:
        raise PluginSourceReleaseError(f"{label} is not an exact list")
    return value


def _text(value: object, label: str) -> str:
    if type(value) is not str or not value:
        raise PluginSourceReleaseError(f"{label} is not exact text")
    return value


__all__ = (
    "derive_public_compatibility_projection",
    "derive_spdx_document_namespace",
    "digest_addressed_text_path",
    "render_manifest",
    "render_spdx",
    "render_third_party_notices",
    "repository_manifest_records",
    "runtime_dependency_record",
    "sha256",
)
