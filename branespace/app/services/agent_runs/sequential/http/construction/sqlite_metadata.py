"""SQLite preflight and metadata-only classification for selected-v2 HTTP starts."""

from __future__ import annotations

import hmac
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import Enum, auto
from pathlib import Path
from typing import Any

from branespace.app.services.agent_runs.sequential.http.challenge.contracts import (
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agent_runs.sequential.http.commands.idempotency import (
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.agent_runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agent_runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
    SequentialInspectionSnapshot,
)
from branespace.app.services.agent_runs.sequential.inspection.sqlite import (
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
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    revalidate_sequential_run_response_construction_supervised_challenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SequentialRunSupervisedChallengeState,
)

from .metadata import (
    SequentialHttpResponseConstructionMetadataEvidence,
)

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class _PreflightFailure(Enum):
    COMMAND_INEXACT = auto()
    INVALID = auto()
    IDEMPOTENCY_COLLISION = auto()
    AUTHORITY_UNAVAILABLE = auto()
    CHALLENGE_UNAVAILABLE = auto()


class _ClassificationFailure(Enum):
    INPUT_INEXACT = auto()
    INPUT_INVALID = auto()
    PURPOSE_INEXACT = auto()


class SQLiteSequentialHttpResponseConstructionMetadataAdapter:
    """Authenticate and classify selected-v2 starts from one SQLite snapshot."""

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
        self._reader = SQLiteSequentialHttpMetadataReader(
            database_path(resolve_home(app_home)),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        )
        self._timestamp_now = clock

    def preflight_construction_start(
        self,
        command: SequentialHttpResponseConstructionStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> SequentialHttpConstructionStartIdempotencyInput:
        """Authenticate the v2 packet against durable challenge metadata."""

        attempt: SequentialHttpConstructionStartIdempotencyInput | _PreflightFailure | None = None
        try:
            attempt = _preflight_construction_start_attempt(
                reader=self._reader,
                command=command,
                verified_authority_scope=verified_authority_scope,
                idempotency_key=idempotency_key,
            )
        except Exception:
            attempt = _PreflightFailure.CHALLENGE_UNAVAILABLE
        del command, verified_authority_scope, idempotency_key
        if type(attempt) is SequentialHttpConstructionStartIdempotencyInput:
            return attempt
        if attempt is _PreflightFailure.COMMAND_INEXACT:
            del attempt
            raise TypeError("HTTP response-construction start command must be exact.") from None
        if attempt is _PreflightFailure.IDEMPOTENCY_COLLISION:
            del attempt
            raise ValueError("HTTP construction idempotency material collides.") from None
        if attempt is _PreflightFailure.AUTHORITY_UNAVAILABLE:
            del attempt
            raise ValueError("HTTP construction authority scope is unavailable.") from None
        if attempt is _PreflightFailure.INVALID:
            del attempt
            raise ValueError("HTTP response-construction start is invalid.") from None
        del attempt
        raise RuntimeError("HTTP construction challenge is unavailable.") from None

    def classify_construction_start(
        self,
        *,
        value: SequentialHttpConstructionStartIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpResponseConstructionMetadataEvidence:
        attempt: (
            tuple[
                SequentialHttpConstructionStartIdempotencyInput,
                SequentialHttpMetadataReadPurpose,
            ]
            | _ClassificationFailure
            | None
        ) = None
        try:
            attempt = _classification_inputs_attempt(value=value, purpose=purpose)
        except Exception:
            attempt = _ClassificationFailure.INPUT_INVALID
        del value, purpose
        if attempt is _ClassificationFailure.INPUT_INEXACT:
            del attempt
            raise TypeError("HTTP construction start input must be exact.") from None
        if attempt is _ClassificationFailure.PURPOSE_INEXACT:
            del attempt
            raise TypeError("HTTP metadata read purpose must be exact.") from None
        if attempt is _ClassificationFailure.INPUT_INVALID:
            del attempt
            raise ValueError("HTTP construction start input is invalid.") from None
        exact, exact_purpose = attempt
        del attempt
        result: SequentialHttpResponseConstructionMetadataEvidence | None = None
        rows: SQLiteSequentialHttpStartMetadataRows | None = None
        try:
            rows = self._reader.read_start(
                challenge_id=exact.challenge_id,
                move_chunk_validator=validate_sequential_inspection_move_chunk,
            )
            result = self._classify_rows(rows, value=exact, purpose=exact_purpose)
        except SQLiteSequentialInspectionReadError, SQLiteSequentialInspectionStructuralError:
            result = None
        except Exception:
            result = None
        rows = None
        if type(result) is not SequentialHttpResponseConstructionMetadataEvidence:
            try:
                result = _absent(
                    value=exact,
                    purpose=exact_purpose,
                    state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
                )
            except Exception:
                result = None
        del exact, exact_purpose, rows
        if result is None:
            raise RuntimeError("HTTP construction metadata is unavailable.") from None
        return result

    def _classify_rows(
        self,
        rows: SQLiteSequentialHttpStartMetadataRows,
        *,
        value: SequentialHttpConstructionStartIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpResponseConstructionMetadataEvidence:
        raw = rows.challenge
        if type(raw) is not SequentialRunResponseConstructionSupervisedChallenge:
            return _absent(
                value=value,
                purpose=purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )
        challenge = revalidate_sequential_run_response_construction_supervised_challenge(raw)
        if not _challenge_correlates(challenge, value=value):
            return _absent(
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
            return _absent(value=value, purpose=purpose, state=state)
        classified = _classified_lifecycle(rows.inspection)
        if classified is None or not _lifecycle_correlates(
            challenge,
            rows=rows,
            classified=classified,
            value=value,
        ):
            return _absent(
                value=value,
                purpose=purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )
        lifecycle_state = _lifecycle_state(classified)
        if lifecycle_state is None:
            return _absent(
                value=value,
                purpose=purpose,
                state=SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
            )
        record = _record(classified)
        return SequentialHttpResponseConstructionMetadataEvidence(
            purpose=purpose,
            state=lifecycle_state,
            challenge_id=challenge.challenge_id,
            invocation_id=record["invocation_id"],
            job_id=record["job_id"],
            run_id=record["run_id"],
            delegation_id=record["delegation_id"],
            resource_quarantined=record["resource_quarantined"],
            observation_lane_state=AgentRunSequentialObservationLaneState(
                record["observation_lane_state"]
            ),
        )

    def __repr__(self) -> str:
        return "<SQLiteSequentialHttpResponseConstructionMetadataAdapter content-free>"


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
        del job_id, after_sequence, page_limit
        if self._used:
            raise RuntimeError("sequential metadata snapshot was already consumed.")
        self._used = True
        return self._snapshot


def _preflight_construction_start_attempt(
    *,
    reader: SQLiteSequentialHttpMetadataReader,
    command: object,
    verified_authority_scope: object,
    idempotency_key: object,
) -> SequentialHttpConstructionStartIdempotencyInput | _PreflightFailure:
    if type(command) is not SequentialHttpResponseConstructionStartCommand:
        return _PreflightFailure.COMMAND_INEXACT
    try:
        command.__post_init__()
        packet = command.challenge_packet
        token = packet.challenge_token.to_transport_value()
    except Exception:
        return _PreflightFailure.INVALID
    if type(idempotency_key) is str and hmac.compare_digest(
        idempotency_key.encode("utf-8"),
        token.encode("ascii"),
    ):
        return _PreflightFailure.IDEMPOTENCY_COLLISION
    try:
        validate_sequential_http_idempotency_key(idempotency_key)
    except TypeError, ValueError:
        return _PreflightFailure.INVALID
    try:
        raw = reader.read_challenge(challenge_id=packet.challenge_id)
    except SQLiteSequentialInspectionReadError, SQLiteSequentialInspectionStructuralError:
        return _PreflightFailure.CHALLENGE_UNAVAILABLE
    except Exception:
        return _PreflightFailure.CHALLENGE_UNAVAILABLE
    if type(raw) is not SequentialRunResponseConstructionSupervisedChallenge:
        return _PreflightFailure.CHALLENGE_UNAVAILABLE
    try:
        challenge = revalidate_sequential_run_response_construction_supervised_challenge(raw)
    except TypeError, ValueError:
        return _PreflightFailure.CHALLENGE_UNAVAILABLE
    durable = challenge.payload
    if (
        durable["command_origin"] != "local.http"
        or type(verified_authority_scope) is not str
        or not hmac.compare_digest(
            verified_authority_scope.encode("utf-8"),
            durable["authority_scope"].encode("utf-8"),
        )
    ):
        return _PreflightFailure.AUTHORITY_UNAVAILABLE
    try:
        prepare_result = _reconstruct_prepare_result(
            challenge=challenge,
            command=command,
        )
        validate_sequential_run_response_construction_challenge_prepare_result(
            challenge,
            prepare_result=prepare_result,
        )
        plan = prepare_result.plan.payload
        return SequentialHttpConstructionStartIdempotencyInput(
            {
                "command_origin": "local.http",
                "authority_scope": verified_authority_scope,
                "challenge_id": challenge.challenge_id,
                "invocation_id": plan["invocation_id"],
                "execution_profile": plan["execution_profile"],
                "binding_digest": plan["agent_binding_digest"],
                "plan_commitment": challenge.payload["plan_commitment"],
                "response_construction_display_digest": plan[
                    "response_construction_display_digest"
                ],
                "sink_adapter_id": plan["response_construction"]["sink_adapter_id"],
            }
        )
    except TypeError, ValueError:
        return _PreflightFailure.INVALID


def _reconstruct_prepare_result(
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    command: SequentialHttpResponseConstructionStartCommand,
) -> SequentialRunResponseConstructionPrepareResult:
    durable = challenge.payload
    packet = command.challenge_packet
    request = packet.prepare_request.payload
    plan = SequentialRunResponseConstructionDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 2,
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
            "response_construction": durable["response_construction"],
            "response_construction_display_digest": durable["response_construction_display_digest"],
        }
    )
    return SequentialRunResponseConstructionPrepareResult(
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


def _challenge_correlates(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    value: SequentialHttpConstructionStartIdempotencyInput,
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
        and payload["response_construction_display_digest"]
        == value.response_construction_display_digest
        and payload["response_construction"]["sink_adapter_id"]
        == value.sink_adapter_id
        == AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID
    )


def _lifecycle_correlates(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    rows: SQLiteSequentialHttpStartMetadataRows,
    classified: SequentialAgentRunInspection,
    value: SequentialHttpConstructionStartIdempotencyInput,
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
        and _challenge_correlates(challenge, value=value)
    )


def _lifecycle_state(
    classified: SequentialAgentRunInspection,
) -> SequentialHttpDurableMetadataState | None:
    return {
        "running": SequentialHttpDurableMetadataState.RUNNING,
        "completed": SequentialHttpDurableMetadataState.COMPLETED,
        "failed": SequentialHttpDurableMetadataState.FAILED,
        "cancelled": SequentialHttpDurableMetadataState.CANCELLED,
        "outcome_unknown": SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN,
    }.get(classified.classification)


def _record(classified: SequentialAgentRunInspection) -> Mapping[str, Any]:
    if classified.record is None:
        raise ValueError("sequential lifecycle record is unavailable.")
    return classified.record


def _absent(
    *,
    value: SequentialHttpConstructionStartIdempotencyInput,
    purpose: SequentialHttpMetadataReadPurpose,
    state: SequentialHttpDurableMetadataState,
) -> SequentialHttpResponseConstructionMetadataEvidence:
    return SequentialHttpResponseConstructionMetadataEvidence(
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


def _classification_inputs_attempt(
    *,
    value: object,
    purpose: object,
) -> (
    tuple[
        SequentialHttpConstructionStartIdempotencyInput,
        SequentialHttpMetadataReadPurpose,
    ]
    | _ClassificationFailure
):
    if type(value) is not SequentialHttpConstructionStartIdempotencyInput:
        return _ClassificationFailure.INPUT_INEXACT
    if type(purpose) is not SequentialHttpMetadataReadPurpose:
        return _ClassificationFailure.PURPOSE_INEXACT
    try:
        return _exact_input(value), purpose
    except Exception:
        return _ClassificationFailure.INPUT_INVALID


def _exact_input(
    value: SequentialHttpConstructionStartIdempotencyInput,
) -> SequentialHttpConstructionStartIdempotencyInput:
    candidate = value
    del value
    if type(candidate) is not SequentialHttpConstructionStartIdempotencyInput:
        del candidate
        raise TypeError("HTTP construction start input must be exact.") from None
    exact: SequentialHttpConstructionStartIdempotencyInput | None = None
    malformed = False
    coherent = False
    try:
        exact = SequentialHttpConstructionStartIdempotencyInput(candidate.payload)
        coherent = exact == candidate
    except Exception:
        malformed = True
    if malformed:
        del candidate, exact, coherent
        raise ValueError("HTTP construction start input is invalid.") from None
    if not coherent:
        del candidate, exact, coherent
        raise ValueError("HTTP construction start input drifted.") from None
    result = exact
    del candidate, exact, coherent
    return result


def _timestamp(value: str) -> datetime:
    if type(value) is not str:
        raise ValueError("HTTP construction metadata timestamp is unavailable.")
    parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        raise ValueError("HTTP construction metadata timestamp is unavailable.")
    return parsed


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime(_CANONICAL_TIMESTAMP_FORMAT)


__all__ = ("SQLiteSequentialHttpResponseConstructionMetadataAdapter",)
