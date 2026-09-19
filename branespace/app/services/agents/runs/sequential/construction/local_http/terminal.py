"""Status-only terminal publication for one selected-v2 local.http lane."""

from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime

from branespace.app.services.agents.runs.sequential.construction.production.command_projection import (
    SequentialResponseConstructionRequired,
    project_sequential_response_construction_pre_lifecycle_result,
)
from branespace.app.services.agents.runs.sequential.http.construction.handoff import (
    _prebuild_sequential_http_response_construction_result,
    _publish_sequential_http_response_construction_terminal_result,
    _SequentialHttpResponseConstructionPrebuiltResult,
)
from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
    _KNOWN_FAILURE_STATES,
)
from branespace.app.services.agents.runs.sequential.http.construction.release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _publish_sequential_http_response_construction_metadata_result,
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)

_UNAVAILABLE = "selected v2 local.http terminal publication is unavailable."


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _publish_local_http_known_terminal_result(
    *,
    result: AgentRunSequentialResponseConstructionCommandResult,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    now: str,
    identity: SequentialHttpConsumedRunIdentity | None = None,
    settlement: _TerminalSettlement | None = None,
) -> AgentRunSequentialResponseConstructionCommandResultState:
    """Build first, attempt one failed-row CAS, then publish only proven bytes."""

    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult | None = None
    terminal_proven = False
    published = False
    state = AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
    try:
        exact = revalidate_agent_run_sequential_response_construction_command_result(result)
        lifecycle_pair = identity is not None or settlement is not None
        if (
            exact.state not in _KNOWN_FAILURE_STATES
            or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
            or type(release_custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
            or type(producer) is not _SequentialHttpResponseConstructionLaneProducer
            or type(now) is not str
            or not now
            or lifecycle_pair != exact.lifecycle_present
            or lifecycle_pair
            and (
                type(identity) is not SequentialHttpConsumedRunIdentity
                or type(settlement) is not _TerminalSettlement
            )
        ):
            raise ValueError
        prebuilt = _prebuild_sequential_http_response_construction_result(
            command_input=command_input,
            result=exact,
        )
        evidence = release_custody.fail(failure_state=exact.state, now=now)
        terminal_proven = evidence.finalization_proven
        if not terminal_proven:
            raise RuntimeError
        if exact.lifecycle_present:
            settlement._publish_response_construction(exact, identity=identity)
        state = exact.state
        _publish_sequential_http_response_construction_terminal_result(
            prebuilt=prebuilt,
            evidence=evidence,
            release_custody=release_custody,
            producer=producer,
        )
        published = True
    except BaseException:
        pass
    with suppress(BaseException):
        if prebuilt is not None:
            prebuilt._revoke()
    if not published and not terminal_proven:
        unknown_failed = False
        try:
            state = _publish_local_http_outcome_unknown(
                command_input=command_input,
                producer=producer,
            )
        except BaseException:
            unknown_failed = True
        result = command_input = release_custody = identity = settlement = None  # type: ignore[assignment]
        producer = prebuilt = None  # type: ignore[assignment]
        if unknown_failed:
            raise RuntimeError(_UNAVAILABLE) from None
        return state
    result = command_input = release_custody = identity = settlement = None  # type: ignore[assignment]
    producer = prebuilt = None  # type: ignore[assignment]
    if published:
        return state
    # The durable terminal row is authoritative; delivery loss cannot reopen it.
    return AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN


def _publish_local_http_outcome_unknown(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    producer: _SequentialHttpResponseConstructionLaneProducer,
) -> AgentRunSequentialResponseConstructionCommandResultState:
    failed = False
    result: AgentRunSequentialResponseConstructionCommandResult | None = None
    try:
        result = project_sequential_response_construction_pre_lifecycle_result(
            state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        )
        _publish_sequential_http_response_construction_metadata_result(
            producer=producer,
            command_input=command_input,
            result=result,
        )
    except BaseException:
        failed = True
    producer = command_input = result = None  # type: ignore[assignment]
    if failed:
        raise RuntimeError(_UNAVAILABLE) from None
    return AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN


def _publish_local_http_session_terminal_outcome_unknown(
    *,
    result: AgentRunSequentialResponseConstructionCommandResult,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    producer: _SequentialHttpResponseConstructionLaneProducer,
) -> AgentRunSequentialResponseConstructionCommandResultState:
    """Publish one exact lifecycle-present cleanup projection without a terminal CAS."""

    failed = False
    exact: AgentRunSequentialResponseConstructionCommandResult | None = None
    try:
        exact = revalidate_agent_run_sequential_response_construction_command_result(result)
        if (
            exact.state
            is not AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
            or not exact.lifecycle_present
            or exact.disclosure is not None
        ):
            raise ValueError
        _publish_sequential_http_response_construction_metadata_result(
            producer=producer,
            command_input=command_input,
            result=exact,
        )
    except BaseException:
        failed = True
    producer = command_input = result = exact = None  # type: ignore[assignment]
    if failed:
        raise RuntimeError(_UNAVAILABLE) from None
    return AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN


def _project_local_http_disclosure_withheld(
    required: SequentialResponseConstructionRequired,
) -> AgentRunSequentialResponseConstructionCommandResult:
    if type(required) is not SequentialResponseConstructionRequired:
        raise TypeError(_UNAVAILABLE) from None
    return revalidate_agent_run_sequential_response_construction_command_result(
        AgentRunSequentialResponseConstructionCommandResult(
            schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
            schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
            state=(AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD),
            lifecycle_present=True,
            challenge_id=required.challenge_id,
            invocation_id=required.invocation_id,
            job_id=required.job_id,
            run_id=required.run_id,
            delegation_id=required.delegation_id,
            reason_code="disclosure_withheld",
            duplicate_state=None,
            resource_quarantined=required.resource_quarantined,
            disclosure_disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
            disclosure=None,
            observation_lane_state=required.observation_lane_state,
        )
    )


def _mark_local_http_terminal_resource_quarantined(
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> AgentRunSequentialResponseConstructionCommandResult:
    exact = revalidate_agent_run_sequential_response_construction_command_result(result)
    if not exact.lifecycle_present or exact.disclosure is not None:
        raise TypeError(_UNAVAILABLE) from None
    lane = exact.observation_lane_state
    if type(lane) is not AgentRunSequentialObservationLaneState:
        raise TypeError(_UNAVAILABLE) from None
    return revalidate_agent_run_sequential_response_construction_command_result(
        AgentRunSequentialResponseConstructionCommandResult(
            schema_id=exact.schema_id,
            schema_version=exact.schema_version,
            state=exact.state,
            lifecycle_present=True,
            challenge_id=exact.challenge_id,
            invocation_id=exact.invocation_id,
            job_id=exact.job_id,
            run_id=exact.run_id,
            delegation_id=exact.delegation_id,
            reason_code=exact.reason_code,
            duplicate_state=exact.duplicate_state,
            resource_quarantined=True,
            disclosure_disposition=exact.disclosure_disposition,
            disclosure=None,
            observation_lane_state=lane,
        )
    )


__all__: tuple[str, ...] = ()
