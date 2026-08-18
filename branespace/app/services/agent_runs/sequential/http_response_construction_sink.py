"""Exact local.http ADR-125 construction sink and durable release claim."""

from __future__ import annotations

import json
from contextlib import suppress
from threading import Lock

from branespace.app.services.agent_runs.sequential.http_live_execution import (
    _TerminalSettlement,
)
from branespace.app.services.agent_runs.sequential.http_production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_handoff import (
    _prebuild_sequential_http_response_construction_result,
    _publish_sequential_http_response_construction_terminal_result,
    _SequentialHttpResponseConstructionPrebuiltResult,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _publish_sequential_http_response_construction_metadata_result,
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agent_runs.sequential.response_construction_operation import (
    SequentialResponseConstructionOperationConsumed,
    SequentialResponseConstructionOperationUnavailable,
    _PreparedSequentialResponseConstructionOperation,
    _SequentialResponseConstructionCurrentness,
)
from branespace.app.services.agent_runs.sequential.response_construction_source import (
    _SequentialPublicTextSubjectCodec,
    _SequentialResponseConstructionLifecycle,
)
from branespace.app.services.construction_flows.contracts import (
    _ConstructionSinkResult,
    _ConstructionSubjectSnapshot,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
    AgentRunSequentialPublicResponseDisclosure,
    AgentRunSequentialPublicTextSubject,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.construction_flows.executions import (
    ConstructionFlowOutcome,
    InvokeSinkAction,
    approved_release_commitment,
    generation_commitment,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionSinkBinding,
    SealedConstructionPlan,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionSinkState,
    ConstructionWithholdReason,
)

__all__: tuple[str, ...] = ()

_HTTP_SINK_UNAVAILABLE = "sequential_http_response_construction_sink_unavailable"


class SequentialHttpResponseConstructionSinkUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(_HTTP_SINK_UNAVAILABLE)


class _LocalHttpSequentialResponseConstructionSink:
    """Build before, then claim one durable terminal row under the lane lock."""

    __slots__ = (
        "_codec",
        "_command_input",
        "_currentness",
        "_execution_id",
        "_terminal_state",
        "_lifecycle",
        "_lock",
        "_now",
        "_plan",
        "_release_custody",
        "_settlement",
        "_identity",
        "_producer",
        "_terminal_proven",
        "_terminal_attempted",
        "binding",
    )

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        lifecycle: _SequentialResponseConstructionLifecycle,
        execution_id: ConstructionExecutionId,
        codec: _SequentialPublicTextSubjectCodec,
        currentness: _SequentialResponseConstructionCurrentness,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        identity: SequentialHttpConsumedRunIdentity,
        settlement: _TerminalSettlement,
        producer: _SequentialHttpResponseConstructionLaneProducer,
        now: str,
    ) -> None:
        if (
            type(plan) is not SealedConstructionPlan
            or type(plan.sink) is not ConstructionSinkBinding
            or type(lifecycle) is not _SequentialResponseConstructionLifecycle
            or type(execution_id) is not ConstructionExecutionId
            or type(codec) is not _SequentialPublicTextSubjectCodec
            or type(currentness) is not _SequentialResponseConstructionCurrentness
            or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
            or type(release_custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
            or type(identity) is not SequentialHttpConsumedRunIdentity
            or type(settlement) is not _TerminalSettlement
            or type(producer) is not _SequentialHttpResponseConstructionLaneProducer
            or lifecycle.challenge_id != identity.challenge_id
            or lifecycle.invocation_id != identity.invocation_id
            or lifecycle.job_id != identity.job_id
            or lifecycle.run_id != identity.run_id
            or lifecycle.delegation_id != identity.delegation_id
            or type(now) is not str
            or not now
            or not currentness.matches_http_operation_affinity(
                release_authority=release_custody,
                command_input=command_input,
            )
        ):
            del plan, lifecycle, execution_id, codec, currentness
            del command_input, release_custody, identity, settlement
            del producer, now
            raise SequentialHttpResponseConstructionSinkUnavailable from None
        self.binding = plan.sink
        self._plan = plan
        self._lifecycle = lifecycle
        self._execution_id = execution_id
        self._codec = codec
        self._currentness = currentness
        self._command_input = command_input
        self._release_custody = release_custody
        self._identity = identity
        self._settlement = settlement
        self._producer = producer
        self._now = now
        self._lock = Lock()
        self._terminal_attempted = False
        self._terminal_proven = False
        self._terminal_state = None

    @property
    def terminal_attempted(self) -> bool:
        with self._lock:
            return self._terminal_attempted

    def _claim_terminal_state(
        self,
    ) -> AgentRunSequentialResponseConstructionCommandResultState | None:
        with self._lock:
            return self._terminal_state

    @property
    def terminal_proven(self) -> bool:
        with self._lock:
            return self._terminal_proven

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        with self._lock:
            if (
                plan is not self._plan
                or plan.sink is not self.binding
                or self._terminal_attempted
                or not self._currentness.admits_http_operation(
                    release_authority=self._release_custody,
                    command_input=self._command_input,
                )
            ):
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            return self._currentness.current(plan)

    def claim_and_consume(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ConstructionSinkResult:
        """Run inside the generic runtime fence; the lane lock is acquired at CAS."""

        prebuilt: _SequentialHttpResponseConstructionPrebuiltResult | None = None
        build_failed = False
        try:
            result = _released_result(
                snapshot=snapshot,
                codec=self._codec,
                lifecycle=self._lifecycle,
            )
            prebuilt = _prebuild_sequential_http_response_construction_result(
                command_input=self._command_input,
                result=result,
            )
        except BaseException:
            build_failed = True
        if build_failed or prebuilt is None:
            result = None
            _revoke_prebuilt(prebuilt)
            return _ConstructionSinkResult(
                ConstructionSinkState.WITHHELD,
                ConstructionWithholdReason.CUSTODY_LOST,
            )

        with self._lock:
            reason = self._currentness.current(plan)
            if (
                plan is not self._plan
                or plan.sink is not self.binding
                or reason is not ConstructionAdmissionReason.CURRENT
                or not self._currentness.admits_http_operation(
                    release_authority=self._release_custody,
                    command_input=self._command_input,
                )
                or not _sink_action_matches(
                    plan=plan,
                    action=action,
                    snapshot=snapshot,
                    expected_execution_id=self._execution_id,
                )
                or self._terminal_attempted
            ):
                _revoke_prebuilt(prebuilt)
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    _sink_withhold_reason(
                        reason,
                        already_claimed=self._terminal_attempted,
                    ),
                )
            self._terminal_attempted = True
            evidence = None
            try:
                evidence = self._release_custody.claim_release(now=self._now)
                self._terminal_proven = evidence.finalization_proven
                if not self._terminal_proven:
                    raise RuntimeError
                self._settlement._publish_response_construction(
                    result,
                    identity=self._identity,
                )
                terminal_state = result.state
                _publish_sequential_http_response_construction_terminal_result(
                    prebuilt=prebuilt,
                    evidence=evidence,
                    release_custody=self._release_custody,
                    producer=self._producer,
                )
            except BaseException:
                evidence = None
                terminal_state = None
            _revoke_prebuilt(prebuilt)
            result = None
            prebuilt = None
            if (
                terminal_state
                is not AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED
            ):
                return _ConstructionSinkResult(ConstructionSinkState.OUTCOME_UNKNOWN)
            self._terminal_state = terminal_state
            return _ConstructionSinkResult(ConstructionSinkState.SUCCEEDED)

    def __repr__(self) -> str:
        return "<local.http sequential response-construction sink>"


def _execute_local_http_sequential_response_construction_operation(
    *,
    operation: _PreparedSequentialResponseConstructionOperation,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
    identity: SequentialHttpConsumedRunIdentity,
    settlement: _TerminalSettlement,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    now: str,
) -> AgentRunSequentialResponseConstructionCommandResultState:
    """Evaluate once, publish into the preopened response destination, return status."""

    valid = False
    try:
        valid = (
            type(operation) is _PreparedSequentialResponseConstructionOperation
            and type(command_input) is SequentialHttpConstructionStartIdempotencyInput
            and type(release_custody) is _SequentialHttpResponseConstructionStartReleaseCustody
            and type(identity) is SequentialHttpConsumedRunIdentity
            and type(settlement) is _TerminalSettlement
            and type(producer) is _SequentialHttpResponseConstructionLaneProducer
            and type(now) is str
            and bool(now)
            and operation._sink_currentness.matches_http_operation_affinity(
                release_authority=release_custody,
                command_input=command_input,
            )
        )
    except BaseException:
        valid = False
    if not valid:
        operation = command_input = release_custody = identity = settlement = None  # type: ignore[assignment]
        producer = now = None  # type: ignore[assignment]
        raise SequentialHttpResponseConstructionSinkUnavailable from None

    lifecycle = operation._sink_lifecycle
    sink: _LocalHttpSequentialResponseConstructionSink | None = None
    try:
        sink = _LocalHttpSequentialResponseConstructionSink(
            plan=operation._sink_plan,
            lifecycle=lifecycle,
            execution_id=operation._sink_execution_id,
            codec=operation._sink_codec,
            currentness=operation._sink_currentness,
            command_input=command_input,
            release_custody=release_custody,
            identity=identity,
            settlement=settlement,
            producer=producer,
            now=now,
        )
    except BaseException:
        sink = None
    if sink is None:
        unopened = _consume_operation_without_sink(operation)
        operation = None  # type: ignore[assignment]
        if unopened:
            return _settle_withheld(
                lifecycle=lifecycle,
                command_input=command_input,
                release_custody=release_custody,
                identity=identity,
                settlement=settlement,
                producer=producer,
                now=now,
            )
        return _publish_outcome_unknown(
            lifecycle=lifecycle,
            command_input=command_input,
            producer=producer,
        )

    outcome: ConstructionFlowOutcome | None = None
    consumed = False
    failed = False
    try:
        outcome = operation._evaluate_with_sink(sink)
    except SequentialResponseConstructionOperationConsumed:
        consumed = True
    except BaseException:
        failed = True
    operation = None  # type: ignore[assignment]
    terminal_state = sink._claim_terminal_state()
    if terminal_state is AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED:
        return terminal_state
    if consumed or (sink.terminal_attempted and sink.terminal_proven):
        return AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
    if sink.terminal_attempted:
        return _publish_outcome_unknown(
            lifecycle=lifecycle,
            command_input=command_input,
            producer=producer,
        )
    if (
        failed
        or outcome is None
        or outcome.disposition
        in {
            ConstructionDisposition.WITHHELD,
            ConstructionDisposition.SINK_FAILED,
            ConstructionDisposition.OUTCOME_UNKNOWN,
        }
    ):
        return _settle_withheld(
            lifecycle=lifecycle,
            command_input=command_input,
            release_custody=release_custody,
            identity=identity,
            settlement=settlement,
            producer=producer,
            now=now,
        )
    return _publish_outcome_unknown(
        lifecycle=lifecycle,
        command_input=command_input,
        producer=producer,
    )


def _withhold_retained_local_http_sequential_response_construction_operation(
    *,
    operation: _PreparedSequentialResponseConstructionOperation,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
    identity: SequentialHttpConsumedRunIdentity,
    settlement: _TerminalSettlement,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    now: str,
) -> AgentRunSequentialResponseConstructionCommandResultState:
    """Consume an owner-retained operation without evaluating X0 after abandon."""

    if (
        type(operation) is not _PreparedSequentialResponseConstructionOperation
        or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
        or type(release_custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
        or type(identity) is not SequentialHttpConsumedRunIdentity
        or type(settlement) is not _TerminalSettlement
        or type(producer) is not _SequentialHttpResponseConstructionLaneProducer
        or type(now) is not str
        or not now
    ):
        raise SequentialHttpResponseConstructionSinkUnavailable from None
    lifecycle = operation._sink_lifecycle
    if not _consume_operation_without_sink(operation):
        return _publish_outcome_unknown(
            lifecycle=lifecycle,
            command_input=command_input,
            producer=producer,
        )
    return _settle_withheld(
        lifecycle=lifecycle,
        command_input=command_input,
        release_custody=release_custody,
        identity=identity,
        settlement=settlement,
        producer=producer,
        now=now,
    )


def _settle_withheld(
    *,
    lifecycle: _SequentialResponseConstructionLifecycle,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
    identity: SequentialHttpConsumedRunIdentity,
    settlement: _TerminalSettlement,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    now: str,
) -> AgentRunSequentialResponseConstructionCommandResultState:
    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult | None = None
    result: AgentRunSequentialResponseConstructionCommandResult | None = None
    evidence = None
    terminal_state = AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
    published = False
    terminal_proven = False
    failed = False
    try:
        result = _command_result(
            lifecycle=lifecycle,
            state=(AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD),
            disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
            disclosure=None,
        )
        prebuilt = _prebuild_sequential_http_response_construction_result(
            command_input=command_input,
            result=result,
        )
        evidence = release_custody.fail(
            failure_state=(
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD
            ),
            now=now,
        )
        terminal_proven = evidence.finalization_proven
        if not terminal_proven:
            raise RuntimeError
        settlement._publish_response_construction(result, identity=identity)
        terminal_state = result.state
        result = None
        _publish_sequential_http_response_construction_terminal_result(
            prebuilt=prebuilt,
            evidence=evidence,
            release_custody=release_custody,
            producer=producer,
        )
        published = True
    except BaseException:
        failed = True
    if failed or not published:
        _revoke_prebuilt(prebuilt)
        result = evidence = prebuilt = identity = settlement = None
        if terminal_proven:
            return AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
        return _publish_outcome_unknown(
            lifecycle=lifecycle,
            command_input=command_input,
            producer=producer,
        )
    return terminal_state


def _publish_outcome_unknown(
    *,
    lifecycle: _SequentialResponseConstructionLifecycle,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    producer: _SequentialHttpResponseConstructionLaneProducer,
) -> AgentRunSequentialResponseConstructionCommandResultState:
    published = False
    result: AgentRunSequentialResponseConstructionCommandResult | None = None
    failed = False
    try:
        result = _command_result(
            lifecycle=lifecycle,
            state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            disposition=AgentRunSequentialDisclosureDisposition.OUTCOME_UNKNOWN,
            disclosure=None,
        )
        _publish_sequential_http_response_construction_metadata_result(
            producer=producer,
            command_input=command_input,
            result=result,
        )
        published = True
    except BaseException:
        failed = True
    lifecycle = command_input = result = None  # type: ignore[assignment]
    if failed or not published:
        raise SequentialHttpResponseConstructionSinkUnavailable from None
    return AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN


def _released_result(
    *,
    snapshot: _ConstructionSubjectSnapshot,
    codec: _SequentialPublicTextSubjectCodec,
    lifecycle: _SequentialResponseConstructionLifecycle,
) -> AgentRunSequentialResponseConstructionCommandResult:
    codec.validate_snapshot(snapshot)
    subject = AgentRunSequentialPublicTextSubject(json.loads(snapshot.payload))
    disclosure = AgentRunSequentialPublicResponseDisclosure(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
            "schema_version": 1,
            "blocks": subject.payload["blocks"],
        }
    )
    return _command_result(
        lifecycle=lifecycle,
        state=AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
        disposition=AgentRunSequentialDisclosureDisposition.RELEASED,
        disclosure=disclosure,
    )


def _command_result(
    *,
    lifecycle: _SequentialResponseConstructionLifecycle,
    state: AgentRunSequentialResponseConstructionCommandResultState,
    disposition: AgentRunSequentialDisclosureDisposition,
    disclosure: AgentRunSequentialPublicResponseDisclosure | None,
) -> AgentRunSequentialResponseConstructionCommandResult:
    result = AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=state,
        lifecycle_present=True,
        challenge_id=lifecycle.challenge_id,
        invocation_id=lifecycle.invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        delegation_id=lifecycle.delegation_id,
        reason_code=(
            None
            if state is AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED
            else state.value
        ),
        duplicate_state=None,
        resource_quarantined=lifecycle.resource_quarantined,
        disclosure_disposition=disposition,
        disclosure=disclosure,
        observation_lane_state=AgentRunSequentialObservationLaneState(
            lifecycle.observation_lane_state
        ),
    )
    return revalidate_agent_run_sequential_response_construction_command_result(result)


def _sink_action_matches(
    *,
    plan: SealedConstructionPlan,
    action: InvokeSinkAction,
    snapshot: _ConstructionSubjectSnapshot,
    expected_execution_id: ConstructionExecutionId,
) -> bool:
    try:
        generation = action.generation
        expected_generation = generation_commitment(
            execution_id=generation.execution_id,
            execution_commitment=generation.execution_commitment,
            ordinal=generation.ordinal,
            subject_contract=generation.subject_contract,
            subject_commitment=generation.subject_commitment,
            predecessor_commitment=generation.predecessor_commitment,
            producing_stage_commitment=generation.producing_stage_commitment,
        )
        expected_release = approved_release_commitment(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            execution_commitment=action.execution_commitment,
            generation_commitment=generation.generation_commitment,
            gate_result_commitment=action.gate_result_commitment,
            sink_binding_commitment=action.sink_binding_commitment,
        )
        return (
            action.plan_commitment == plan.plan_commitment
            and action.execution_id == expected_execution_id
            and action.sink_binding_commitment == plan.sink_binding_commitment
            and generation.execution_id == action.execution_id
            and generation.execution_commitment == action.execution_commitment
            and generation.ordinal == len(plan.stages)
            and generation.subject_contract == plan.subject_contract
            and generation.subject_commitment == snapshot.commitment
            and expected_generation == generation.generation_commitment
            and expected_release == action.release_commitment
            and snapshot.subject_contract == plan.subject_contract
        )
    except BaseException:
        return False


def _sink_withhold_reason(
    reason: ConstructionAdmissionReason,
    *,
    already_claimed: bool,
) -> ConstructionWithholdReason:
    if already_claimed:
        return ConstructionWithholdReason.SINK_UNAVAILABLE
    if reason is ConstructionAdmissionReason.AUTHORITY_DENIED:
        return ConstructionWithholdReason.SINK_AUTHORITY_DENIED
    if reason is ConstructionAdmissionReason.IDENTITY_DRIFT:
        return ConstructionWithholdReason.SINK_IDENTITY_DRIFT
    return ConstructionWithholdReason.SINK_UNAVAILABLE


def _consume_operation_without_sink(
    operation: _PreparedSequentialResponseConstructionOperation,
) -> bool:
    try:
        operation._evaluate_with_sink(object())
    except SequentialResponseConstructionOperationUnavailable:
        return True
    except BaseException:
        return False
    return False


def _revoke_prebuilt(
    value: _SequentialHttpResponseConstructionPrebuiltResult | None,
) -> None:
    if type(value) is _SequentialHttpResponseConstructionPrebuiltResult:
        with suppress(BaseException):
            value._revoke()
