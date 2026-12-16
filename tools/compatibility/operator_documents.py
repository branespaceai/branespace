"""Pinned operator-document inventory and its closed local schema dependencies."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import PurePosixPath

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    parse_json_object,
    safe_relative_path,
)
from tools.compatibility.schema_documents import HOTFIX5_SCHEMA
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.source_coordinates import MONOREPO_ID, PROJECT_BY_ROLE

BUNDLE_DOCUMENTS = {
    "docs/release/runbooks/0.1.0rc1-release-notes.md": (
        "changelog",
        "docs/release/0.1.0rc1-release-notes.md",
    ),
    ".github/SECURITY.md": ("security_policy", ".github/SECURITY.md"),
    "docs/release/runbooks/0.1.0rc1-support-envelope.md": (
        "support_policy",
        "docs/release/0.1.0rc1-support-envelope.md",
    ),
    "docs/release/README.md": ("release_readme", "docs/release/README.md"),
    "docs/release/runbooks/0.1.0rc1-backup-restore-rollback.md": (
        "backup_restore_rollback",
        "docs/release/0.1.0rc1-backup-restore-rollback.md",
    ),
    "docs/release/runbooks/0.1.0rc1-compatibility-lock-and-bundle.md": (
        "compatibility_lock_and_bundle",
        "docs/release/0.1.0rc1-compatibility-lock-and-bundle.md",
    ),
    "docs/release/runbooks/0.1.0rc1-installation-and-verification.md": (
        "installation_and_verification",
        "docs/release/0.1.0rc1-installation-and-verification.md",
    ),
    "docs/release/runbooks/0.1.0rc1-operator-recovery.md": (
        "operator_recovery",
        "docs/release/0.1.0rc1-operator-recovery.md",
    ),
    "docs/release/0.1.0rc1-web-shell-integration-v1.md": (
        "web_shell_integration",
        "docs/release/0.1.0rc1-web-shell-integration-v1.md",
    ),
    "docs/release/schemas/compatibility-lock-v1.schema.json": (
        "compatibility_lock_schema",
        "docs/release/schemas/compatibility-lock-v1.schema.json",
    ),
    "docs/release/schemas/acceptance-audit-v1.schema.json": (
        "acceptance_audit_schema",
        "docs/release/schemas/acceptance-audit-v1.schema.json",
    ),
    "docs/release/schemas/source-pins-v1.schema.json": (
        "source_pins_schema",
        "docs/release/schemas/source-pins-v1.schema.json",
    ),
    "docs/release/schemas/acceptance-four-role-evidence-v1.schema.json": (
        "four_role_evidence_schema",
        "docs/release/schemas/acceptance-four-role-evidence-v1.schema.json",
    ),
    "docs/release/schemas/release-tag-receipt-v1.schema.json": (
        "release_tag_receipt_schema",
        "docs/release/schemas/release-tag-receipt-v1.schema.json",
    ),
    "docs/release/qualification/0.1.0rc1-acceptance-procedures.json": (
        "acceptance_procedure_registry",
        "docs/release/0.1.0rc1-acceptance-procedures.json",
    ),
    "docs/release/qualification/0.1.0rc1-production-release-convergence.md": (
        "subgoal4_release_plan",
        "docs/release/0.1.0rc1-production-release-convergence.md",
    ),
    "tests/fixtures/governance/web_shell_presenter_proof_v1.json": (
        "web_shell_presenter_proof_vector",
        "tests/fixtures/governance/web_shell_presenter_proof_v1.json",
    ),
}

LEGACY_BUNDLE_DOCUMENTS = BUNDLE_DOCUMENTS


def _stable_document_source(source: str, role: str) -> str:
    if role.endswith("_schema"):
        return source.replace("/schemas/", "/schemas/0.1.0/")
    if role == "release_readme":
        return "docs/release/runbooks/0.1.0-release-operations.md"
    if role == "web_shell_integration":
        return source.replace("0.1.0rc1", "0.1.0").replace("integration-v1.md", "integration-v2.md")
    return source.replace("0.1.0rc1", "0.1.0")


BUNDLE_DOCUMENTS = {
    _stable_document_source(src, role): (
        role,
        _stable_document_source(destination, role)
        if role == "web_shell_integration"
        else destination.replace("0.1.0rc1", "0.1.0"),
    )
    for src, (role, destination) in LEGACY_BUNDLE_DOCUMENTS.items()
}
for _role, _name in (
    ("official_plugin_inventory", "official-plugin-archives.json"),
    ("official_registry_root", "official-registry-root.json"),
):
    BUNDLE_DOCUMENTS[f"docs/release/locks/0.1.0/{_name}"] = (_role, f"locks/{_name}")


HOTFIX5_DOCUMENTS = BUNDLE_DOCUMENTS | {
    f"docs/release/schemas/0.1.0/{HOTFIX5_SCHEMA}": (
        "hotfix_lock_schema",
        f"docs/release/schemas/{HOTFIX5_SCHEMA}",
    )
}

REFERENCED_SCHEMA_ROLES = frozenset({"source_pins_schema", "four_role_evidence_schema"})


def bundle_documents_for(records: Mapping[str, object]) -> dict[str, tuple[str, str]]:
    documents = (
        BUNDLE_DOCUMENTS if "official_plugin_inventory" in records else LEGACY_BUNDLE_DOCUMENTS
    )
    if "hotfix_lock_schema" in records:
        documents = HOTFIX5_DOCUMENTS
    expected = {role for role, _destination in documents.values()}
    if set(records) - expected or expected - set(records) - REFERENCED_SCHEMA_ROLES:
        raise ReleaseValidationError("compatibility lock operator-document roles are invalid")
    return {path: coordinate for path, coordinate in documents.items() if coordinate[0] in records}


def validate_official_inventory(contents: bytes, pins: Mapping[str, object]) -> None:
    """Bind the reviewed stable archive inventory to its actual upstream source coordinates."""
    value = parse_json_object(contents, label="official archive inventory")
    commit = value.get("pluginCommit")
    if (
        set(value) != {"coreVersion", "held", "packages", "pluginCommit", "pluginRepository"}
        or value.get("coreVersion") != "0.1.0"
        or value.get("pluginRepository") != "https://github.com/branespaceai/branespace_plugins"
        or value.get("held") != ["ai.branespace.skill.adobe_pdf"]
        or not isinstance(commit, str)
        or re.fullmatch("[a-f0-9]{40}", commit) is None
    ):
        raise CompatibilityLockError("official archive inventory has invalid release coordinates")
    for role, project in PROJECT_BY_ROLE.items():
        if role != "core" and pins.get(role) != {
            "repository_id": MONOREPO_ID,
            "source_subpath": project,
            "commit": commit,
        }:
            raise CompatibilityLockError(
                "official archive inventory differs from a locked plugin source"
            )
    packages = value["packages"]
    if type(packages) is not list or len(packages) != 84:
        raise CompatibilityLockError("official archive inventory must include 84 selected packages")
    ids = set()
    paths = set()
    for item in packages:
        if type(item) is not dict or set(item) != {"id", "path", "sha256", "sizeBytes", "version"}:
            raise CompatibilityLockError("official archive package record is invalid")
        plugin_id, digest, version = item["id"], item["sha256"], item["version"]
        path = safe_relative_path(item["path"])
        if (
            type(plugin_id) is not str
            or re.fullmatch(r"ai\.branespace\.[a-z0-9_.-]+", plugin_id) is None
            or type(digest) is not str
            or re.fullmatch("[a-f0-9]{64}", digest) is None
            or type(item["sizeBytes"]) is not int
            or item["sizeBytes"] < 1
            or type(version) is not str
            or not version
            or version != version.strip()
            or plugin_id in value["held"]
            or plugin_id in ids
            or path in paths
        ):
            raise CompatibilityLockError(
                "official archive package coordinate is invalid or repeated"
            )
        ids.add(plugin_id)
        paths.add(path)


def require_schema_dependencies(role: str, contents: bytes, records: Mapping[str, object]) -> None:
    if not role.endswith("_schema"):
        return
    names = {
        PurePosixPath(source).name: item[0]
        for source, item in BUNDLE_DOCUMENTS.items()
        if item[0].endswith("_schema")
    }

    def inspect(value):
        if isinstance(value, list):
            for child in value:
                inspect(child)
        elif isinstance(value, dict):
            for key, child in value.items():
                if key == "$ref":
                    if type(child) is not str:
                        raise ReleaseValidationError("operator schema reference is invalid")
                    document = child.partition("#")[0]
                    if document and names.get(document) not in records:
                        raise ReleaseValidationError("operator schema dependency is not pinned")
                else:
                    inspect(child)

    inspect(parse_json_object(contents, label="operator schema"))
