"""Pinned operator-document inventory and its closed local schema dependencies."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath

from tools.compatibility.compatibility_primitives import parse_json_object
from tools.release_foundation.errors import ReleaseValidationError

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
        return source.replace("integration-v1.md", "integration-v2.md")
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


REFERENCED_SCHEMA_ROLES = frozenset({"source_pins_schema", "four_role_evidence_schema"})


def bundle_documents_for(records: Mapping[str, object]) -> dict[str, tuple[str, str]]:
    documents = (
        BUNDLE_DOCUMENTS if "official_plugin_inventory" in records else LEGACY_BUNDLE_DOCUMENTS
    )
    expected = {role for role, _destination in documents.values()}
    if set(records) - expected or expected - set(records) - REFERENCED_SCHEMA_ROLES:
        raise ReleaseValidationError("compatibility lock operator-document roles are invalid")
    return {path: coordinate for path, coordinate in documents.items() if coordinate[0] in records}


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
