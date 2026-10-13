"""Private strict-response custody for the ADR-125 construction source."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from threading import Lock, get_ident
from typing import NoReturn, Protocol

from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.command_projection import (
    _SequentialExecutionStrictReadbackEvidence,
    _strictly_read_sequential_execution_evidence,
)
from branespace.app.services.construction_flows.contracts import (
    _CapturedConstructionCandidate,
    _ConstructionSubjectSnapshot,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST,
    AgentRunSequentialPublicTextSubject,
    agent_run_sequential_response_construction_contract_identity,
    agent_run_sequential_response_construction_execution_id,
    agent_run_sequential_response_source_result_commitment,
    agent_run_sequential_response_transform_configuration_digest,
    serialize_agent_run_sequential_public_text_subject,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    revalidate_sequential_run_response_construction_supervised_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionSourceBinding,
    SealedConstructionPlan,
    source_binding_commitment,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionContractIdentity,
    ConstructionExecutionId,
    ConstructionFlowValidationError,
    Sha256Digest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

__all__: tuple[str, ...] = ()

_SOURCE_UNAVAILABLE = "sequential_response_construction_source_unavailable"


class SequentialResponseConstructionSourceUnavailable(RuntimeError):
    """Fixed, content-free failure before X0 can be yielded."""

    def __init__(self) -> None:
        super().__init__(_SOURCE_UNAVAILABLE)


class _SequentialPublicTextSubjectCodec:
    __slots__ = ("_subject_contract",)

    def __init__(self) -> None:
        self._subject_contract = agent_run_sequential_response_construction_contract_identity(
            AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID
        )

    @property
    def subject_contract(self):
        return self._subject_contract

    def validate_snapshot(self, snapshot: _ConstructionSubjectSnapshot) -> None:
        valid = _public_text_snapshot_is_valid(
            snapshot,
            subject_contract=self._subject_contract,
        )
        snapshot = None  # type: ignore[assignment]
        if not valid:
            raise ConstructionFlowValidationError("public-text snapshot is invalid.")

    def encode_request(
        self,
        snapshot: _ConstructionSubjectSnapshot,
        configuration: Mapping[str, object],
    ) -> Mapping[str, object]:
        self.validate_snapshot(snapshot)
        if not _empty_configuration(configuration):
            raise ConstructionFlowValidationError("public-text configuration is invalid.")
        subject = AgentRunSequentialPublicTextSubject(json.loads(snapshot.payload))
        return subject.payload

    def decode_response(
        self,
        payload: Mapping[str, object],
    ) -> _ConstructionSubjectSnapshot:
        snapshot: _ConstructionSubjectSnapshot | None = None
        failed = False
        try:
            subject = AgentRunSequentialPublicTextSubject(payload)
            snapshot = _ConstructionSubjectSnapshot(
                subject_contract=self._subject_contract,
                payload=serialize_agent_run_sequential_public_text_subject(subject),
            )
            self.validate_snapshot(snapshot)
        except BaseException:
            failed = True
        payload = None  # type: ignore[assignment]
        subject = None  # type: ignore[assignment]
        if failed or snapshot is None:
            snapshot = None
            raise ConstructionFlowValidationError("public-text response is invalid.")
        return snapshot

    def __repr__(self) -> str:
        return "<sequential public-text subject codec>"


class _EmptyConfigurationContract:
    __slots__ = ()

    def validate(self, configuration: Mapping[str, object]) -> bool:
        return _empty_configuration(configuration)

    def commit(self, configuration: Mapping[str, object]) -> Sha256Digest:
        if not _empty_configuration(configuration):
            raise ValueError
        digest = agent_run_sequential_response_transform_configuration_digest()
        if digest != AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST:
            raise ValueError
        return Sha256Digest(digest)


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialResponseConstructionLifecycle:
    """Content-free strict-readback fields needed by the selected-v2 sink."""

    challenge_id: str
    invocation_id: str
    job_id: str
    run_id: str
    delegation_id: str
    resource_quarantined: bool
    observation_lane_state: str

    def __repr__(self) -> str:
        return "<sequential response-construction lifecycle>"


class _SequentialResponseConstructionSourceCurrentness(Protocol):
    def current(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason: ...


class _StrictSequentialResponseConstructionSourceCustody:
    """Thread-affine, one-use custody of one twice-validated source response."""

    __slots__ = (
        "_consumed",
        "_lifecycle",
        "_lock",
        "_owner_thread",
        "_response",
    )

    def __init__(
        self,
        *,
        lifecycle: _SequentialResponseConstructionLifecycle,
        response: AgentRunSequentialResponse,
    ) -> None:
        if (
            type(lifecycle) is not _SequentialResponseConstructionLifecycle
            or type(response) is not AgentRunSequentialResponse
        ):
            raise SequentialResponseConstructionSourceUnavailable
        self._lifecycle = lifecycle
        self._response: AgentRunSequentialResponse | None = response
        self._owner_thread = get_ident()
        self._lock = Lock()
        self._consumed = False

    @property
    def lifecycle(self) -> _SequentialResponseConstructionLifecycle:
        return self._lifecycle

    def available(self) -> bool:
        with self._lock:
            return (
                not self._consumed
                and self._owner_thread == get_ident()
                and type(self._response) is AgentRunSequentialResponse
            )

    def construction_execution_id(self) -> ConstructionExecutionId:
        with self._lock:
            if (
                self._consumed
                or self._owner_thread != get_ident()
                or type(self._response) is not AgentRunSequentialResponse
            ):
                self._consumed = True
                self._response = None
                raise SequentialResponseConstructionSourceUnavailable
            execution_id: ConstructionExecutionId | None = None
            failed = False
            try:
                execution_id = agent_run_sequential_response_construction_execution_id(
                    self._response,
                    expected_run_id=self._lifecycle.run_id,
                )
            except BaseException:
                failed = True
                self._consumed = True
                self._response = None
            if failed or execution_id is None:
                raise SequentialResponseConstructionSourceUnavailable
            return execution_id

    def capture(
        self,
        *,
        source_binding: ConstructionSourceBinding,
        subject_contract: ConstructionContractIdentity,
    ) -> _CapturedConstructionCandidate:
        """Atomically derive X0 and its source commitment from one snapshot."""

        with self._lock:
            if (
                self._consumed
                or self._owner_thread != get_ident()
                or type(self._response) is not AgentRunSequentialResponse
                or type(source_binding) is not ConstructionSourceBinding
                or type(subject_contract) is not ConstructionContractIdentity
                or source_binding.subject_contract != subject_contract
            ):
                self._consumed = True
                self._response = None
                raise SequentialResponseConstructionSourceUnavailable
            self._consumed = True
            retained = self._response
            self._response = None
            response: AgentRunSequentialResponse | None = None
            source_result_commitment: Sha256Digest | None = None
            subject: AgentRunSequentialPublicTextSubject | None = None
            snapshot: _ConstructionSubjectSnapshot | None = None
            candidate: _CapturedConstructionCandidate | None = None
            failed = False
            try:
                response = AgentRunSequentialResponse(to_json_compatible(retained.payload))
                if response != retained:
                    raise ValueError
                source_result_commitment = agent_run_sequential_response_source_result_commitment(
                    response
                )
                if type(source_result_commitment) is not Sha256Digest:
                    raise ValueError
                subject = AgentRunSequentialPublicTextSubject(
                    {
                        "schema_version": 1,
                        "blocks": to_json_compatible(response.payload["output"]),
                    }
                )
                snapshot = _ConstructionSubjectSnapshot(
                    subject_contract=subject_contract,
                    payload=serialize_agent_run_sequential_public_text_subject(subject),
                )
                candidate = _CapturedConstructionCandidate(
                    source_binding_commitment=source_binding_commitment(source_binding),
                    source_result_commitment=source_result_commitment,
                    snapshot=snapshot,
                )
            except BaseException:
                failed = True
            retained = None
            response = None
            source_result_commitment = None
            subject = None
            snapshot = None
            if failed or candidate is None:
                raise SequentialResponseConstructionSourceUnavailable
            return candidate

    def revoke(self) -> None:
        """Destroy retained response custody without deriving X0."""

        with self._lock:
            self._consumed = True
            self._response = None

    def __repr__(self) -> str:
        return "<strict sequential response-construction source custody>"

    def __copy__(self) -> NoReturn:
        self.revoke()
        raise SequentialResponseConstructionSourceUnavailable

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        self.revoke()
        raise SequentialResponseConstructionSourceUnavailable

    def __reduce__(self) -> NoReturn:
        self.revoke()
        raise SequentialResponseConstructionSourceUnavailable

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        self.revoke()
        raise SequentialResponseConstructionSourceUnavailable


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _SequentialResponseSourceAdapter:
    """ADR-124 source adapter over the retained strict-readback custody."""

    binding: ConstructionSourceBinding
    _plan: SealedConstructionPlan
    _custody: _StrictSequentialResponseConstructionSourceCustody
    _currentness: _SequentialResponseConstructionSourceCurrentness

    def __post_init__(self) -> None:
        if (
            type(self.binding) is not ConstructionSourceBinding
            or type(self._plan) is not SealedConstructionPlan
            or self.binding is not self._plan.source
            or type(self._custody) is not _StrictSequentialResponseConstructionSourceCustody
            or not callable(getattr(self._currentness, "current", None))
        ):
            raise SequentialResponseConstructionSourceUnavailable

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        try:
            if plan is not self._plan or plan.source is not self.binding:
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            reason = self._currentness.current(plan)
            if reason is not ConstructionAdmissionReason.CURRENT:
                return reason
            return (
                ConstructionAdmissionReason.CURRENT
                if self._custody.available()
                else ConstructionAdmissionReason.UNAVAILABLE
            )
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE

    def capture(self) -> _CapturedConstructionCandidate:
        candidate: _CapturedConstructionCandidate | None = None
        failed = False
        try:
            candidate = self._custody.capture(
                source_binding=self.binding,
                subject_contract=self._plan.subject_contract,
            )
        except BaseException:
            failed = True
        if failed or candidate is None:
            self = None  # type: ignore[assignment]
            raise SequentialResponseConstructionSourceUnavailable
        return candidate

    def revoke(self) -> None:
        self._custody.revoke()

    def __repr__(self) -> str:
        return "<sequential response source adapter>"


def _claim_strict_successful_sequential_response_construction_source(
    *,
    inspection_reader,
    invocation_id: str,
    memory_mode: str,
    consumed_challenge: SequentialRunResponseConstructionSupervisedChallenge,
    execution: SequentialAgentRunExecutionResult,
) -> _StrictSequentialResponseConstructionSourceCustody:
    """Freshly read and retain the sole exact successful ADR-123 response."""

    custody: _StrictSequentialResponseConstructionSourceCustody | None = None
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None = None
    evidence: _SequentialExecutionStrictReadbackEvidence | None = None
    response: AgentRunSequentialResponse | None = None
    snapshot: AgentRunSequentialResponse | None = None
    failed = False
    try:
        if (
            not callable(getattr(inspection_reader, "read_sequential_inspection_snapshot", None))
            or type(invocation_id) is not str
            or type(memory_mode) is not str
            or type(consumed_challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or type(execution) is not SequentialAgentRunExecutionResult
        ):
            raise ValueError
        challenge = revalidate_sequential_run_response_construction_supervised_challenge(
            consumed_challenge
        )
        if (
            challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
            or challenge.payload["invocation_id"] != invocation_id
            or challenge.payload["memory_mode"] != memory_mode
            or challenge.payload["job_id"] != execution.job_id
            or challenge.payload["run_id"] != execution.run_id
        ):
            raise ValueError
        evidence = _strictly_read_sequential_execution_evidence(
            inspection_reader=inspection_reader,
            invocation_id=invocation_id,
            memory_mode=memory_mode,
            execution=execution,
        )
        _require_successful_evidence(evidence, challenge=challenge)
        response = evidence.response
        if type(response) is not AgentRunSequentialResponse:
            raise ValueError
        snapshot = AgentRunSequentialResponse(to_json_compatible(response.payload))
        if snapshot != response:
            raise ValueError
        custody = _StrictSequentialResponseConstructionSourceCustody(
            lifecycle=_SequentialResponseConstructionLifecycle(
                challenge_id=challenge.challenge_id,
                invocation_id=invocation_id,
                job_id=evidence.job_id,
                run_id=evidence.run_id,
                delegation_id=evidence.delegation_id,
                resource_quarantined=evidence.resource_quarantined,
                observation_lane_state=evidence.observation_lane_state,
            ),
            response=snapshot,
        )
    except BaseException:
        failed = True
    challenge = None
    evidence = None
    response = None
    snapshot = None
    inspection_reader = None  # type: ignore[assignment]
    consumed_challenge = None  # type: ignore[assignment]
    execution = None  # type: ignore[assignment]
    if failed or custody is None:
        raise SequentialResponseConstructionSourceUnavailable from None
    return custody


def _require_successful_evidence(
    evidence: _SequentialExecutionStrictReadbackEvidence,
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
) -> None:
    if (
        type(evidence) is not _SequentialExecutionStrictReadbackEvidence
        or evidence.state != "succeeded"
        or evidence.lifecycle_present is not True
        or evidence.invocation_id != challenge.payload["invocation_id"]
        or evidence.job_id != challenge.payload["job_id"]
        or evidence.run_id != challenge.payload["run_id"]
        or evidence.delegation_id != challenge.payload["delegation_id"]
        or type(evidence.resource_quarantined) is not bool
        or evidence.observation_lane_state
        not in {"disabled", "succeeded", "failed", "outcome_unknown"}
        or type(evidence.response) is not AgentRunSequentialResponse
    ):
        raise ValueError


def _empty_configuration(configuration: Mapping[str, object]) -> bool:
    try:
        return isinstance(configuration, Mapping) and len(configuration) == 0
    except BaseException:
        return False


def _public_text_snapshot_is_valid(
    snapshot: object,
    *,
    subject_contract: object,
) -> bool:
    try:
        if (
            type(snapshot) is not _ConstructionSubjectSnapshot
            or snapshot.subject_contract != subject_contract
            or type(snapshot.payload) is not bytes
        ):
            return False
        subject = AgentRunSequentialPublicTextSubject(json.loads(snapshot.payload))
        if serialize_agent_run_sequential_public_text_subject(subject) != snapshot.payload:
            return False
        reconstructed = _ConstructionSubjectSnapshot(
            subject_contract=snapshot.subject_contract,
            payload=memoryview(snapshot.payload).tobytes(),
        )
        return reconstructed.commitment == snapshot.commitment
    except BaseException:
        return False
