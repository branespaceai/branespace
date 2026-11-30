"""Closed first-public Web Shell rollback-selection record.

The first public Web Shell release has no prior qualified Web Shell tuple to
select.  This record makes that absence explicit and binds the only supported
same-release stopped-node recovery procedure.  The bootstrap status is fixed
to the first stable version so a later release cannot silently reuse it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    parse_json_object,
    read_regular_file,
    sha256_bytes,
    validate_schema_value,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_support.identity import CORE_VERSION

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = (
    REPOSITORY_ROOT / "docs/release/schemas/0.1.0/web-shell-rollback-selection-v1.schema.json"
)
RECOVERY_RUNBOOK_PATH = REPOSITORY_ROOT / "docs/release/runbooks/0.1.0-backup-restore-rollback.md"
SCHEMA_ID = "branespace.web_shell_rollback_selection.v1"
RELEASE_VERSION = CORE_VERSION
STATUS = "unavailable_first_public_release"


class WebShellRollbackSelectionError(ReleaseValidationError):
    """The first-public rollback selection is malformed or not current."""


def create_web_shell_rollback_selection_bytes(
    *,
    compatibility_record_bytes: bytes,
    compatibility_lock_bytes: bytes,
    shell_archive_bytes: bytes,
    integration_contract_bytes: bytes,
) -> bytes:
    """Create the sole honest bootstrap selection from exact captured inputs."""

    runbook = _runbook_bytes()
    value = {
        "schema_id": SCHEMA_ID,
        "schema_version": 1,
        "release_version": RELEASE_VERSION,
        "status": STATUS,
        "binary_rollback_available": False,
        "recovery_mode": "restore_snapshot_with_current_exact_tuple_only",
        "prior_selection": None,
        "current_selection": _current_selection(
            compatibility_record_bytes=compatibility_record_bytes,
            compatibility_lock_bytes=compatibility_lock_bytes,
            shell_archive_bytes=shell_archive_bytes,
            integration_contract_bytes=integration_contract_bytes,
        ),
        "recovery_runbook": {
            "id": "branespace.stopped_node_backup_restore_rollback.v1",
            "bundle_path": "docs/release/0.1.0-backup-restore-rollback.md",
            "sha256": _digest(runbook),
        },
        "future_release_requirement": "select_prior_qualified_complete_tuple",
    }
    raw = canonical_json_bytes(value)
    validate_web_shell_rollback_selection_bytes(
        raw,
        compatibility_record_bytes=compatibility_record_bytes,
        compatibility_lock_bytes=compatibility_lock_bytes,
        shell_archive_bytes=shell_archive_bytes,
        integration_contract_bytes=integration_contract_bytes,
    )
    return raw


def validate_web_shell_rollback_selection_bytes(
    raw: bytes,
    *,
    compatibility_record_bytes: bytes,
    compatibility_lock_bytes: bytes,
    shell_archive_bytes: bytes,
    integration_contract_bytes: bytes,
) -> dict[str, object]:
    """Validate canonical bytes and every current-selection correlation."""

    try:
        value = parse_json_object(raw, label="Web Shell rollback selection")
        if raw != canonical_json_bytes(value):
            raise CompatibilityLockError("rollback selection is not canonical JSON")
        schema_raw = read_regular_file(SCHEMA_PATH, label="Web Shell rollback schema")
        schema = parse_json_object(schema_raw, label="Web Shell rollback schema")
        validate_schema_value(value, schema=schema, root=schema, path="$", depth=0)
        expected_selection = _current_selection(
            compatibility_record_bytes=compatibility_record_bytes,
            compatibility_lock_bytes=compatibility_lock_bytes,
            shell_archive_bytes=shell_archive_bytes,
            integration_contract_bytes=integration_contract_bytes,
        )
        if value.get("current_selection") != expected_selection:
            raise CompatibilityLockError("rollback selection differs from the current tuple")
        runbook = value.get("recovery_runbook")
        if type(runbook) is not dict or runbook.get("sha256") != _digest(_runbook_bytes()):
            raise CompatibilityLockError("rollback selection recovery runbook differs")
        return value
    except CompatibilityLockError as exc:
        raise WebShellRollbackSelectionError("Web Shell rollback selection is invalid") from exc


def rollback_selection_sha256(raw: bytes) -> str:
    """Digest already validated canonical selection bytes."""

    if type(raw) is not bytes or not raw:
        raise WebShellRollbackSelectionError("Web Shell rollback selection is invalid")
    return _digest(raw)


def recovery_runbook_sha256() -> str:
    """Return the exact repository-owned recovery-runbook digest."""

    return _digest(_runbook_bytes())


def _current_selection(
    *,
    compatibility_record_bytes: bytes,
    compatibility_lock_bytes: bytes,
    shell_archive_bytes: bytes,
    integration_contract_bytes: bytes,
) -> dict[str, str]:
    inputs: Mapping[str, bytes] = {
        "compatibility_record_sha256": compatibility_record_bytes,
        "core_compatibility_lock_sha256": compatibility_lock_bytes,
        "shell_archive_sha256": shell_archive_bytes,
        "integration_contract_sha256": integration_contract_bytes,
    }
    if any(type(contents) is not bytes or not contents for contents in inputs.values()):
        raise WebShellRollbackSelectionError("Web Shell rollback selection inputs are invalid")
    return {name: _digest(contents) for name, contents in inputs.items()}


def _runbook_bytes() -> bytes:
    try:
        return read_regular_file(RECOVERY_RUNBOOK_PATH, label="recovery runbook")
    except CompatibilityLockError as exc:
        raise WebShellRollbackSelectionError("Web Shell recovery runbook is unavailable") from exc


def _digest(contents: bytes) -> str:
    return f"sha256:{sha256_bytes(contents)}"


__all__ = (
    "RECOVERY_RUNBOOK_PATH",
    "RELEASE_VERSION",
    "SCHEMA_ID",
    "STATUS",
    "WebShellRollbackSelectionError",
    "create_web_shell_rollback_selection_bytes",
    "recovery_runbook_sha256",
    "rollback_selection_sha256",
    "validate_web_shell_rollback_selection_bytes",
)
