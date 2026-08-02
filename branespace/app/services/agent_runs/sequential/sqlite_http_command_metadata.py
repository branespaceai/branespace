"""Production SQLite metadata adapters for ADR-123 HTTP commands."""

from __future__ import annotations

import hmac
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightResult,
    SequentialHttpCancellationDurablePreflightState,
    SequentialHttpStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.agent_runs.sequential.http_command_metadata import (
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
    SequentialInspectionSnapshot,
)
from branespace.app.services.agent_runs.sequential.sqlite_inspection import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
    sequential_inspection_snapshot_from_sqlite_rows,
    validate_sequential_inspection_move_chunk,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agent_run_delegations.http_metadata import (
    SQLITE_SEQUENTIAL_HTTP_METADATA_PAGE_LIMIT,
    SQLiteSequentialHttpMetadataReader,
    SQLiteSequentialHttpStartMetadataRows,
)
from branespace.data_layer.sqlite.agent_run_delegations.inspection import (
    SQLiteSequentialInspectionReadError,
    SQLiteSequentialInspectionRows,
    SQLiteSequentialInspectionStructuralError,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegationState,
)

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_TERMINAL_CLASSIFICATIONS = frozenset({"completed", "failed", "cancelled"})


class SQLiteSequentialHttpDurableMetadataAdapter:
    """Classify command and cancellation-preflight metadata without live ports."""

    __slots__ = ("_reader", "_timestamp_now")

    def __init__(
        self,
        *,
        app_home: Path,
        timestamp_now: Callable[[], str] | None = None,
    ) -> None:
        if not isinstance(app_home, Path):
            raise TypeError("app_home must be a path.")
        clock = _current_utc_timestamp if timestamp_now is None else timestamp_now
        if not callable(clock):
            raise TypeError("timestamp_now must be callable.")
        home = resolve_home(app_home)
        self._reader = SQLiteSequentialHttpMetadataReader(
            database_path(home),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        )
        self._timestamp_now = clock

    def preflight_start(
        self,
        command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> SequentialHttpStartIdempotencyInput:
        """Authenticate one packet against any durable challenge state."""

        if type(command) is not SequentialHttpStartCommand:
            raise TypeError("HTTP start command must be exact.")
        command.__post_init__()
        packet = command.challenge_packet
        token = packet.challenge_token.to_transport_value()
        collision = type(idempotency_key) is str and hmac.compare_digest(
            idempotency_key.encode("utf-8"),
            token.encode("ascii"),
        )
        if collision:
            raise ValueError("HTTP start idempotency material collides.")
        validate_sequential_http_idempotency_key(idempotency_key)
        try:
            challenge = self._reader.read_challenge(challenge_id=packet.challenge_id)
            if challenge is None:
                raise RuntimeError("HTTP start challenge is unavailable.")
            if (
                challenge.payload["command_origin"] != "local.http"
                or type(verified_authority_scope) is not str
                or not hmac.compare_digest(
                    verified_authority_scope.encode("utf-8"),
                    challenge.payload["authority_scope"].encode("utf-8"),
                )
            ):
                raise ValueError("HTTP start authority scope is unavailable.")
            prepare_result = _reconstruct_prepare_result(
                challenge=challenge,
                command=command,
            )
            validate_sequential_run_challenge_prepare_result(
                challenge,
                prepare_result=prepare_result,
            )
            plan = prepare_result.plan.payload
            return SequentialHttpStartIdempotencyInput(
                {
                    "command_origin": "local.http",
                    "authority_scope": verified_authority_scope,
                    "challenge_id": challenge.challenge_id,
                    "invocation_id": plan["invocation_id"],
                    "execution_profile": plan["execution_profile"],
                    "binding_digest": plan["agent_binding_digest"],
                    "plan_commitment": challenge.payload["plan_commitment"],
                }
            )
        except SQLiteSequentialInspectionReadError, SQLiteSequentialInspectionStructuralError:
            raise RuntimeError("HTTP start challenge is unavailable.") from None

    def classify_start(
        self,
        *,
        value: SequentialHttpStartIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpDurableMetadataEvidence:
        exact = _exact_start_input(value)
        exact_purpose = _exact_purpose(purpose)
        try:
            rows = self._reader.read_start(
                challenge_id=exact.challenge_id,
                move_chunk_validator=validate_sequential_inspection_move_chunk,
            )
            return self._classify_start_rows(
                rows,
                value=exact,
                purpose=exact_purpose,
            )
        except SQLiteSequentialInspectionReadError, SQLiteSequentialInspectionStructuralError:
            return _start_absent(
                value=exact,
                purpose=exact_purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )
        except Exception:
            return _start_absent(
                value=exact,
                purpose=exact_purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )

    def classify_cancellation(
        self,
        *,
        value: SequentialHttpCancelIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpDurableMetadataEvidence:
        exact = _exact_cancel_input(value)
        exact_purpose = _exact_purpose(purpose)
        try:
            rows = self._reader.read_cancellation(
                job_id=exact.job_id,
                move_chunk_validator=validate_sequential_inspection_move_chunk,
            )
            classified = _classified_lifecycle(rows)
            if classified is None or not _cancellation_correlates(
                classified,
                rows=rows,
                value=exact,
            ):
                return _cancellation_absent(
                    purpose=exact_purpose,
                    state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
                )
            return _cancellation_lifecycle_evidence(
                classified,
                rows=rows,
                value=exact,
                purpose=exact_purpose,
            )
        except SQLiteSequentialInspectionReadError, SQLiteSequentialInspectionStructuralError:
            return _cancellation_absent(
                purpose=exact_purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )
        except Exception:
            return _cancellation_absent(
                purpose=exact_purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )

    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancellationDurablePreflightResult:
        if type(command) is not SequentialHttpCancellationCommand:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        try:
            rows = self._reader.read_cancellation(
                job_id=command.job_id,
                move_chunk_validator=validate_sequential_inspection_move_chunk,
            )
            classified = _classified_lifecycle(rows)
            value = _cancellation_input_from_rows(
                command=command,
                verified_authority_scope=verified_authority_scope,
                rows=rows,
                classified=classified,
            )
            if classified is None or value is None:
                return _unavailable_preflight()
            if _is_live_owner_candidate(classified, rows=rows):
                state = SequentialHttpCancellationDurablePreflightState.LIVE_OWNER
            elif classified.classification in _TERMINAL_CLASSIFICATIONS:
                state = SequentialHttpCancellationDurablePreflightState.ALREADY_TERMINAL
            elif classified.classification == "outcome_unknown":
                state = SequentialHttpCancellationDurablePreflightState.OUTCOME_UNKNOWN
            else:
                return _unavailable_preflight()
            return SequentialHttpCancellationDurablePreflightResult(
                state=state,
                idempotency_input=value,
            )
        except SQLiteSequentialInspectionReadError, SQLiteSequentialInspectionStructuralError:
            return _unavailable_preflight()
        except Exception:
            return _unavailable_preflight()

    def _classify_start_rows(
        self,
        rows: SQLiteSequentialHttpStartMetadataRows,
        *,
        value: SequentialHttpStartIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpDurableMetadataEvidence:
        challenge = rows.challenge
        if challenge is None or not _start_challenge_correlates(challenge, value=value):
            return _start_absent(
                value=value,
                purpose=purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )
        if challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED:
            if rows.inspection is not None or rows.correlated_job_ids:
                state = SequentialHttpDurableMetadataState.READ_UNAVAILABLE
            elif challenge.state is SequentialRunSupervisedChallengeState.EXPIRED or _timestamp(
                challenge.payload["expires_at"]
            ) <= _timestamp(self._timestamp_now()):
                state = SequentialHttpDurableMetadataState.CHALLENGE_EXPIRED
            else:
                state = SequentialHttpDurableMetadataState.PROVEN_NO_LIFECYCLE
            return _start_absent(value=value, purpose=purpose, state=state)
        classified = _classified_lifecycle(rows.inspection)
        if classified is None or not _start_lifecycle_correlates(
            challenge,
            rows=rows,
            classified=classified,
            value=value,
        ):
            return _start_absent(
                value=value,
                purpose=purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )
        return _start_lifecycle_evidence(
            classified,
            challenge=challenge,
            purpose=purpose,
        )

    def __repr__(self) -> str:
        return "<SQLiteSequentialHttpDurableMetadataAdapter content-free>"


class _SingleSnapshotReader:
    __slots__ = ("_snapshot", "_used")

    def __init__(self, snapshot: SequentialInspectionSnapshot) -> None:
        self._snapshot = snapshot
        self._used = False

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot:
        if self._used:
            raise RuntimeError("sequential metadata snapshot was already consumed.")
        self._used = True
        return self._snapshot


def _reconstruct_prepare_result(
    *,
    challenge: SequentialRunSupervisedChallenge,
    command: SequentialHttpStartCommand,
) -> SequentialRunPrepareResult:
    durable = challenge.payload
    packet = command.challenge_packet
    request = packet.prepare_request.payload
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": durable["execution_profile"],
            "challenge_id": durable["challenge_id"],
            "invocation_id": durable["invocation_id"],
            "host_generation_id": durable["host_generation_id"],
            "command_name": durable["command_name"],
            "command_origin": durable["command_origin"],
            "actor_id": durable["actor_id"],
            "authority_scope": durable["authority_scope"],
            "presenter_id": durable["presenter_id"],
            "approval_method": durable["approval_method"],
            "warning_id": durable["warning_id"],
            "presenter_nonce": durable["presenter_nonce"],
            "presenter_session_id": durable["presenter_session_id"],
            "agent_worker_trust_class": SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
            "agent_worker_containment": SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
            "agent_provider_id": durable["agent_provider_id"],
            "agent_provider_plugin_id": durable["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": durable["agent_runtime_artifact_revision"],
            "model_provider_id": durable["model_provider_id"],
            "model_provider_plugin_id": durable["model_provider_plugin_id"],
            "model_id": durable["model_id"],
            "model_provider_class": durable["model_provider_class"],
            "model_data_egress_class": durable["model_data_egress_class"],
            "memory_mode": durable["memory_mode"],
            "memory_plugin_id": durable["memory_plugin_id"],
            "memory_recall_provider_id": durable["memory_recall_provider_id"],
            "memory_observe_provider_id": durable["memory_observe_provider_id"],
            "memory_scope_id": durable["memory_scope_id"],
            "resource_reference": durable["resource_reference"],
            "resource_descriptor_digest": durable["resource_descriptor_digest"],
            "principal_class": durable["principal_class"],
            "computer_cwd": request["computer_cwd"],
            "computer_predicates": request["computer_predicates"],
            "computer_allowance": durable["computer_allowance"],
            "delegation_lifetime_seconds": durable["delegation_lifetime_seconds"],
            "concurrency": durable["concurrency"],
            "agent_binding_digest": durable["agent_binding_digest"],
            "computer_binding_digest": durable["computer_binding_digest"],
            "policy_digest": durable["policy_digest"],
            "limits_digest": durable["limits_digest"],
            "computer_output_flow_id": durable["computer_output_flow_id"],
            "issued_at": durable["issued_at"],
            "challenge_expires_at": durable["expires_at"],
            "request_schema_id": durable["request_schema_id"],
            "request": request["request"],
        }
    )
    return SequentialRunPrepareResult(
        challenge_packet=packet,
        plan=plan,
        plan_commitment=durable["plan_commitment"],
        fingerprint=durable["fingerprint"],
    )


def _classified_lifecycle(
    rows: SQLiteSequentialInspectionRows | None,
) -> SequentialAgentRunInspection | None:
    if rows is None:
        return None
    snapshot = sequential_inspection_snapshot_from_sqlite_rows(rows)
    result = SequentialAgentRunInspector(_SingleSnapshotReader(snapshot)).inspect(
        job_id=rows.job.id,
        after_sequence=0,
        page_limit=SQLITE_SEQUENTIAL_HTTP_METADATA_PAGE_LIMIT,
    )
    if result.classification in {"invalid", "unavailable"} or result.record is None:
        return None
    return result


def _is_live_owner_candidate(
    classified: SequentialAgentRunInspection,
    *,
    rows: SQLiteSequentialInspectionRows,
) -> bool:
    """Return only a structural candidate; the custody manager proves its lane."""

    return (
        rows.job.state.value == "running"
        and rows.run.state.value == "running"
        and rows.delegation.state is not SequentialRunDelegationState.QUARANTINED
        and classified.classification == "outcome_unknown"
        and classified.reason_code
        in {
            "computer_effect_outcome_unknown",
            "role_effect_outcome_unknown",
            "worker_custody_unproven",
        }
    )


def _start_challenge_correlates(
    challenge: SequentialRunSupervisedChallenge,
    *,
    value: SequentialHttpStartIdempotencyInput,
) -> bool:
    payload = challenge.payload
    return (
        challenge.challenge_id == value.challenge_id
        and payload["invocation_id"] == value.invocation_id
        and payload["command_origin"] == value.payload["command_origin"] == "local.http"
        and payload["authority_scope"] == value.authority_scope
        and payload["execution_profile"] == value.execution_profile
        and payload["agent_binding_digest"] == value.binding_digest
        and payload["plan_commitment"] == value.plan_commitment
    )


def _start_lifecycle_correlates(
    challenge: SequentialRunSupervisedChallenge,
    *,
    rows: SQLiteSequentialHttpStartMetadataRows,
    classified: SequentialAgentRunInspection,
    value: SequentialHttpStartIdempotencyInput,
) -> bool:
    inspection = rows.inspection
    record = classified.record
    if inspection is None or record is None:
        return False
    payload = challenge.payload
    scope = inspection.delegation.scope.payload
    common = (
        "challenge_id",
        "invocation_id",
        "actor_id",
        "command_origin",
        "authority_scope",
        "execution_profile",
        "agent_binding_digest",
        "computer_binding_digest",
        "physical_resource_lock_id",
        "policy_digest",
        "limits_digest",
        "predicate_count",
        "plan_commitment",
        "computer_output_flow_id",
        "concurrency",
        "issued_at",
        "approved_at",
        "consumed_at",
    )
    return (
        rows.correlated_job_ids == (payload["job_id"],)
        and all(payload[field] == scope[field] for field in common)
        and payload["computer_allowance"] == scope["allowance_total"]
        and payload["job_id"] == record["job_id"] == inspection.job.id
        and payload["run_id"] == record["run_id"] == inspection.run.id
        and payload["delegation_id"]
        == record["delegation_id"]
        == inspection.delegation.delegation_id
        and record["invocation_id"] == value.invocation_id
        and scope["agent_binding_digest"] == value.binding_digest
        and scope["plan_commitment"] == value.plan_commitment
    )


def _cancellation_correlates(
    classified: SequentialAgentRunInspection,
    *,
    rows: SQLiteSequentialInspectionRows | None,
    value: SequentialHttpCancelIdempotencyInput,
) -> bool:
    if rows is None or classified.record is None:
        return False
    scope = rows.delegation.scope.payload
    return (
        classified.record["job_id"] == value.job_id == rows.job.id
        and classified.record["run_id"] == value.run_id == rows.run.id
        and classified.record["delegation_id"]
        == value.delegation_id
        == rows.delegation.delegation_id
        and scope["job_id"] == value.job_id
        and scope["run_id"] == value.run_id
        and scope["delegation_id"] == value.delegation_id
        and scope["command_origin"] == value.payload["command_origin"] == "local.http"
        and scope["authority_scope"] == value.authority_scope
    )


def _cancellation_input_from_rows(
    *,
    command: SequentialHttpCancellationCommand,
    verified_authority_scope: str,
    rows: SQLiteSequentialInspectionRows | None,
    classified: SequentialAgentRunInspection | None,
) -> SequentialHttpCancelIdempotencyInput | None:
    if rows is None or classified is None or classified.record is None:
        return None
    scope = rows.delegation.scope.payload
    if (
        classified.record["job_id"] != command.job_id
        or classified.record["run_id"] != command.run_id
        or rows.job.id != command.job_id
        or rows.run.id != command.run_id
        or scope["job_id"] != command.job_id
        or scope["run_id"] != command.run_id
        or scope["delegation_id"] != rows.delegation.delegation_id
        or scope["command_origin"] != "local.http"
        or scope["authority_scope"] != verified_authority_scope
    ):
        return None
    try:
        return SequentialHttpCancelIdempotencyInput(
            {
                "command_origin": "local.http",
                "authority_scope": verified_authority_scope,
                "job_id": command.job_id,
                "run_id": command.run_id,
                "delegation_id": rows.delegation.delegation_id,
                "expected_delegation_revision": command.expected_delegation_revision,
            }
        )
    except TypeError, ValueError:
        return None


def _start_lifecycle_evidence(
    classified: SequentialAgentRunInspection,
    *,
    challenge: SequentialRunSupervisedChallenge,
    purpose: SequentialHttpMetadataReadPurpose,
) -> SequentialHttpDurableMetadataEvidence:
    record = _record(classified)
    state = _lifecycle_state(classified)
    return _lifecycle_evidence(
        namespace=AgentRunSequentialCommandNamespace.START,
        purpose=purpose,
        state=state,
        challenge_id=challenge.challenge_id,
        record=record,
    )


def _cancellation_lifecycle_evidence(
    classified: SequentialAgentRunInspection,
    *,
    rows: SQLiteSequentialInspectionRows,
    value: SequentialHttpCancelIdempotencyInput,
    purpose: SequentialHttpMetadataReadPurpose,
) -> SequentialHttpDurableMetadataEvidence:
    record = _record(classified)
    state = _cancellation_lifecycle_state(
        classified,
        rows=rows,
        value=value,
    )
    return _lifecycle_evidence(
        namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
        purpose=purpose,
        state=state,
        challenge_id=None,
        record=record,
    )


def _cancellation_lifecycle_state(
    classified: SequentialAgentRunInspection,
    *,
    rows: SQLiteSequentialInspectionRows,
    value: SequentialHttpCancelIdempotencyInput,
) -> SequentialHttpDurableMetadataState:
    if classified.classification in _TERMINAL_CLASSIFICATIONS:
        return _lifecycle_state(classified)
    running_root = rows.job.state.value == "running" and rows.run.state.value == "running"
    if running_root and rows.delegation.state is SequentialRunDelegationState.REVOKED:
        return SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS
    if (
        running_root
        and rows.delegation.state
        in {
            SequentialRunDelegationState.ACTIVE,
            SequentialRunDelegationState.EXHAUSTED,
            SequentialRunDelegationState.EXPIRED,
        }
        and rows.delegation.revision != value.expected_delegation_revision
    ):
        return SequentialHttpDurableMetadataState.REVISION_CONFLICT
    return _lifecycle_state(classified)


def _lifecycle_state(
    classified: SequentialAgentRunInspection,
) -> SequentialHttpDurableMetadataState:
    try:
        return {
            "running": SequentialHttpDurableMetadataState.RUNNING,
            "completed": SequentialHttpDurableMetadataState.COMPLETED,
            "failed": SequentialHttpDurableMetadataState.FAILED,
            "cancelled": SequentialHttpDurableMetadataState.CANCELLED,
            "outcome_unknown": SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN,
        }[classified.classification]
    except KeyError:
        raise ValueError("sequential lifecycle classification is unsupported.") from None


def _lifecycle_evidence(
    *,
    namespace: AgentRunSequentialCommandNamespace,
    purpose: SequentialHttpMetadataReadPurpose,
    state: SequentialHttpDurableMetadataState,
    challenge_id: str | None,
    record: Mapping[str, Any],
) -> SequentialHttpDurableMetadataEvidence:
    return SequentialHttpDurableMetadataEvidence(
        namespace=namespace,
        purpose=purpose,
        state=state,
        challenge_id=challenge_id,
        invocation_id=record["invocation_id"],
        job_id=record["job_id"],
        run_id=record["run_id"],
        delegation_id=record["delegation_id"],
        resource_quarantined=record["resource_quarantined"],
        observation_lane_state=AgentRunSequentialObservationLaneState(
            record["observation_lane_state"]
        ),
    )


def _record(classified: SequentialAgentRunInspection) -> Mapping[str, Any]:
    if classified.record is None:
        raise ValueError("sequential lifecycle record is unavailable.")
    return classified.record


def _start_absent(
    *,
    value: SequentialHttpStartIdempotencyInput,
    purpose: SequentialHttpMetadataReadPurpose,
    state: SequentialHttpDurableMetadataState,
) -> SequentialHttpDurableMetadataEvidence:
    return SequentialHttpDurableMetadataEvidence(
        namespace=AgentRunSequentialCommandNamespace.START,
        purpose=purpose,
        state=state,
        challenge_id=value.challenge_id,
        invocation_id=value.invocation_id,
        job_id=None,
        run_id=None,
        delegation_id=None,
        resource_quarantined=False,
        observation_lane_state=None,
    )


def _cancellation_absent(
    *,
    purpose: SequentialHttpMetadataReadPurpose,
    state: SequentialHttpDurableMetadataState,
) -> SequentialHttpDurableMetadataEvidence:
    return SequentialHttpDurableMetadataEvidence(
        namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
        purpose=purpose,
        state=state,
        challenge_id=None,
        invocation_id=None,
        job_id=None,
        run_id=None,
        delegation_id=None,
        resource_quarantined=False,
        observation_lane_state=None,
    )


def _unavailable_preflight() -> SequentialHttpCancellationDurablePreflightResult:
    return SequentialHttpCancellationDurablePreflightResult(
        state=SequentialHttpCancellationDurablePreflightState.UNAVAILABLE,
    )


def _exact_start_input(
    value: SequentialHttpStartIdempotencyInput,
) -> SequentialHttpStartIdempotencyInput:
    if type(value) is not SequentialHttpStartIdempotencyInput:
        raise TypeError("HTTP start idempotency input must be exact.")
    exact = SequentialHttpStartIdempotencyInput(value.payload)
    if exact != value:
        raise ValueError("HTTP start idempotency input drifted.")
    return exact


def _exact_cancel_input(
    value: SequentialHttpCancelIdempotencyInput,
) -> SequentialHttpCancelIdempotencyInput:
    if type(value) is not SequentialHttpCancelIdempotencyInput:
        raise TypeError("HTTP cancellation idempotency input must be exact.")
    exact = SequentialHttpCancelIdempotencyInput(value.payload)
    if exact != value:
        raise ValueError("HTTP cancellation idempotency input drifted.")
    return exact


def _exact_purpose(value: SequentialHttpMetadataReadPurpose) -> SequentialHttpMetadataReadPurpose:
    if type(value) is not SequentialHttpMetadataReadPurpose:
        raise TypeError("HTTP metadata read purpose must be exact.")
    return value


def _timestamp(value: str) -> datetime:
    if type(value) is not str:
        raise ValueError("HTTP metadata timestamp is unavailable.")
    parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        raise ValueError("HTTP metadata timestamp is unavailable.")
    return parsed


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime(_CANONICAL_TIMESTAMP_FORMAT)


__all__ = ("SQLiteSequentialHttpDurableMetadataAdapter",)
