"""Canonical acceptance-audit construction from one final lock and evidence set."""

from __future__ import annotations

import hashlib
import os
import stat
from datetime import datetime
from pathlib import Path

from tools.compatibility.compatibility_bundle_inventory import BoundPrivateTree, ExactTreeSnapshot
from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
    ACCEPTANCE_PROCEDURES_SOURCE_PATH,
    CompatibilityLockError,
    acceptance_gate_names,
    canonical_json_bytes,
    load_compatibility_lock,
    validate_acceptance_audit_bytes,
    validate_acceptance_evidence_bytes,
    validate_acceptance_procedures_bytes,
)
from tools.four_role_acceptance_support.acceptance_lock import load_four_role_lock
from tools.four_role_acceptance_support.base import FourRoleAcceptanceError
from tools.release_foundation.durable_record import publish_durable_record
from tools.release_support.clean_pins import verify_clean_source_pins
from tools.release_support.identity import REPOSITORY_ROOT, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs

MAX_EVIDENCE_BYTES = 16 * 1024 * 1024


def create_acceptance_audit(
    output: Path,
    *,
    compatibility_lock: Path,
    evidence_directory: Path,
    runtime_pin: str,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    spatial_local_lexical_repository: Path,
) -> Path:
    """Validate E, construct canonical A, and atomically publish it once."""

    validate_release_inputs(runtime_pin=runtime_pin)
    lock_bytes = _read_private_file(compatibility_lock, label="compatibility lock")
    lock = _load_exact_lock(compatibility_lock)
    if lock_bytes != canonical_json_bytes(lock):
        raise ReleaseValidationError("compatibility lock changed while it was read")
    source_pins = lock["source_pins"]
    if type(source_pins) is not dict or source_pins["core"]["commit"] != runtime_pin:
        raise ReleaseValidationError("compatibility lock Core pin differs from runtime R")
    documents = lock["operator_documents"]
    if type(documents) is not dict:
        raise ReleaseValidationError("compatibility lock operator documents are invalid")
    procedure_record = documents["acceptance_procedure_registry"]
    if (
        type(procedure_record) is not dict
        or procedure_record["bundle_path"] != ACCEPTANCE_PROCEDURES_BUNDLE_PATH
    ):
        raise ReleaseValidationError("compatibility lock procedure registry path is invalid")
    procedure_path = REPOSITORY_ROOT / ACCEPTANCE_PROCEDURES_SOURCE_PATH
    procedure_bytes = _read_tracked_registry_file(procedure_path)
    if procedure_record["sha256"] != _digest(procedure_bytes):
        raise ReleaseValidationError("runtime procedure registry differs from the final lock")
    try:
        procedures = validate_acceptance_procedures_bytes(procedure_bytes)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"acceptance procedure registry is invalid: {exc}") from exc
    gates = acceptance_gate_names()
    try:
        with BoundPrivateTree.open(evidence_directory, max_files=len(gates)) as evidence_tree:
            evidence_snapshot = evidence_tree.snapshot()
            evidence_bytes = _evidence_bytes(evidence_snapshot, gates=gates)
            return _create_from_evidence(
                output,
                compatibility_lock=compatibility_lock,
                runtime_pin=runtime_pin,
                ollama_provider_repository=ollama_provider_repository,
                openai_provider_repository=openai_provider_repository,
                public_text_link_filter_repository=public_text_link_filter_repository,
                agentic_engine_repository=agentic_engine_repository,
                memory_repository=memory_repository,
                macos_computer_repository=macos_computer_repository,
                spatial_local_lexical_repository=spatial_local_lexical_repository,
                lock=lock,
                lock_bytes=lock_bytes,
                procedures=procedures,
                gates=gates,
                evidence_tree=evidence_tree,
                evidence_snapshot=evidence_snapshot,
                evidence_bytes=evidence_bytes,
            )
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"acceptance evidence tree is invalid: {exc}") from exc


def _create_from_evidence(
    output: Path,
    *,
    compatibility_lock: Path,
    runtime_pin: str,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    spatial_local_lexical_repository: Path,
    lock: dict[str, object],
    lock_bytes: bytes,
    procedures: dict[str, object],
    gates: tuple[str, ...],
    evidence_tree: BoundPrivateTree,
    evidence_snapshot: ExactTreeSnapshot,
    evidence_bytes: dict[str, bytes],
) -> Path:
    evidence_root = evidence_tree.root
    audit: dict[str, object] = {
        "schema_id": "branespace.release_acceptance_audit.v1",
        "schema_version": 1,
        "compatibility_lock_sha256": _digest(canonical_json_bytes(lock)),
        "release": lock["release"],
        "source_pins": lock["source_pins"],
        "qualified_host": lock["qualified_host"],
        "gates": {
            gate_id: {
                "status": "passed",
                "evidence": {
                    "bundle_path": f"evidence/{gate_id}.json",
                    "sha256": _digest(evidence_bytes[gate_id]),
                },
            }
            for gate_id in gates
        },
    }
    audit_bytes = canonical_json_bytes(audit)
    try:
        validated = validate_acceptance_audit_bytes(audit_bytes, lock=lock)
        validated_evidence = {
            gate_id: validate_acceptance_evidence_bytes(
                evidence_bytes[gate_id],
                lock=lock,
                audit=validated,
                procedures=procedures,
                gate_id=gate_id,
            )
            for gate_id in gates
        }
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"acceptance evidence is invalid: {exc}") from exc
    _validate_final_gate_order(validated_evidence)
    destination = _canonical_absent_output(
        output,
        evidence_root=evidence_root,
        source_roots=(
            REPOSITORY_ROOT,
            ollama_provider_repository,
            openai_provider_repository,
            public_text_link_filter_repository,
            agentic_engine_repository,
            memory_repository,
            macos_computer_repository,
            spatial_local_lexical_repository,
        ),
    )
    if _read_private_file(compatibility_lock, label="compatibility lock") != lock_bytes:
        raise ReleaseValidationError("compatibility lock changed during audit construction")
    verify_clean_source_pins(
        runtime_pin=runtime_pin,
        compatibility_lock=compatibility_lock,
        ollama_provider_repository=ollama_provider_repository,
        openai_provider_repository=openai_provider_repository,
        public_text_link_filter_repository=public_text_link_filter_repository,
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
    )
    evidence_tree.assert_current(evidence_snapshot)

    def validate_output(raw: bytes) -> None:
        if raw != audit_bytes:
            raise ReleaseValidationError("recovered acceptance audit differs from current evidence")
        try:
            validate_acceptance_audit_bytes(raw, lock=lock)
        except CompatibilityLockError as exc:
            raise ReleaseValidationError("recovered acceptance audit is invalid") from exc

    publish_durable_record(
        destination,
        create_bytes=lambda: audit_bytes,
        validate_bytes=validate_output,
    )
    try:
        if _read_private_file(compatibility_lock, label="compatibility lock") != lock_bytes:
            raise ReleaseValidationError("compatibility lock changed after audit publication")
        evidence_tree.assert_current(evidence_snapshot)
        verify_clean_source_pins(
            runtime_pin=runtime_pin,
            compatibility_lock=compatibility_lock,
            ollama_provider_repository=ollama_provider_repository,
            openai_provider_repository=openai_provider_repository,
            public_text_link_filter_repository=public_text_link_filter_repository,
            agentic_engine_repository=agentic_engine_repository,
            memory_repository=memory_repository,
            macos_computer_repository=macos_computer_repository,
            spatial_local_lexical_repository=spatial_local_lexical_repository,
        )
    except (CompatibilityLockError, ReleaseValidationError) as exc:
        raise ReleaseValidationError(
            "acceptance audit was published, but final currentness failed; "
            "preserve it and treat it as unqualified"
        ) from exc
    return destination


def _evidence_bytes(
    snapshot: ExactTreeSnapshot,
    *,
    gates: tuple[str, ...],
) -> dict[str, bytes]:
    expected_names = {f"{gate_id}.json" for gate_id in gates}
    found = snapshot.file_bytes()
    if snapshot.directory_paths() or set(found) != expected_names:
        raise ReleaseValidationError("acceptance evidence directory has an invalid gate inventory")
    return {gate_id: found[f"{gate_id}.json"] for gate_id in gates}


def _validate_final_gate_order(evidence: dict[str, dict[str, object]]) -> None:
    final_gate = "pre_closeout_clean_source_worktrees"
    final_started = _timestamp(str(evidence[final_gate]["started_at_utc"]))
    latest_other = max(
        _timestamp(str(record["completed_at_utc"]))
        for gate_id, record in evidence.items()
        if gate_id != final_gate
    )
    if final_started < latest_other:
        raise ReleaseValidationError("pre-closeout clean-pin evidence is not the final gate")


def _timestamp(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReleaseValidationError("acceptance evidence timestamp is invalid") from exc


def _load_exact_lock(path: Path) -> dict[str, object]:
    try:
        lock = load_compatibility_lock(path)
        four_role = load_four_role_lock(path)
    except (CompatibilityLockError, FourRoleAcceptanceError) as exc:
        raise ReleaseValidationError("compatibility lock is not the exact release profile") from exc
    if four_role.sha256 != _digest(canonical_json_bytes(lock)):
        raise ReleaseValidationError("compatibility lock changed during validation")
    return lock


def _canonical_absent_output(
    path: Path,
    *,
    evidence_root: Path,
    source_roots: tuple[Path, ...],
) -> Path:
    expanded = path.expanduser()
    if expanded.name in {"", ".", ".."}:
        raise ReleaseValidationError("acceptance audit output has an unsafe name")
    try:
        parent = expanded.parent.resolve(strict=True)
        repositories = tuple(root.resolve(strict=True) for root in source_roots)
    except OSError as exc:
        raise ReleaseValidationError("acceptance audit output parent is unavailable") from exc
    output = parent / expanded.name
    if any(output == repository or repository in output.parents for repository in repositories):
        raise ReleaseValidationError("acceptance audit output must be outside source repositories")
    if output == evidence_root or evidence_root in output.parents:
        raise ReleaseValidationError("acceptance audit output must be outside evidence E")
    return output


def _read_private_file(path: Path, *, label: str) -> bytes:
    return _read_stable_regular_file(
        path,
        label=label,
        required_mode=0o600,
        mode_description="private",
    )


def _read_tracked_registry_file(path: Path) -> bytes:
    return _read_stable_regular_file(
        path,
        label="acceptance procedure registry",
        required_mode=0o644,
        mode_description="canonical tracked",
    )


def _read_stable_regular_file(
    path: Path,
    *,
    label: str,
    required_mode: int,
    mode_description: str,
) -> bytes:
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) != required_mode
            or before.st_size < 0
            or before.st_size > MAX_EVIDENCE_BYTES
        ):
            raise ReleaseValidationError(f"{label} is not a {mode_description} regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            contents = stream.read(MAX_EVIDENCE_BYTES + 1)
        after = os.fstat(descriptor)
        if len(contents) > MAX_EVIDENCE_BYTES or _file_identity(before) != _file_identity(after):
            raise ReleaseValidationError(f"{label} changed while it was read")
        return contents
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _file_identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


def _digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"
