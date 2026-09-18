"""Canonical, sanitized, transactional evidence for the four-role live gate."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
    CompatibilityLockError,
    canonical_json_bytes,
    load_acceptance_procedures,
    load_compatibility_lock,
    validate_acceptance_evidence_bytes,
)
from tools.four_role_acceptance_support.acceptance_lock import FourRoleLock
from tools.four_role_acceptance_support.base import (
    AcceptanceOutcome,
    FourRoleAcceptanceError,
    required_mapping,
)
from tools.four_role_acceptance_support.evidence_staging import (
    PreStagedEvidence,
    close_pre_staged_evidence,
    link_pre_staged_record,
    pre_stage_four_role_evidence,
)
from tools.four_role_acceptance_support.evidence_transaction import (
    PUBLISHED_GATE_IDS as TRANSACTION_GATE_IDS,
)
from tools.four_role_acceptance_support.evidence_transaction import (
    begin_four_role_evidence_plan,
    commit_four_role_evidence_transaction,
    promote_four_role_evidence_plan,
    rollback_four_role_evidence_transaction,
)

FOUR_ROLE_GATE_IDS = ("four_role_cli_live", "four_role_http_live")
DERIVED_GATE_IDS = (
    "external_clean_pins",
    "ollama_inference_live",
    "ollama_embedding_source_live",
    "ollama_embedding_target_live",
    "memory_revectorization_live",
    "sqlite_integrity_foreign_keys",
    "sensitive_content_scan",
)
PUBLISHED_GATE_IDS = tuple(sorted((*FOUR_ROLE_GATE_IDS, *DERIVED_GATE_IDS)))
if PUBLISHED_GATE_IDS != TRANSACTION_GATE_IDS:
    raise RuntimeError("four-role evidence transaction inventory drifted")


@dataclass(frozen=True, slots=True)
class GateEvidence:
    gate_id: str
    contents: bytes = field(repr=False)

    @property
    def sha256(self) -> str:
        return _digest(self.contents)


@dataclass(frozen=True, slots=True)
class PreparedEvidence:
    records: tuple[GateEvidence, ...]
    compatibility_lock_sha256: str
    procedure_registry_sha256: str
    lock: Mapping[str, object] = field(repr=False)
    procedures: Mapping[str, object] = field(repr=False)

    def record(self, gate_id: str) -> GateEvidence:
        matches = tuple(item for item in self.records if item.gate_id == gate_id)
        if len(matches) != 1:
            raise FourRoleAcceptanceError("Prepared acceptance evidence is incomplete.")
        return matches[0]


@dataclass(frozen=True, slots=True)
class _StagedEvidence:
    name: str
    descriptor: int = field(repr=False)
    identity: tuple[int, int]


def prepare_four_role_evidence(
    *,
    compatibility_lock: Path,
    procedure_registry: Path,
    lock: FourRoleLock,
    outcome: AcceptanceOutcome,
    started_at_utc: str,
    completed_at_utc: str,
) -> PreparedEvidence:
    """Build the closed nine-record evidence transaction without publishing it."""

    lock_value, lock_sha256 = _load_current_lock(compatibility_lock)
    if lock_sha256 != lock.sha256 or lock_sha256 != outcome.compatibility_lock_sha256:
        raise FourRoleAcceptanceError("Compatibility lock changed during acceptance.")
    procedures, registry_sha256 = _load_current_procedures(
        procedure_registry,
        lock=lock_value,
    )
    details = _four_role_details(lock_value, outcome=outcome)
    cli = _evidence_record(
        gate_id="four_role_cli_live",
        procedures=procedures,
        lock_sha256=lock_sha256,
        started_at_utc=started_at_utc,
        completed_at_utc=completed_at_utc,
        summary=(
            "Exact locked CLI seed Observe, restarted Recall, computer-model-computer, "
            "revectorization, post-promotion Recall, custody, and integrity checks passed."
        ),
        checks=12,
        details={**details, "surface": "cli"},
    )
    http = _evidence_record(
        gate_id="four_role_http_live",
        procedures=procedures,
        lock_sha256=lock_sha256,
        started_at_utc=started_at_utc,
        completed_at_utc=completed_at_utc,
        summary=(
            "Authenticated HTTP projection, approval, terminal four-role Run, duplicate "
            "suppression, fresh inspection, custody, and integrity checks passed."
        ),
        checks=10,
        details={**details, "surface": "http"},
    )
    cli_sha256 = _digest(cli)
    http_sha256 = _digest(http)
    records = [
        GateEvidence("four_role_cli_live", cli),
        GateEvidence("four_role_http_live", http),
    ]
    for gate_id in DERIVED_GATE_IDS:
        procedure = _procedure(procedures, gate_id)
        records.append(
            GateEvidence(
                gate_id,
                _evidence_record(
                    gate_id=gate_id,
                    procedures=procedures,
                    lock_sha256=lock_sha256,
                    started_at_utc=started_at_utc,
                    completed_at_utc=completed_at_utc,
                    summary=str(procedure["required_assertion"]),
                    checks=1,
                    details={
                        "schema_id": "branespace.release_generic_gate_details.v1",
                        "procedure_id": procedure["procedure_id"],
                        "derivation": "four_role_derived",
                        "source_cli_evidence_sha256": cli_sha256,
                        "source_http_evidence_sha256": http_sha256,
                    },
                ),
            )
        )
    records.sort(key=lambda item: item.gate_id)
    if tuple(item.gate_id for item in records) != PUBLISHED_GATE_IDS:
        raise FourRoleAcceptanceError("Prepared acceptance evidence inventory is invalid.")
    return PreparedEvidence(
        records=tuple(records),
        compatibility_lock_sha256=lock_sha256,
        procedure_registry_sha256=registry_sha256,
        lock=lock_value,
        procedures=procedures,
    )


def publish_four_role_evidence(
    directory: Path,
    *,
    prepared: PreparedEvidence,
    compatibility_lock: Path,
    procedure_registry: Path,
    require_runtime_current: Callable[[], None],
) -> tuple[Path, ...]:
    """Validate and publish all nine files as one no-replace transaction."""

    contents = {item.gate_id: item.contents for item in prepared.records}
    pre_staged: PreStagedEvidence | None = None
    transaction = None
    stages: dict[str, _StagedEvidence] = {}
    committed = False
    try:
        pre_staged = pre_stage_four_role_evidence(directory, records=contents)
        transaction = begin_four_role_evidence_plan(
            directory,
            records=contents,
            identities={item.gate_id: item.identity for item in pre_staged.records},
        )
        root = transaction.root
        directory_descriptor = transaction.directory_descriptor
        _require_directory_current(root, directory_descriptor)
        _require_additional_currentness(require_runtime_current)
        _require_prepared_inputs_current(
            prepared,
            compatibility_lock=compatibility_lock,
            procedure_registry=procedure_registry,
        )
        for record in prepared.records:
            staged = link_pre_staged_record(
                pre_staged,
                gate_id=record.gate_id,
                target_name=transaction.stage_name(record.gate_id),
                target_directory_descriptor=directory_descriptor,
            )
            stages[record.gate_id] = _StagedEvidence(
                name=transaction.stage_name(record.gate_id),
                descriptor=staged.descriptor,
                identity=staged.identity,
            )
        _validate_records(prepared)
        _require_directory_current(root, directory_descriptor)
        _require_absent_targets(directory_descriptor, prepared.records)
        promote_four_role_evidence_plan(transaction)
        for record in prepared.records:
            stage = stages[record.gate_id]
            _require_stage_current(directory_descriptor, stage, record)
            try:
                os.link(
                    stage.name,
                    _target_name(record.gate_id),
                    src_dir_fd=directory_descriptor,
                    dst_dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
            except FileExistsError as exc:
                raise FourRoleAcceptanceError("Acceptance evidence target already exists.") from exc
            except OSError as exc:
                raise FourRoleAcceptanceError(
                    "Acceptance evidence publication failed closed."
                ) from exc
            _require_published_record(
                directory_descriptor,
                stage=stage,
                record=record,
                expected_links=2,
            )
        _require_directory_current(root, directory_descriptor)
        _require_prepared_inputs_current(
            prepared,
            compatibility_lock=compatibility_lock,
            procedure_registry=procedure_registry,
        )
        _validate_published_records(
            directory_descriptor,
            prepared=prepared,
            stages=stages,
            expected_links=2,
        )
        _require_prepared_inputs_current(
            prepared,
            compatibility_lock=compatibility_lock,
            procedure_registry=procedure_registry,
        )
        _require_additional_currentness(require_runtime_current)
        close_pre_staged_evidence(pre_staged)
        pre_staged = None
        commit_four_role_evidence_transaction(transaction)
        committed = True
        return tuple(root / f"{item.gate_id}.json" for item in prepared.records)
    except OSError as exc:
        if transaction is not None and not committed:
            rollback_four_role_evidence_transaction(transaction)
        raise FourRoleAcceptanceError("Acceptance evidence publication failed closed.") from exc
    except BaseException:
        if transaction is not None and not committed:
            rollback_four_role_evidence_transaction(transaction)
        raise
    finally:
        if pre_staged is not None:
            close_pre_staged_evidence(pre_staged)


def _require_additional_currentness(callback: Callable[[], None]) -> None:
    try:
        callback()
    except FourRoleAcceptanceError:
        raise
    except Exception as exc:
        raise FourRoleAcceptanceError(
            "Acceptance runtime currentness validation failed closed."
        ) from exc


def _evidence_record(
    *,
    gate_id: str,
    procedures: Mapping[str, object],
    lock_sha256: str,
    started_at_utc: str,
    completed_at_utc: str,
    summary: str,
    checks: int,
    details: Mapping[str, object],
) -> bytes:
    procedure = _procedure(procedures, gate_id)
    details_key = (
        "four_role_details" if procedure["details_kind"] == "four_role" else "generic_details"
    )
    value = {
        "schema_id": "branespace.release_acceptance_evidence.v1",
        "schema_version": 1,
        "gate_id": gate_id,
        "procedure_id": procedure["procedure_id"],
        "procedure_sha256": _digest(canonical_json_bytes(procedure)),
        "compatibility_lock_sha256": lock_sha256,
        "started_at_utc": started_at_utc,
        "completed_at_utc": completed_at_utc,
        "result": "passed",
        "exit_code": 0,
        "required_checks_run": checks,
        "required_checks_passed": checks,
        "required_checks_failed": 0,
        "required_checks_skipped": 0,
        "summary": summary,
        details_key: dict(details),
    }
    return canonical_json_bytes(value)


def _four_role_details(
    lock: Mapping[str, object],
    *,
    outcome: AcceptanceOutcome,
) -> dict[str, object]:
    pins = required_mapping(lock.get("source_pins"), "source pins")
    host = required_mapping(lock.get("qualified_host"), "qualified host")
    ollama = required_mapping(lock.get("ollama"), "Ollama lock")
    models = required_mapping(lock.get("models"), "model locks")
    inference = required_mapping(models.get("inference"), "inference model")
    source = required_mapping(models.get("embedding_source"), "source embedding model")
    target = required_mapping(models.get("embedding_target"), "target embedding model")
    plugins = required_mapping(lock.get("plugins"), "plugin locks")
    sidecars = required_mapping(lock.get("provider_sidecars"), "provider sidecars")
    memory = required_mapping(lock.get("memory_candidate_probe"), "Memory candidate probe")
    role_catalogs = dict(outcome.role_catalog_sha256)
    return {
        "schema_id": "branespace.release_four_role_gate_details.v1",
        "compatibility_lock_sha256": outcome.compatibility_lock_sha256,
        "core_commit": _nested(pins, "core", "commit"),
        "ollama_provider_commit": _nested(pins, "ollama_provider", "commit"),
        "public_text_link_filter_commit": _nested(
            pins,
            "public_text_link_filter",
            "commit",
        ),
        "agentic_engine_commit": _nested(pins, "agentic_engine", "commit"),
        "memory_commit": _nested(pins, "memory", "commit"),
        "macos_computer_commit": _nested(pins, "macos_computer_resource", "commit"),
        **host,
        "ollama_base_url": ollama["base_url"],
        "ollama_client_executable_path": ollama["client_executable_path"],
        "ollama_client_executable_sha256": ollama["client_executable_sha256"],
        "ollama_client_version": ollama["client_version"],
        "ollama_server_version": ollama["server_version"],
        "inference_model_id": inference["model_id"],
        "inference_model_sha256": inference["manifest_sha256"],
        "source_embedding_model_id": source["model_id"],
        "source_embedding_model_sha256": source["manifest_sha256"],
        "source_embedding_dimensions": outcome.source_dimensions,
        "target_embedding_model_id": target["model_id"],
        "target_embedding_model_sha256": target["manifest_sha256"],
        "target_embedding_dimensions": outcome.target_dimensions,
        "core_catalog_sha256": role_catalogs["core"],
        "ollama_provider_catalog_sha256": role_catalogs["ollama_provider"],
        "public_text_link_filter_catalog_sha256": role_catalogs["public_text_link_filter"],
        "agentic_engine_catalog_sha256": role_catalogs["agentic_engine"],
        "memory_catalog_sha256": role_catalogs["memory"],
        "macos_computer_catalog_sha256": role_catalogs["macos_computer_resource"],
        "combined_catalog_sha256": outcome.catalog_sha256,
        "plugins_sha256": _digest(canonical_json_bytes(plugins)),
        "provider_sidecars_sha256": _digest(canonical_json_bytes(sidecars)),
        "agent_provider_id": _nested(sidecars, "agent_run", "provider_id"),
        "model_infer_provider_id": _nested(sidecars, "leaf_model_infer", "provider_id"),
        "model_embed_provider_id": _nested(sidecars, "model_embed", "provider_id"),
        "memory_plugin_id": memory["memory_plugin_id"],
        "memory_recall_provider_id": memory["memory_recall_provider_id"],
        "memory_observe_provider_id": memory["memory_observe_provider_id"],
        "memory_scope_id": memory["memory_scope_id"],
        "computer_provider_id": _nested(sidecars, "computer_execute", "provider_id"),
        "cli_seed_job_id": outcome.cli_seed.job_id,
        "cli_recall_job_id": outcome.cli_recall.job_id,
        "http_job_id": outcome.http_run.job_id,
        "post_revectorization_job_id": outcome.post_revectorization.job_id,
        "revectorization_job_id": outcome.revectorization_job_id,
        "cli_seed_move_count": outcome.cli_seed.move_count,
        "cli_recall_move_count": outcome.cli_recall.move_count,
        "http_move_count": outcome.http_run.move_count,
        "post_revectorization_move_count": outcome.post_revectorization.move_count,
        "source_vector_space_digest": outcome.source_vector_space_digest,
        "target_vector_space_digest": outcome.target_vector_space_digest,
        "fact_sha256": outcome.fact_sha256,
        "sqlite_database_count": outcome.sqlite_database_count,
        "installed_wheel_runtime": True,
        "repository_pins_clean": True,
        "catalog_custody": True,
        "memory_fact_retained": True,
        "memory_recall_observed": True,
        "memory_observe_observed": True,
        "revectorization_promoted": True,
        "private_content_absent_from_core": True,
        "http_duplicate_suppression": True,
        "sqlite_integrity": True,
        "metadata_integrity": True,
        "role_paths_exact": True,
    }


def _load_current_lock(path: Path) -> tuple[dict[str, object], str]:
    try:
        value = load_compatibility_lock(path)
    except CompatibilityLockError as exc:
        raise FourRoleAcceptanceError("Compatibility lock validation failed.") from exc
    return value, _digest(canonical_json_bytes(value))


def _load_current_procedures(
    path: Path,
    *,
    lock: Mapping[str, object],
) -> tuple[dict[str, object], str]:
    try:
        value = load_acceptance_procedures(path)
    except CompatibilityLockError as exc:
        raise FourRoleAcceptanceError("Acceptance procedure registry validation failed.") from exc
    contents = canonical_json_bytes(value)
    digest = _digest(contents)
    documents = required_mapping(lock.get("operator_documents"), "operator documents")
    coordinate = required_mapping(
        documents.get("acceptance_procedure_registry"),
        "acceptance procedure registry coordinate",
    )
    if (
        coordinate.get("bundle_path") != ACCEPTANCE_PROCEDURES_BUNDLE_PATH
        or coordinate.get("sha256") != digest
    ):
        raise FourRoleAcceptanceError(
            "Acceptance procedure registry does not match the compatibility lock."
        )
    return value, digest


def _require_prepared_inputs_current(
    prepared: PreparedEvidence,
    *,
    compatibility_lock: Path,
    procedure_registry: Path,
) -> None:
    lock, lock_sha256 = _load_current_lock(compatibility_lock)
    procedures, registry_sha256 = _load_current_procedures(procedure_registry, lock=lock)
    if (
        lock_sha256 != prepared.compatibility_lock_sha256
        or registry_sha256 != prepared.procedure_registry_sha256
        or canonical_json_bytes(lock) != canonical_json_bytes(prepared.lock)
        or canonical_json_bytes(procedures) != canonical_json_bytes(prepared.procedures)
    ):
        raise FourRoleAcceptanceError("Acceptance evidence inputs changed before publication.")


def _validate_records(prepared: PreparedEvidence) -> None:
    audit = {
        "gates": {
            record.gate_id: {
                "evidence": {
                    "bundle_path": f"evidence/{record.gate_id}.json",
                    "sha256": record.sha256,
                }
            }
            for record in prepared.records
        }
    }
    try:
        for record in prepared.records:
            validate_acceptance_evidence_bytes(
                record.contents,
                lock=prepared.lock,
                audit=audit,
                procedures=prepared.procedures,
                gate_id=record.gate_id,
            )
    except (CompatibilityLockError, KeyError) as exc:
        raise FourRoleAcceptanceError("Acceptance evidence validation failed.") from exc


def _private_evidence_directory(path: Path) -> tuple[Path, int]:
    expanded = path.expanduser()
    try:
        before = expanded.lstat()
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise FourRoleAcceptanceError("Acceptance evidence directory is unavailable.") from exc
    if (
        stat.S_ISLNK(before.st_mode)
        or not stat.S_ISDIR(before.st_mode)
        or resolved != expanded.absolute()
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o700
    ):
        raise FourRoleAcceptanceError("Acceptance evidence directory is not private.")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(resolved, flags)
        after = os.fstat(descriptor)
    except OSError as exc:
        if descriptor >= 0:
            os.close(descriptor)
        raise FourRoleAcceptanceError("Acceptance evidence directory is unavailable.") from exc
    if (
        (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
        or not stat.S_ISDIR(after.st_mode)
        or after.st_uid != os.getuid()
        or stat.S_IMODE(after.st_mode) != 0o700
    ):
        os.close(descriptor)
        raise FourRoleAcceptanceError("Acceptance evidence directory changed during validation.")
    return resolved, descriptor


def _require_absent_targets(
    directory_descriptor: int,
    records: tuple[GateEvidence, ...],
) -> None:
    for record in records:
        try:
            os.stat(
                _target_name(record.gate_id),
                dir_fd=directory_descriptor,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise FourRoleAcceptanceError("Acceptance evidence target is unavailable.") from exc
        raise FourRoleAcceptanceError("Acceptance evidence target already exists.")


def _stage_record(
    directory_descriptor: int,
    record: GateEvidence,
    *,
    name: str,
) -> _StagedEvidence:
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(name, flags, 0o600, dir_fd=directory_descriptor)
        os.fchmod(descriptor, 0o600)
        view = memoryview(record.contents)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("short acceptance evidence write")
            view = view[written:]
        os.fsync(descriptor)
        status = os.fstat(descriptor)
        stage = _StagedEvidence(name, descriptor, (status.st_dev, status.st_ino))
        _require_stage_current(directory_descriptor, stage, record)
        return stage
    except FourRoleAcceptanceError:
        if descriptor >= 0:
            status = os.fstat(descriptor)
            _unlink_owned_name(
                directory_descriptor,
                name=name,
                identity=(status.st_dev, status.st_ino),
            )
            os.close(descriptor)
        raise
    except OSError as exc:
        if descriptor >= 0:
            status = os.fstat(descriptor)
            _unlink_owned_name(
                directory_descriptor,
                name=name,
                identity=(status.st_dev, status.st_ino),
            )
            os.close(descriptor)
        raise FourRoleAcceptanceError("Acceptance evidence staging failed closed.") from exc


def _require_stage_current(
    directory_descriptor: int,
    stage: _StagedEvidence,
    record: GateEvidence,
) -> None:
    try:
        descriptor_before = os.fstat(stage.descriptor)
        named = os.stat(
            stage.name,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        contents = os.pread(stage.descriptor, len(record.contents) + 1, 0)
        descriptor_after = os.fstat(stage.descriptor)
    except OSError as exc:
        raise FourRoleAcceptanceError("Acceptance evidence stage changed.") from exc
    if (
        _status_snapshot(descriptor_before) != _status_snapshot(descriptor_after)
        or (descriptor_before.st_dev, descriptor_before.st_ino) != stage.identity
        or (named.st_dev, named.st_ino) != stage.identity
        or not stat.S_ISREG(descriptor_before.st_mode)
        or stat.S_IMODE(descriptor_before.st_mode) != 0o600
        or descriptor_before.st_nlink != 1
        or descriptor_before.st_size != len(record.contents)
        or contents != record.contents
    ):
        raise FourRoleAcceptanceError("Acceptance evidence stage changed.")


def _require_published_record(
    directory_descriptor: int,
    *,
    stage: _StagedEvidence,
    record: GateEvidence,
    expected_links: int,
) -> None:
    name = _target_name(record.gate_id)
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(name, flags, dir_fd=directory_descriptor)
        before = os.fstat(descriptor)
        contents = os.pread(descriptor, len(record.contents) + 1, 0)
        after = os.fstat(descriptor)
    except OSError as exc:
        raise FourRoleAcceptanceError("Published acceptance evidence changed.") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if (
        _status_snapshot(before) != _status_snapshot(after)
        or (before.st_dev, before.st_ino) != stage.identity
        or not stat.S_ISREG(before.st_mode)
        or stat.S_IMODE(before.st_mode) != 0o600
        or before.st_nlink != expected_links
        or before.st_size != len(record.contents)
        or contents != record.contents
    ):
        raise FourRoleAcceptanceError("Published acceptance evidence changed.")


def _validate_published_records(
    directory_descriptor: int,
    *,
    prepared: PreparedEvidence,
    stages: Mapping[str, _StagedEvidence],
    expected_links: int,
) -> None:
    for record in prepared.records:
        _require_published_record(
            directory_descriptor,
            stage=stages[record.gate_id],
            record=record,
            expected_links=expected_links,
        )
    _validate_records(prepared)


def _rollback_owned_publications(
    *,
    stages: Mapping[str, _StagedEvidence],
    linked: list[str],
    directory_descriptor: int,
) -> None:
    for gate_id in reversed(linked):
        _unlink_owned_name(
            directory_descriptor,
            name=_target_name(gate_id),
            identity=stages[gate_id].identity,
        )
    for stage in stages.values():
        _unlink_owned_name(
            directory_descriptor,
            name=stage.name,
            identity=stage.identity,
        )
    with suppress(OSError):
        os.fsync(directory_descriptor)


def _unlink_owned_name(
    directory_descriptor: int,
    *,
    name: str,
    identity: tuple[int, int],
) -> None:
    try:
        status = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
        if (status.st_dev, status.st_ino) == identity:
            os.unlink(name, dir_fd=directory_descriptor)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _require_directory_current(root: Path, directory_descriptor: int) -> None:
    try:
        named = root.lstat()
        opened = os.fstat(directory_descriptor)
    except OSError as exc:
        raise FourRoleAcceptanceError("Acceptance evidence directory changed.") from exc
    if (
        (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino)
        or not stat.S_ISDIR(named.st_mode)
        or named.st_uid != os.getuid()
        or stat.S_IMODE(named.st_mode) != 0o700
    ):
        raise FourRoleAcceptanceError("Acceptance evidence directory changed.")


def _target_name(gate_id: str) -> str:
    return f"{gate_id}.json"


def _status_snapshot(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
    )


def _procedure(procedures: Mapping[str, object], gate_id: str) -> Mapping[str, object]:
    values = required_mapping(procedures.get("procedures"), "acceptance procedures")
    return required_mapping(values.get(gate_id), f"{gate_id} procedure")


def _nested(values: Mapping[str, object], key: str, field_name: str) -> object:
    return required_mapping(values.get(key), key)[field_name]


def _digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


__all__ = [
    "DERIVED_GATE_IDS",
    "FOUR_ROLE_GATE_IDS",
    "PUBLISHED_GATE_IDS",
    "GateEvidence",
    "PreparedEvidence",
    "prepare_four_role_evidence",
    "publish_four_role_evidence",
]
