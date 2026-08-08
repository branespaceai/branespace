#!/usr/bin/env python3
"""Validate one canonical SG4 compatibility lock and its closed bundle."""

from __future__ import annotations

import argparse
import hashlib
import re
import shlex
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from tools.compatibility_bundle_inventory import BoundPrivateTree, ExactTreeSnapshot
from tools.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
)
from tools.compatibility_primitives import (
    mapping as _mapping,
)
from tools.compatibility_primitives import (
    parse_json_object as _parse_json_object,
)
from tools.compatibility_primitives import (
    read_regular_file as _read_regular_file,
)
from tools.compatibility_primitives import (
    safe_relative_path as _safe_relative_path,
)
from tools.compatibility_primitives import (
    sha256_bytes as _sha256_bytes,
)
from tools.compatibility_primitives import (
    strip_sha256 as _strip_sha256,
)
from tools.compatibility_primitives import (
    validate_schema_value as _validate_schema_value,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPOSITORY_ROOT / "docs/release/schemas/compatibility-lock-v1.schema.json"
ACCEPTANCE_AUDIT_SCHEMA_PATH = (
    REPOSITORY_ROOT / "docs/release/schemas/acceptance-audit-v1.schema.json"
)
RELEASE_TAG_RECEIPT_SCHEMA_PATH = (
    REPOSITORY_ROOT / "docs/release/schemas/release-tag-receipt-v1.schema.json"
)
LOCK_FILENAME = "compatibility-lock.json"
CHECKSUM_FILENAME = "SHA256SUMS"
ACCEPTANCE_AUDIT_BUNDLE_PATH = "docs/release/0.1.0rc1-acceptance-audit.json"
ACCEPTANCE_PROCEDURES_BUNDLE_PATH = "docs/release/0.1.0rc1-acceptance-procedures.json"
RELEASE_TAG_NAME = "v0.1.0rc1"
MAX_RELEASE_FILES = 4096

SCHEMA_ID = "branespace.release_compatibility_lock.v1"
CATALOG_DIGEST_PROTOCOL = "branespace.release_catalog_tree.v1"
CHECKSUM_LINE_PATTERN = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9._+/-]+)\n")

EXPECTED_REPOSITORIES = {
    "core": "branespace",
    "agentic_engine": "agentic_engine",
    "memory": "memory",
    "macos_computer_resource": "agentic_computer_resource_local",
}
EXPECTED_PLUGIN_IDS = {
    "ollama": "ai.branespace.provider.ollama",
    "agentic_engine": "ai.branespace.core.agentic_engine",
    "memory": "ai.branespace.memory.local_vector",
    "macos_computer_resource": "ai.branespace.provider.computer.local_macos",
}
EXPECTED_SIDECAR_CAPABILITIES = {
    "agent_run": "agent.run",
    "leaf_model_infer": "model.infer",
    "model_embed": "model.embed",
    "memory_recall": "memory.recall",
    "memory_observe": "memory.observe",
    "memory_revectorize": "memory.revectorize",
    "computer_execute": "computer.execute",
}
EXPECTED_SIDECAR_PLUGIN_ROLES = {
    "agent_run": "agentic_engine",
    "leaf_model_infer": "ollama",
    "model_embed": "ollama",
    "memory_recall": "memory",
    "memory_observe": "memory",
    "memory_revectorize": "memory",
    "computer_execute": "macos_computer_resource",
}
FOUR_ROLE_DERIVED_GATES = frozenset(
    {
        "external_clean_pins",
        "ollama_inference_live",
        "ollama_embedding_source_live",
        "ollama_embedding_target_live",
        "memory_revectorization_live",
        "sqlite_integrity_foreign_keys",
        "sensitive_content_scan",
    }
)
INSTALLED_CORE_DIRECT_GATES = frozenset(
    {
        "cli_control_matrix",
        "cli_sigint",
        "computer_t1_process_crash",
        "computer_two_run_contention",
        "http_control_matrix",
        "metadata_only_fresh_process",
        "restart_no_resumption_matrix",
    }
)
DEPENDENCY_WHEELHOUSE_GATES = frozenset(
    {
        "agentic_engine_test_suite",
        "artifact_install_smoke",
        *INSTALLED_CORE_DIRECT_GATES,
        "core_artifact_build",
        "core_non_live_test_suite",
        "external_clean_pins",
        "four_role_cli_live",
        "four_role_http_live",
        "installed_loopback_server_smoke",
        "macos_computer_test_suite",
        "memory_revectorization_live",
        "ollama_embedding_source_live",
        "ollama_embedding_target_live",
        "ollama_inference_live",
        "sensitive_content_scan",
        "sqlite_integrity_foreign_keys",
    }
)


def load_compatibility_lock(path: Path) -> dict[str, object]:
    """Read, schema-check, correlate, and require exact canonical file bytes."""

    raw = _read_regular_file(path, label="compatibility lock")
    return validate_compatibility_lock_bytes(raw)


def validate_compatibility_lock_bytes(raw: bytes) -> dict[str, object]:
    """Validate lock bytes already captured from one descriptor-bound tree."""

    lock = _parse_json_object(raw, label="compatibility lock")
    if raw != canonical_json_bytes(lock):
        raise CompatibilityLockError("compatibility lock bytes are not canonical JSON")
    schema = _parse_json_object(
        _read_regular_file(SCHEMA_PATH, label="compatibility lock schema"),
        label="compatibility lock schema",
    )
    _validate_schema_value(lock, schema=schema, root=schema, path="$", depth=0)
    _validate_release_correlations(lock)
    return lock


def load_acceptance_audit(
    path: Path,
    *,
    lock: Mapping[str, object],
) -> dict[str, object]:
    """Read one canonical audit and bind it to an already-final lock."""

    raw = _read_regular_file(path, label="acceptance audit")
    return validate_acceptance_audit_bytes(raw, lock=lock)


def validate_acceptance_audit_bytes(
    raw: bytes,
    *,
    lock: Mapping[str, object],
) -> dict[str, object]:
    """Validate canonical audit bytes already captured from a trusted source."""

    audit = _parse_json_object(raw, label="acceptance audit")
    if raw != canonical_json_bytes(audit):
        raise CompatibilityLockError("acceptance audit bytes are not canonical JSON")
    schema = _acceptance_audit_schema()
    _validate_schema_value(audit, schema=schema, root=schema, path="$", depth=0)
    lock_digest = f"sha256:{_sha256_bytes(canonical_json_bytes(lock))}"
    if (
        audit["compatibility_lock_sha256"] != lock_digest
        or audit["release"] != lock["release"]
        or audit["source_pins"] != lock["source_pins"]
        or audit["qualified_host"] != lock["qualified_host"]
    ):
        raise CompatibilityLockError("acceptance audit does not match its compatibility lock")
    return audit


def acceptance_gate_names() -> tuple[str, ...]:
    """Return the frozen, ordered acceptance gate inventory from its schema."""

    schema = _acceptance_audit_schema()
    definitions = _mapping(schema["$defs"], path="$defs")
    gates = _mapping(definitions["gates"], path="$defs.gates")
    required = gates["required"]
    if type(required) is not list or any(type(name) is not str for name in required):
        raise CompatibilityLockError("acceptance audit schema gate inventory is invalid")
    if len(required) != len(set(required)):
        raise CompatibilityLockError("acceptance audit schema repeats a gate")
    return tuple(required)


def load_acceptance_procedures(path: Path) -> dict[str, object]:
    """Load the closed, R-pinned gate procedure registry."""

    raw = _read_regular_file(path, label="acceptance procedure registry")
    return validate_acceptance_procedures_bytes(raw)


def validate_acceptance_procedures_bytes(raw: bytes) -> dict[str, object]:
    """Validate procedure bytes captured from one descriptor-bound tree."""

    registry = _parse_json_object(raw, label="acceptance procedure registry")
    if raw != canonical_json_bytes(registry):
        raise CompatibilityLockError("acceptance procedure registry is not canonical JSON")
    schema = _acceptance_audit_schema()
    definitions = _mapping(schema["$defs"], path="$defs")
    registry_schema = _mapping(
        definitions["acceptance_procedure_registry"],
        path="$defs.acceptance_procedure_registry",
    )
    _validate_schema_value(
        registry,
        schema=registry_schema,
        root=schema,
        path="$",
        depth=0,
    )
    procedures = _mapping(registry["procedures"], path="acceptance procedures")
    procedure_ids: set[str] = set()
    four_role_gates: set[str] = set()
    derived_gates: set[str] = set()
    dependency_wheelhouse_gates: set[str] = set()
    installed_core_direct_gates: set[str] = set()
    for gate_id in acceptance_gate_names():
        procedure = _mapping(procedures[gate_id], path=f"acceptance procedures.{gate_id}")
        expected_id = f"branespace.release.gate.{gate_id}.v1"
        if procedure["procedure_id"] != expected_id or expected_id in procedure_ids:
            raise CompatibilityLockError("acceptance procedure identity is invalid")
        procedure_ids.add(expected_id)
        if procedure["details_kind"] == "four_role":
            four_role_gates.add(gate_id)
        if procedure["evidence_source"] == "four_role_derived":
            derived_gates.add(gate_id)
        _validate_procedure_command(procedure)
        if (
            procedure["details_kind"] == "generic"
            and procedure["evidence_source"] == "direct"
            and _procedure_uses_installed_python(procedure)
        ):
            installed_core_direct_gates.add(gate_id)
        if _procedure_uses_dependency_wheelhouse(procedure):
            dependency_wheelhouse_gates.add(gate_id)
    if four_role_gates != {"four_role_cli_live", "four_role_http_live"}:
        raise CompatibilityLockError("acceptance four-role procedure inventory is invalid")
    if derived_gates != FOUR_ROLE_DERIVED_GATES:
        raise CompatibilityLockError("derived acceptance procedure inventory is invalid")
    if installed_core_direct_gates != INSTALLED_CORE_DIRECT_GATES:
        raise CompatibilityLockError("installed-Core direct procedure inventory is invalid")
    if dependency_wheelhouse_gates != DEPENDENCY_WHEELHOUSE_GATES:
        raise CompatibilityLockError(
            "acceptance dependency wheelhouse procedure inventory is invalid"
        )
    return registry


def _validate_procedure_command(procedure: Mapping[str, object]) -> None:
    command = str(procedure["command_template"])
    try:
        arguments = shlex.split(command, posix=True)
    except ValueError as exc:
        raise CompatibilityLockError("acceptance procedure command is malformed") from exc
    if not arguments or any(
        token in {"&&", "||", ";", "|", "<", ">"} or "`" in token or "$(" in token
        for token in arguments
    ):
        raise CompatibilityLockError("acceptance procedure command is not shell-free")
    release_positions = [
        index
        for index, token in enumerate(arguments)
        if token == "{release_tool}" or token.endswith("tools/release.py")
    ]
    four_role_positions = [
        index
        for index, token in enumerate(arguments)
        if token.endswith("tools/four_role_acceptance.py")
    ]
    direct_generic = (
        procedure["details_kind"] == "generic" and procedure["evidence_source"] == "direct"
    )
    if release_positions or four_role_positions:
        if release_positions and four_role_positions:
            raise CompatibilityLockError("acceptance procedure authority command is ambiguous")
        expected_prefixes = {
            (
                "{runtime_python}",
                "-I",
                "-S",
                "-B",
                "tools/release.py",
            ),
            (
                "{runtime_python}",
                "-I",
                "-S",
                "-B",
                "{release_tool}",
            ),
        }
        positions = release_positions
        if four_role_positions:
            expected_prefixes = {
                (
                    "{installed_python}",
                    "-I",
                    "-S",
                    "-B",
                    "{core_runtime}/tools/four_role_acceptance.py",
                )
            }
            positions = four_role_positions
        if positions != [4] or tuple(arguments[:5]) not in expected_prefixes:
            raise CompatibilityLockError(
                "acceptance authority procedure requires exact Python -I -S -B isolation"
            )
    elif arguments[0] in {"{runtime_python}", "{external_python}", "{installed_python}"}:
        if (
            (arguments[0] == "{installed_python}" and not direct_generic)
            or len(arguments) < 3
            or arguments[1] != "-B"
            or "-I" in arguments[2:]
            or "-S" in arguments[2:]
        ):
            raise CompatibilityLockError(
                "ordinary acceptance Python procedure requires the exact -B prefix"
            )
    if direct_generic != ("timeout_seconds" in procedure):
        raise CompatibilityLockError("acceptance procedure timeout authority is invalid")


def _procedure_uses_installed_python(procedure: Mapping[str, object]) -> bool:
    try:
        arguments = shlex.split(str(procedure["command_template"]), posix=True)
    except ValueError as exc:
        raise CompatibilityLockError("acceptance procedure command is malformed") from exc
    return bool(arguments) and arguments[0] == "{installed_python}"


def _procedure_uses_dependency_wheelhouse(procedure: Mapping[str, object]) -> bool:
    try:
        arguments = shlex.split(str(procedure["command_template"]), posix=True)
    except ValueError as exc:
        raise CompatibilityLockError("acceptance procedure command is malformed") from exc
    flags = [index for index, token in enumerate(arguments) if token == "--dependency-wheelhouse"]
    placeholders = [
        index for index, token in enumerate(arguments) if token == "{dependency_wheelhouse}"
    ]
    if not flags and not placeholders:
        return (
            procedure["details_kind"] == "generic"
            and procedure["evidence_source"] == "direct"
            and _procedure_uses_installed_python(procedure)
        )
    if len(flags) != 1 or placeholders != [flags[0] + 1]:
        raise CompatibilityLockError("acceptance dependency wheelhouse coordinate is invalid")
    return True


def validate_release_tag_receipt_bytes(
    raw: bytes,
    *,
    lock: Mapping[str, object],
    audit_bytes: bytes,
    checksums_bytes: bytes,
    closeout_pin: str,
) -> dict[str, object]:
    """Validate canonical annotated-tag message bytes against K and bundle material."""

    receipt = _parse_json_object(raw, label="release tag receipt")
    if raw != canonical_json_bytes(receipt):
        raise CompatibilityLockError("release tag receipt is not canonical JSON")
    schema = _parse_json_object(
        _read_regular_file(RELEASE_TAG_RECEIPT_SCHEMA_PATH, label="release tag receipt schema"),
        label="release tag receipt schema",
    )
    _validate_schema_value(receipt, schema=schema, root=schema, path="$", depth=0)
    try:
        verified_at = datetime.fromisoformat(str(receipt["verified_at_utc"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise CompatibilityLockError("release tag receipt timestamp is invalid") from exc
    if (
        receipt["release"] != lock["release"]
        or receipt["tag_name"] != RELEASE_TAG_NAME
        or receipt["closeout_commit"] != closeout_pin
        or receipt["compatibility_lock_sha256"]
        != f"sha256:{_sha256_bytes(canonical_json_bytes(lock))}"
        or receipt["acceptance_audit_sha256"] != f"sha256:{_sha256_bytes(audit_bytes)}"
        or receipt["bundle_checksums_sha256"] != f"sha256:{_sha256_bytes(checksums_bytes)}"
        or receipt["qualified_host"] != lock["qualified_host"]
        or verified_at.tzinfo != UTC
    ):
        raise CompatibilityLockError("release tag receipt does not match K and its bundle")
    return receipt


def validate_acceptance_evidence(
    path: Path,
    *,
    lock: Mapping[str, object],
    audit: Mapping[str, object],
    procedures: Mapping[str, object],
    gate_id: str,
) -> dict[str, object]:
    """Validate one canonical evidence record and its exact audit coordinate."""

    raw = _read_regular_file(path, label="acceptance evidence")
    return validate_acceptance_evidence_bytes(
        raw,
        lock=lock,
        audit=audit,
        procedures=procedures,
        gate_id=gate_id,
    )


def validate_acceptance_evidence_bytes(
    raw: bytes,
    *,
    lock: Mapping[str, object],
    audit: Mapping[str, object],
    procedures: Mapping[str, object],
    gate_id: str,
) -> dict[str, object]:
    """Validate canonical evidence bytes and their exact audit coordinate."""

    evidence = _parse_json_object(raw, label="acceptance evidence")
    if raw != canonical_json_bytes(evidence):
        raise CompatibilityLockError("acceptance evidence bytes are not canonical JSON")
    schema = _acceptance_audit_schema()
    definitions = _mapping(schema["$defs"], path="$defs")
    evidence_schema = _mapping(
        definitions["acceptance_evidence"],
        path="$defs.acceptance_evidence",
    )
    _validate_schema_value(
        evidence,
        schema=evidence_schema,
        root=schema,
        path="$",
        depth=0,
    )
    gates = _mapping(audit["gates"], path="acceptance audit gates")
    gate = _mapping(gates[gate_id], path=f"acceptance audit gates.{gate_id}")
    coordinate = _mapping(gate["evidence"], path=f"acceptance audit gates.{gate_id}.evidence")
    procedure_map = _mapping(procedures["procedures"], path="acceptance procedures")
    procedure = _mapping(procedure_map[gate_id], path=f"acceptance procedures.{gate_id}")
    procedure_id = procedure["procedure_id"]
    procedure_digest = f"sha256:{_sha256_bytes(canonical_json_bytes(procedure))}"
    source_evidence_sha256 = {
        "cli": _mapping(
            _mapping(gates["four_role_cli_live"], path="four_role_cli_live")["evidence"],
            path="four_role_cli_live.evidence",
        )["sha256"],
        "http": _mapping(
            _mapping(gates["four_role_http_live"], path="four_role_http_live")["evidence"],
            path="four_role_http_live.evidence",
        )["sha256"],
    }
    expected_path = f"evidence/{gate_id}.json"
    expected_lock_digest = f"sha256:{_sha256_bytes(canonical_json_bytes(lock))}"
    try:
        started = datetime.fromisoformat(str(evidence["started_at_utc"]).replace("Z", "+00:00"))
        completed = datetime.fromisoformat(str(evidence["completed_at_utc"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise CompatibilityLockError("acceptance evidence timestamps are invalid") from exc
    if (
        coordinate["bundle_path"] != expected_path
        or coordinate["sha256"] != f"sha256:{_sha256_bytes(raw)}"
        or evidence["gate_id"] != gate_id
        or evidence["procedure_id"] != procedure_id
        or evidence["procedure_sha256"] != procedure_digest
        or evidence["compatibility_lock_sha256"] != expected_lock_digest
        or evidence["required_checks_run"] != evidence["required_checks_passed"]
        or started.tzinfo != UTC
        or completed.tzinfo != UTC
        or started > completed
    ):
        raise CompatibilityLockError("acceptance evidence does not match its audit gate")
    _validate_evidence_details(
        evidence,
        lock=lock,
        gate_id=gate_id,
        procedure_id=str(procedure_id),
        details_kind=str(procedure["details_kind"]),
        evidence_source=str(procedure["evidence_source"]),
        source_evidence_sha256=source_evidence_sha256,
    )
    return evidence


def verify_bundle(root: Path) -> dict[str, object]:
    """Verify the exact checksum inventory and lock-referenced bundle material."""

    with BoundPrivateTree.open(root, max_files=MAX_RELEASE_FILES) as bound:
        initial = bound.snapshot()
        expected_paths, checksums = _verified_checksum_snapshot(initial)
        bundle_files = initial.file_bytes()
        lock_raw = _required_bundle_bytes(bundle_files, LOCK_FILENAME)
        lock = validate_compatibility_lock_bytes(lock_raw)
        if checksums[LOCK_FILENAME] != _sha256_bytes(canonical_json_bytes(lock)):
            raise CompatibilityLockError("compatibility lock changed during bundle verification")
        audit = validate_acceptance_audit_bytes(
            _required_bundle_bytes(bundle_files, ACCEPTANCE_AUDIT_BUNDLE_PATH),
            lock=lock,
        )
        procedure_record = _mapping(
            _mapping(lock["operator_documents"], path="operator_documents")[
                "acceptance_procedure_registry"
            ],
            path="operator_documents.acceptance_procedure_registry",
        )
        if procedure_record["bundle_path"] != ACCEPTANCE_PROCEDURES_BUNDLE_PATH:
            raise CompatibilityLockError("acceptance procedure registry path is invalid")
        procedures = validate_acceptance_procedures_bytes(
            _required_bundle_bytes(bundle_files, ACCEPTANCE_PROCEDURES_BUNDLE_PATH)
        )

        allowed_paths = {LOCK_FILENAME, ACCEPTANCE_AUDIT_BUNDLE_PATH}
        if ACCEPTANCE_AUDIT_BUNDLE_PATH not in checksums:
            raise CompatibilityLockError("release bundle is missing its acceptance audit")
        gates = _mapping(audit["gates"], path="acceptance audit gates")
        if tuple(gates) != tuple(sorted(gates)):
            raise CompatibilityLockError("acceptance audit gates are not canonical")
        validated_evidence: dict[str, dict[str, object]] = {}
        for gate_id in acceptance_gate_names():
            gate = _mapping(gates[gate_id], path=f"acceptance audit gates.{gate_id}")
            coordinate = _mapping(
                gate["evidence"],
                path=f"acceptance audit gates.{gate_id}.evidence",
            )
            relative = _safe_relative_path(coordinate["bundle_path"])
            if relative in allowed_paths:
                raise CompatibilityLockError("acceptance evidence bundle paths are not unique")
            if checksums.get(relative) != _strip_sha256(coordinate["sha256"]):
                raise CompatibilityLockError(
                    "acceptance evidence coordinates do not match the bundle"
                )
            validated_evidence[gate_id] = validate_acceptance_evidence_bytes(
                _required_bundle_bytes(bundle_files, relative),
                lock=lock,
                audit=audit,
                procedures=procedures,
                gate_id=gate_id,
            )
            allowed_paths.add(relative)
        cli_details = _mapping(
            validated_evidence["four_role_cli_live"]["four_role_details"],
            path="four_role_cli_live.four_role_details",
        )
        http_details = _mapping(
            validated_evidence["four_role_http_live"]["four_role_details"],
            path="four_role_http_live.four_role_details",
        )
        if cli_details["combined_catalog_sha256"] != http_details["combined_catalog_sha256"]:
            raise CompatibilityLockError("four-role surfaces disagree on the combined catalog")
        _validate_final_gate_order(validated_evidence)
        for section_name in ("dependency_locks", "artifacts", "operator_documents"):
            section = _mapping(lock[section_name], path=section_name)
            for value in section.values():
                record = _mapping(value, path=section_name)
                relative = _safe_relative_path(record["bundle_path"])
                if checksums.get(relative) != _strip_sha256(record["sha256"]):
                    raise CompatibilityLockError(
                        f"{section_name} coordinates do not match the bundle"
                    )
                allowed_paths.add(relative)

        catalogs = _mapping(lock["catalogs"], path="catalogs")
        if catalogs["digest_protocol"] != CATALOG_DIGEST_PROTOCOL:
            raise CompatibilityLockError("catalog digest protocol is unavailable")
        catalog_files: dict[str, dict[str, bytes]] = {}
        for role in EXPECTED_REPOSITORIES:
            record = _mapping(catalogs[role], path=f"catalogs.{role}")
            catalog_relative = _safe_relative_path(record["bundle_path"])
            files = initial.subtree_files(catalog_relative)
            _validate_manifest_whitelist_catalog(files)
            if _catalog_tree_sha256(files) != record["tree_sha256"]:
                raise CompatibilityLockError("a release catalog digest does not match")
            catalog_files[role] = files
            catalog_prefix = PurePosixPath(catalog_relative)
            allowed_paths.update(
                (catalog_prefix / PurePosixPath(relative)).as_posix() for relative in files
            )

        _verify_plugin_manifests(catalog_files=catalog_files, lock=lock)
        if set(expected_paths) != allowed_paths:
            raise CompatibilityLockError(
                "release bundle contains material not declared by the lock"
            )
        final = bound.snapshot()
        final_paths, final_checksums = _verified_checksum_snapshot(final)
        if final != initial or final_paths != expected_paths or final_checksums != checksums:
            raise CompatibilityLockError("release bundle changed during verification")
        bound.assert_current(final)
        return lock


def _validate_final_gate_order(evidence: Mapping[str, Mapping[str, object]]) -> None:
    final_gate = "pre_closeout_clean_source_worktrees"
    try:
        final_started = datetime.fromisoformat(
            str(evidence[final_gate]["started_at_utc"]).replace("Z", "+00:00")
        )
        latest_other = max(
            datetime.fromisoformat(str(record["completed_at_utc"]).replace("Z", "+00:00"))
            for gate_id, record in evidence.items()
            if gate_id != final_gate
        )
    except ValueError as exc:
        raise CompatibilityLockError("acceptance evidence timestamps are invalid") from exc
    if final_started < latest_other:
        raise CompatibilityLockError("pre-closeout clean-pin evidence is not the final gate")


def _verified_checksum_snapshot(
    snapshot: ExactTreeSnapshot,
) -> tuple[tuple[str, ...], dict[str, str]]:
    """Read and authenticate one complete, bounded snapshot of bundle bytes."""

    inventory = snapshot.file_bytes()
    if LOCK_FILENAME not in inventory or CHECKSUM_FILENAME not in inventory:
        raise CompatibilityLockError("release bundle metadata is incomplete")
    expected_paths = tuple(path for path in inventory if path != CHECKSUM_FILENAME)
    checksums = _load_checksums_bytes(inventory[CHECKSUM_FILENAME])
    if tuple(checksums) != expected_paths:
        raise CompatibilityLockError("SHA256SUMS does not enumerate the exact bundle")
    for relative in expected_paths:
        contents = inventory[relative]
        if checksums[relative] != _sha256_bytes(contents):
            raise CompatibilityLockError("a bundle file does not match SHA256SUMS")
    return expected_paths, checksums


def catalog_tree_sha256(root: Path) -> str:
    """Hash one manifest-whitelist catalog using the frozen v1 framing."""

    with BoundPrivateTree.open(root, max_files=MAX_RELEASE_FILES) as bound:
        snapshot = bound.snapshot()
        files = snapshot.file_bytes()
        digest = _catalog_tree_sha256(files)
        bound.assert_current(snapshot)
        return digest


def _catalog_tree_sha256(files: Mapping[str, bytes]) -> str:
    if not files:
        raise CompatibilityLockError("release catalog is empty")
    digest = hashlib.sha256()
    for relative, contents in files.items():
        relative_bytes = relative.encode("utf-8")
        digest.update(len(relative_bytes).to_bytes(8, "big"))
        digest.update(relative_bytes)
        digest.update(len(contents).to_bytes(8, "big"))
        digest.update(contents)
    return f"sha256:{digest.hexdigest()}"


def _acceptance_audit_schema() -> dict[str, object]:
    return _parse_json_object(
        _read_regular_file(ACCEPTANCE_AUDIT_SCHEMA_PATH, label="acceptance audit schema"),
        label="acceptance audit schema",
    )


def _validate_evidence_details(
    evidence: Mapping[str, object],
    *,
    lock: Mapping[str, object],
    gate_id: str,
    procedure_id: str,
    details_kind: str,
    evidence_source: str,
    source_evidence_sha256: Mapping[str, object],
) -> None:
    generic = evidence.get("generic_details")
    four_role = evidence.get("four_role_details")
    if details_kind == "generic":
        details = _mapping(generic, path="acceptance evidence generic_details")
        if (
            four_role is not None
            or details["procedure_id"] != procedure_id
            or details["derivation"] != evidence_source
        ):
            raise CompatibilityLockError("acceptance evidence details do not match the procedure")
        source_fields = {
            "cli": details.get("source_cli_evidence_sha256"),
            "http": details.get("source_http_evidence_sha256"),
        }
        if evidence_source == "direct" and any(
            value is not None for value in source_fields.values()
        ):
            raise CompatibilityLockError("direct acceptance evidence claims derived sources")
        if evidence_source == "four_role_derived" and source_fields != source_evidence_sha256:
            raise CompatibilityLockError("derived acceptance evidence has the wrong sources")
        return
    details = _mapping(four_role, path="acceptance evidence four_role_details")
    if generic is not None or evidence_source != "direct":
        raise CompatibilityLockError("acceptance evidence details do not match the procedure")
    pins = _mapping(lock["source_pins"], path="source_pins")
    host = _mapping(lock["qualified_host"], path="qualified_host")
    ollama = _mapping(lock["ollama"], path="ollama")
    models = _mapping(lock["models"], path="models")
    inference = _mapping(models["inference"], path="models.inference")
    source = _mapping(models["embedding_source"], path="models.embedding_source")
    target = _mapping(models["embedding_target"], path="models.embedding_target")
    catalogs = _mapping(lock["catalogs"], path="catalogs")
    plugins = _mapping(lock["plugins"], path="plugins")
    sidecars = _mapping(lock["provider_sidecars"], path="provider_sidecars")
    memory = _mapping(lock["memory_candidate_probe"], path="memory_candidate_probe")
    expected = {
        "surface": "cli" if gate_id == "four_role_cli_live" else "http",
        "compatibility_lock_sha256": f"sha256:{_sha256_bytes(canonical_json_bytes(lock))}",
        "core_commit": _mapping(pins["core"], path="source_pins.core")["commit"],
        "agentic_engine_commit": _mapping(
            pins["agentic_engine"], path="source_pins.agentic_engine"
        )["commit"],
        "memory_commit": _mapping(pins["memory"], path="source_pins.memory")["commit"],
        "macos_computer_commit": _mapping(
            pins["macos_computer_resource"], path="source_pins.macos_computer_resource"
        )["commit"],
        "operating_system": host["operating_system"],
        "operating_system_version": host["operating_system_version"],
        "operating_system_build": host["operating_system_build"],
        "architecture": host["architecture"],
        "python_implementation": host["python_implementation"],
        "python_version": host["python_version"],
        "pip_version": host["pip_version"],
        "ollama_base_url": ollama["base_url"],
        "ollama_client_executable_path": ollama["client_executable_path"],
        "ollama_client_executable_sha256": ollama["client_executable_sha256"],
        "ollama_client_version": ollama["client_version"],
        "ollama_server_version": ollama["server_version"],
        "inference_model_id": inference["model_id"],
        "inference_model_sha256": inference["manifest_sha256"],
        "source_embedding_model_id": source["model_id"],
        "source_embedding_model_sha256": source["manifest_sha256"],
        "source_embedding_dimensions": source["dimensions"],
        "target_embedding_model_id": target["model_id"],
        "target_embedding_model_sha256": target["manifest_sha256"],
        "target_embedding_dimensions": target["dimensions"],
        "core_catalog_sha256": _mapping(catalogs["core"], path="catalogs.core")["tree_sha256"],
        "agentic_engine_catalog_sha256": _mapping(
            catalogs["agentic_engine"], path="catalogs.agentic_engine"
        )["tree_sha256"],
        "memory_catalog_sha256": _mapping(catalogs["memory"], path="catalogs.memory")[
            "tree_sha256"
        ],
        "macos_computer_catalog_sha256": _mapping(
            catalogs["macos_computer_resource"], path="catalogs.macos_computer_resource"
        )["tree_sha256"],
        "plugins_sha256": f"sha256:{_sha256_bytes(canonical_json_bytes(plugins))}",
        "provider_sidecars_sha256": (f"sha256:{_sha256_bytes(canonical_json_bytes(sidecars))}"),
        "agent_provider_id": _mapping(sidecars["agent_run"], path="sidecars.agent_run")[
            "provider_id"
        ],
        "model_infer_provider_id": _mapping(
            sidecars["leaf_model_infer"], path="sidecars.leaf_model_infer"
        )["provider_id"],
        "model_embed_provider_id": _mapping(sidecars["model_embed"], path="sidecars.model_embed")[
            "provider_id"
        ],
        "memory_plugin_id": memory["memory_plugin_id"],
        "memory_recall_provider_id": memory["memory_recall_provider_id"],
        "memory_observe_provider_id": memory["memory_observe_provider_id"],
        "memory_scope_id": memory["memory_scope_id"],
        "computer_provider_id": _mapping(
            sidecars["computer_execute"], path="sidecars.computer_execute"
        )["provider_id"],
    }
    if any(details.get(name) != value for name, value in expected.items()):
        raise CompatibilityLockError("four-role evidence details differ from the release lock")


def _validate_release_correlations(lock: Mapping[str, object]) -> None:
    source_pins = _mapping(lock["source_pins"], path="source_pins")
    for role, repository_id in EXPECTED_REPOSITORIES.items():
        pin = _mapping(source_pins[role], path=f"source_pins.{role}")
        if pin["repository_id"] != repository_id:
            raise CompatibilityLockError("a source pin names the wrong repository")

    plugins = _mapping(lock["plugins"], path="plugins")
    for role, plugin_id in EXPECTED_PLUGIN_IDS.items():
        plugin = _mapping(plugins[role], path=f"plugins.{role}")
        if plugin["plugin_id"] != plugin_id:
            raise CompatibilityLockError("a plugin coordinate names the wrong plugin")

    sidecars = _mapping(lock["provider_sidecars"], path="provider_sidecars")
    for role, capability in EXPECTED_SIDECAR_CAPABILITIES.items():
        sidecar = _mapping(sidecars[role], path=f"provider_sidecars.{role}")
        plugin = _mapping(
            plugins[EXPECTED_SIDECAR_PLUGIN_ROLES[role]],
            path=f"plugins.{EXPECTED_SIDECAR_PLUGIN_ROLES[role]}",
        )
        if (
            sidecar["capability_name"] != capability
            or sidecar["provider_plugin_id"] != plugin["plugin_id"]
            or sidecar["activated_manifest_digest"] != plugin["activated_manifest_digest"]
            or sidecar["runtime_artifact_revision"] != plugin["runtime_artifact_revision"]
        ):
            raise CompatibilityLockError("a provider sidecar is not pinned to its plugin")

    candidate = _mapping(lock["memory_candidate_probe"], path="memory_candidate_probe")
    memory_plugin = _mapping(plugins["memory"], path="plugins.memory")
    recall = _mapping(sidecars["memory_recall"], path="provider_sidecars.memory_recall")
    observe = _mapping(sidecars["memory_observe"], path="provider_sidecars.memory_observe")
    if (
        candidate["memory_plugin_id"] != memory_plugin["plugin_id"]
        or candidate["memory_recall_provider_id"] != recall["provider_id"]
        or candidate["memory_observe_provider_id"] != observe["provider_id"]
    ):
        raise CompatibilityLockError("Memory candidate probe does not match its sidecars")

    models = _mapping(lock["models"], path="models")
    inference = _mapping(models["inference"], path="models.inference")
    source = _mapping(models["embedding_source"], path="models.embedding_source")
    target = _mapping(models["embedding_target"], path="models.embedding_target")
    if (
        inference["provider_id"] != sidecars["leaf_model_infer"]["provider_id"]
        or source["provider_id"] != sidecars["model_embed"]["provider_id"]
        or target["provider_id"] != sidecars["model_embed"]["provider_id"]
        or source["model_id"] == target["model_id"]
        or source["manifest_sha256"] == target["manifest_sha256"]
    ):
        raise CompatibilityLockError("model coordinates do not match their sidecars")

    paths: list[str] = [
        ACCEPTANCE_AUDIT_BUNDLE_PATH,
        *(f"evidence/{gate_id}.json" for gate_id in acceptance_gate_names()),
    ]
    catalogs = _mapping(lock["catalogs"], path="catalogs")
    paths.extend(
        _safe_relative_path(_mapping(catalogs[role], path="catalogs")["bundle_path"])
        for role in EXPECTED_REPOSITORIES
    )
    for section_name in ("dependency_locks", "artifacts", "operator_documents"):
        section = _mapping(lock[section_name], path=section_name)
        paths.extend(
            _safe_relative_path(_mapping(item, path=section_name)["bundle_path"])
            for item in section.values()
        )
    if len(paths) != len(set(paths)):
        raise CompatibilityLockError("release bundle paths are not unique")
    if any(path in {LOCK_FILENAME, CHECKSUM_FILENAME} for path in paths):
        raise CompatibilityLockError("release material cannot replace bundle metadata")
    parsed = tuple(PurePosixPath(path) for path in paths)
    for index, left in enumerate(parsed):
        for right in parsed[index + 1 :]:
            if (
                left.parts == right.parts[: len(left.parts)]
                or right.parts == left.parts[: len(right.parts)]
            ):
                raise CompatibilityLockError("release bundle paths overlap by ancestry")


def _verify_plugin_manifests(
    *,
    catalog_files: Mapping[str, Mapping[str, bytes]],
    lock: Mapping[str, object],
) -> None:
    plugins = _mapping(lock["plugins"], path="plugins")
    catalog_role = {
        "ollama": "core",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer_resource": "macos_computer_resource",
    }
    for plugin_role, role in catalog_role.items():
        plugin = _mapping(plugins[plugin_role], path=f"plugins.{plugin_role}")
        matches: list[bytes] = []
        for relative, raw in catalog_files[role].items():
            if PurePosixPath(relative).name != "plugin.json":
                continue
            manifest = _parse_json_object(
                raw,
                label="plugin manifest",
            )
            if manifest.get("id") == plugin["plugin_id"]:
                matches.append(raw)
        if len(matches) != 1:
            raise CompatibilityLockError("a pinned plugin manifest is not unique")
        digest = f"sha256:{_sha256_bytes(matches[0])}"
        if digest != plugin["source_manifest_sha256"]:
            raise CompatibilityLockError("a source plugin manifest digest does not match")


def _validate_manifest_whitelist_catalog(files: Mapping[str, bytes]) -> None:
    manifest_paths = tuple(
        relative for relative in files if PurePosixPath(relative).name == "plugin.json"
    )
    if not manifest_paths:
        raise CompatibilityLockError("release catalog contains no plugin manifest")
    expected: set[str] = set(manifest_paths)
    plugin_ids: set[str] = set()
    for manifest_relative in manifest_paths:
        manifest = _parse_json_object(
            files[manifest_relative],
            label="plugin manifest",
        )
        plugin_id = manifest.get("id")
        if type(plugin_id) is not str or not plugin_id or plugin_id in plugin_ids:
            raise CompatibilityLockError("release catalog plugin identity is invalid")
        plugin_ids.add(plugin_id)
        parent = PurePosixPath(manifest_relative).parent
        for field_name in ("runtime_artifacts", "migrations"):
            declared = manifest.get(field_name, [])
            if type(declared) is not list or any(type(item) is not str for item in declared):
                raise CompatibilityLockError("plugin manifest artifact declaration is invalid")
            if len(declared) != len(set(declared)):
                raise CompatibilityLockError("plugin manifest repeats an artifact declaration")
            for relative in declared:
                safe = _safe_relative_path(relative)
                joined = (parent / PurePosixPath(safe)).as_posix()
                expected.add(joined)
    if set(files) != expected:
        raise CompatibilityLockError("release catalog is not a manifest whitelist")


def _load_checksums_bytes(raw: bytes) -> dict[str, str]:
    try:
        text = raw.decode("ascii")
    except UnicodeError as exc:
        raise CompatibilityLockError("SHA256SUMS is not canonical ASCII") from exc
    if not text or not text.endswith("\n"):
        raise CompatibilityLockError("SHA256SUMS is not canonical")
    checksums: dict[str, str] = {}
    for line in text.splitlines(keepends=True):
        match = CHECKSUM_LINE_PATTERN.fullmatch(line)
        if match is None:
            raise CompatibilityLockError("SHA256SUMS contains an invalid record")
        digest, relative = match.groups()
        relative = _safe_relative_path(relative)
        if relative == CHECKSUM_FILENAME or relative in checksums:
            raise CompatibilityLockError("SHA256SUMS contains a forbidden record")
        checksums[relative] = digest
    if tuple(checksums) != tuple(sorted(checksums)):
        raise CompatibilityLockError("SHA256SUMS records are not sorted")
    return checksums


def _required_bundle_bytes(files: Mapping[str, bytes], relative: str) -> bytes:
    try:
        return files[relative]
    except KeyError as exc:
        raise CompatibilityLockError("release bundle is missing declared material") from exc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="Validate one canonical lock.")
    validate.add_argument("lock", type=Path)
    bundle = commands.add_parser(
        "verify-bundle",
        help="Validate a bundle's lock, exact checksum inventory, catalogs, and files.",
    )
    bundle.add_argument("bundle_root", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "validate":
            load_compatibility_lock(args.lock)
            print(f"compatibility lock valid: {args.lock}")
        else:
            verify_bundle(args.bundle_root)
            print(f"release bundle valid: {args.bundle_root}")
    except CompatibilityLockError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
