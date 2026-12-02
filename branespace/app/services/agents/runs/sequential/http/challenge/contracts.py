"""Closed transport-neutral values for ADR-123 HTTP owner coordination."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol
from uuid import RFC_4122, UUID

from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
    _preparation_reason_is_allowed,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionChallengePacket,
    SequentialRunResponseConstructionPrepareRequest,
    SequentialRunResponseConstructionPrepareResult,
    parse_sequential_run_response_construction_challenge_packet,
    parse_sequential_run_response_construction_prepare_request,
    parse_sequential_run_response_construction_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    revalidate_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengePacket,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
    new_sequential_run_approval_decision_result,
    parse_sequential_run_challenge_packet,
    parse_sequential_run_prepare_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPacket,
)

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.sequential.http.owner.live_inspection import (
        SequentialHttpLiveInspectionProbe,
    )

SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_PRESTART_SECONDS = 300
SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_WAKE_SECONDS = 30.0
SEQUENTIAL_HTTP_CHALLENGE_OWNER_ABANDON_RETRY_SECONDS = 1.0
SEQUENTIAL_HTTP_CHALLENGE_OWNER_SETTLEMENT_MAX_ATTEMPTS = 3

# Release-composition invariant for synchronous owner settlement.  A shutdown
# can begin while one agent role effect is already in flight.  The qualified
# local model handler can spend three bounded metadata calls before its bounded
# inference call.  Once that role returns, a bound-Memory Run must still finish
# mandatory terminal Observe: retention repeats that complete inference path,
# then embedding performs three currentness calls, its bounded embedding call,
# and one final revision call.  Shutdown does not pretend that a synchronous
# provider call can be hard-cancelled: it fences new work, requests
# cancellation, and keeps the exact owner alive through that entire bounded
# chain plus terminal and worker cleanup.
SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS = 210.0
SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_INFERENCE_TIMEOUT_CEILING_SECONDS = 210.0
SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_EMBEDDING_TIMEOUT_CEILING_SECONDS = 160.0
SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_TIMEOUT_CEILING_SECONDS = (
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_INFERENCE_TIMEOUT_CEILING_SECONDS
    + SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_EMBEDDING_TIMEOUT_CEILING_SECONDS
)
SEQUENTIAL_HTTP_OWNER_CLEANUP_GRACE_SECONDS = 30.0
SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS = (
    SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS
    + SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_TIMEOUT_CEILING_SECONDS
    + SEQUENTIAL_HTTP_OWNER_CLEANUP_GRACE_SECONDS
)

SEQUENTIAL_HTTP_OPERATION_APPROVAL_QUERY_SCHEMA_ID = (
    "agent.run.computer_operation_approval_query_result.v1"
)
SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID = (
    "agent.run.computer_operation_approval_decision.v1"
)
SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_RESULT_SCHEMA_ID = (
    "agent.run.computer_operation_approval_decision_result.v1"
)

HTTP_OWNER_UNAVAILABLE = "sequential HTTP challenge owner is unavailable."
HTTP_OWNER_SHUTDOWN_INCOMPLETE = "sequential HTTP challenge owner shutdown is incomplete."
HTTP_START_CLASSIFICATION_REQUIRED = "sequential HTTP start requires durable classification."
HTTP_START_OUTCOME_UNKNOWN = "sequential HTTP start owner outcome is unknown."
HTTP_CANCELLATION_CLASSIFICATION_REQUIRED = (
    "sequential HTTP cancellation requires durable classification."
)
HTTP_CANCELLATION_OUTCOME_UNKNOWN = "sequential HTTP cancellation owner outcome is unknown."


@dataclass(frozen=True, slots=True)
class SequentialHttpChallengeShutdownEvidence:
    """Content-free proof of the process-local owner shutdown boundary."""

    admission_fenced: bool
    owner_lanes_observed: int
    owner_threads_closed: int
    destructive_settlement_failures: int

    def __post_init__(self) -> None:
        counts = (
            self.owner_lanes_observed,
            self.owner_threads_closed,
            self.destructive_settlement_failures,
        )
        if (
            type(self.admission_fenced) is not bool
            or any(type(value) is not int or value < 0 for value in counts)
            or self.owner_threads_closed > self.owner_lanes_observed
            or self.destructive_settlement_failures > self.owner_threads_closed
        ):
            raise ValueError(HTTP_OWNER_SHUTDOWN_INCOMPLETE)

    @property
    def complete(self) -> bool:
        return (
            self.admission_fenced
            and self.owner_threads_closed == self.owner_lanes_observed
            and self.destructive_settlement_failures == 0
        )


class SequentialHttpChallengeOwnerUnavailableError(RuntimeError):
    """Raised without private material when no exact live owner can serve a command."""


class SequentialHttpChallengeOwnerShutdownError(RuntimeError):
    """Raised with content-free evidence when owner settlement is not provable."""

    def __init__(self, evidence: SequentialHttpChallengeShutdownEvidence) -> None:
        if type(evidence) is not SequentialHttpChallengeShutdownEvidence:
            raise TypeError(HTTP_OWNER_SHUTDOWN_INCOMPLETE)
        self.evidence = evidence
        super().__init__(HTTP_OWNER_SHUTDOWN_INCOMPLETE)


class SequentialHttpChallengeStartDisposition(StrEnum):
    """Required higher-coordinator handling after an owner-lane start failure."""

    CLASSIFY_DURABLE_STATE = "classify_durable_state"
    OUTCOME_UNKNOWN = "outcome_unknown"


class SequentialHttpChallengeStartError(RuntimeError):
    """Content-free start failure that preserves idempotency-layer semantics."""

    def __init__(self, disposition: SequentialHttpChallengeStartDisposition) -> None:
        if type(disposition) is not SequentialHttpChallengeStartDisposition:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.disposition = disposition
        message = (
            HTTP_START_CLASSIFICATION_REQUIRED
            if disposition is SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE
            else HTTP_START_OUTCOME_UNKNOWN
        )
        super().__init__(message)


class SequentialHttpChallengeCancellationDisposition(StrEnum):
    """Required higher-coordinator handling after cancellation gate failure."""

    CLASSIFY_DURABLE_STATE = "classify_durable_state"
    OUTCOME_UNKNOWN = "outcome_unknown"


class SequentialHttpCancellationDurablePreflightState(StrEnum):
    """Fresh durable classification available before cancellation reservation."""

    LIVE_OWNER = "live_owner"
    ALREADY_TERMINAL = "already_terminal"
    OUTCOME_UNKNOWN = "outcome_unknown"
    UNAVAILABLE = "unavailable"


class SequentialHttpChallengeCancellationError(RuntimeError):
    """Content-free cancellation failure preserving idempotency semantics."""

    def __init__(self, disposition: SequentialHttpChallengeCancellationDisposition) -> None:
        if type(disposition) is not SequentialHttpChallengeCancellationDisposition:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.disposition = disposition
        message = (
            HTTP_CANCELLATION_CLASSIFICATION_REQUIRED
            if disposition is SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
            else HTTP_CANCELLATION_OUTCOME_UNKNOWN
        )
        super().__init__(message)


class SequentialHttpChallengeLaneState(StrEnum):
    """Closed process-local owner lifecycle required by ADR-123."""

    CREATING = "creating"
    PREPARED = "prepared"
    CLAIMED = "claimed"
    ABANDONING = "abandoning"
    CLOSED = "closed"


class SequentialHttpChallengeAbandonReason(StrEnum):
    """Closed destructive reasons; none authorizes consumption or reconstruction."""

    PREPARATION_FAILED = "preparation_failed"
    PREPARATION_RESPONSE_UNAVAILABLE = "preparation_response_unavailable"
    EXPIRED = "expired"
    APPROVAL_TERMINAL = "approval_terminal"
    START_OUTCOME_UNKNOWN = "start_outcome_unknown"
    HOST_SHUTDOWN = "host_shutdown"


class SequentialHttpChallengeOwnershipDisposition(StrEnum):
    """Whether a read-backed initial decision leaves custody claimable."""

    RETAIN_PREPARED = "retain_prepared"
    ABANDON = "abandon"


class SequentialHttpOperationApprovalQueryState(StrEnum):
    PENDING = "pending"
    NONE = "none"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


class SequentialHttpOperationApprovalDecisionState(StrEnum):
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    ALREADY_DECIDED = "already_decided"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpChallengePreparationResult:
    """One preparation response; only ``prepared`` carries the one response packet."""

    state: SequentialRunInitialChallengePreparationState
    reason: LocalHttpSequentialRunPreparationReason
    prepare_result: SequentialRunPrepareResult | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.state) is not SequentialRunInitialChallengePreparationState
            or type(self.reason) is not LocalHttpSequentialRunPreparationReason
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if not _preparation_reason_is_allowed(self.state, self.reason):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if self.state is SequentialRunInitialChallengePreparationState.PREPARED:
            if type(self.prepare_result) is not SequentialRunPrepareResult:
                raise TypeError(HTTP_OWNER_UNAVAILABLE)
            revalidate_http_prepare_result(self.prepare_result)
        elif self.prepare_result is not None:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)

    @property
    def challenge_id(self) -> str | None:
        result = self.prepare_result
        return None if result is None else result.challenge_packet.challenge_id

    @property
    def invocation_id(self) -> str | None:
        result = self.prepare_result
        return None if result is None else result.plan.payload["invocation_id"]

    @property
    def expires_at(self) -> str | None:
        result = self.prepare_result
        return None if result is None else result.plan.payload["challenge_expires_at"]

    def __repr__(self) -> str:
        return f"<SequentialHttpChallengePreparationResult state={self.state.value} redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpResponseConstructionChallengePreparationResult:
    """Exact selected-v2 preparation response for one owner lane."""

    state: SequentialRunResponseConstructionInitialChallengePreparationState
    prepare_result: SequentialRunResponseConstructionPrepareResult | None = field(
        default=None,
        repr=False,
    )

    def __post_init__(self) -> None:
        if (
            type(self.state)
            is not SequentialRunResponseConstructionInitialChallengePreparationState
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if self.state is SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED:
            if type(self.prepare_result) is not SequentialRunResponseConstructionPrepareResult:
                raise TypeError(HTTP_OWNER_UNAVAILABLE)
            revalidate_response_construction_prepare_result(self.prepare_result)
        elif self.prepare_result is not None:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)

    @property
    def challenge_id(self) -> str | None:
        result = self.prepare_result
        return None if result is None else result.challenge_packet.challenge_id

    @property
    def invocation_id(self) -> str | None:
        result = self.prepare_result
        return None if result is None else result.plan.payload["invocation_id"]

    @property
    def expires_at(self) -> str | None:
        result = self.prepare_result
        return None if result is None else result.plan.payload["challenge_expires_at"]

    def __repr__(self) -> str:
        return (
            "<SequentialHttpResponseConstructionChallengePreparationResult "
            f"state={self.state.value} redacted>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpInitialApprovalCommand:
    """Exact Web presenter decision submitted to one live challenge owner."""

    challenge_packet: SequentialRunChallengePacket = field(repr=False)
    decision: SequentialRunApprovalDecisionValue
    presenter_proof: WebShellPresenterProof = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.challenge_packet) is not SequentialRunChallengePacket
            or type(self.decision) is not SequentialRunApprovalDecisionValue
            or type(self.presenter_proof) is not WebShellPresenterProof
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        revalidate_challenge_packet(self.challenge_packet)
        request = self.challenge_packet.prepare_request.payload
        proof = self.presenter_proof
        if (
            request["presenter_session_id"] is None
            or proof.presenter_session_id != request["presenter_session_id"]
            or proof.target_kind != "run_plan"
            or proof.target_id != self.challenge_packet.challenge_id
            or proof.decision != self.decision.value
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return (
            f"<SequentialHttpInitialApprovalCommand decision={self.decision.value} "
            "material=redacted>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpResponseConstructionInitialApprovalCommand:
    """Exact selected-v2 Web decision; no v1 packet can enter this family."""

    challenge_packet: SequentialRunResponseConstructionChallengePacket = field(repr=False)
    decision: SequentialRunApprovalDecisionValue
    presenter_proof: WebShellPresenterProof = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.challenge_packet) is not SequentialRunResponseConstructionChallengePacket
            or type(self.decision) is not SequentialRunApprovalDecisionValue
            or type(self.presenter_proof) is not WebShellPresenterProof
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        revalidate_response_construction_challenge_packet(self.challenge_packet)
        request = self.challenge_packet.prepare_request.payload
        proof = self.presenter_proof
        if (
            request["presenter_session_id"] is None
            or proof.presenter_session_id != request["presenter_session_id"]
            or proof.target_kind != "run_plan"
            or proof.target_id != self.challenge_packet.challenge_id
            or proof.decision != self.decision.value
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return (
            "<SequentialHttpResponseConstructionInitialApprovalCommand "
            f"decision={self.decision.value} material=redacted>"
        )


@dataclass(frozen=True, slots=True)
class SequentialHttpInitialApprovalOutcome:
    """Read-backed decision plus explicit private-custody disposition."""

    result: SequentialRunApprovalDecisionResult
    ownership_disposition: SequentialHttpChallengeOwnershipDisposition

    def __post_init__(self) -> None:
        if (
            type(self.result) is not SequentialRunApprovalDecisionResult
            or type(self.ownership_disposition) is not SequentialHttpChallengeOwnershipDisposition
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        state = self.result.state
        retaining = (
            self.ownership_disposition
            is SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED
        )
        if (state is SequentialRunApprovalDecisionResultState.APPROVED and not retaining) or (
            state
            in {
                SequentialRunApprovalDecisionResultState.DENIED,
                SequentialRunApprovalDecisionResultState.EXPIRED,
                SequentialRunApprovalDecisionResultState.UNAVAILABLE,
                SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
            }
            and retaining
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpStartCommand:
    """Exact one-use packet; idempotency reservation remains outside this lane."""

    challenge_packet: SequentialRunChallengePacket = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.challenge_packet) is not SequentialRunChallengePacket:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        revalidate_challenge_packet(self.challenge_packet)

    def __repr__(self) -> str:
        return "<SequentialHttpStartCommand token=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpResponseConstructionStartCommand:
    """Exact selected-v2 packet; v1 start commands remain a separate family."""

    challenge_packet: SequentialRunResponseConstructionChallengePacket = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.challenge_packet) is not SequentialRunResponseConstructionChallengePacket:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        revalidate_response_construction_challenge_packet(self.challenge_packet)

    def __repr__(self) -> str:
        return "<SequentialHttpResponseConstructionStartCommand token=redacted>"


@dataclass(frozen=True, slots=True)
class SequentialHttpOperationApprovalQueryResult:
    """Exact no-store live pending-approval projection."""

    state: SequentialHttpOperationApprovalQueryState
    approval_id: str | None = None
    packet: SequentialComputerOperationApprovalPacket | None = field(
        default=None,
        repr=False,
    )
    folder: str | None = None
    schema_id: str = SEQUENTIAL_HTTP_OPERATION_APPROVAL_QUERY_SCHEMA_ID
    schema_version: int = 1
    can_remember_for_request: bool = False

    def __post_init__(self) -> None:
        if (
            self.schema_id != SEQUENTIAL_HTTP_OPERATION_APPROVAL_QUERY_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != 1
            or type(self.state) is not SequentialHttpOperationApprovalQueryState
            or type(self.can_remember_for_request) is not bool
            or (self.folder is not None and not self.can_remember_for_request)
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        if self.state is SequentialHttpOperationApprovalQueryState.PENDING:
            if (
                self.approval_id is None
                or type(self.packet) is not SequentialComputerOperationApprovalPacket
                or canonical_uuid("approval_id", self.approval_id)
                != self.packet.plan.payload["approval_id"]
            ):
                raise ValueError(HTTP_OWNER_UNAVAILABLE)
        elif (
            self.approval_id is not None or self.packet is not None or self.can_remember_for_request
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return f"<SequentialHttpOperationApprovalQueryResult state={self.state.value} redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpOperationApprovalDecisionCommand:
    """Closed Web proof decision for one exact live operation approval."""

    approval_id: str
    approval_plan_commitment: str
    decision: SequentialRunApprovalDecisionValue
    presenter_proof: WebShellPresenterProof = field(repr=False)
    schema_id: str = SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID
    schema_version: int = 1

    def __post_init__(self) -> None:
        if (
            self.schema_id != SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != 1
            or type(self.decision) is not SequentialRunApprovalDecisionValue
            or type(self.presenter_proof) is not WebShellPresenterProof
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        approval_id = canonical_uuid("approval_id", self.approval_id)
        hmac_sha256("approval_plan_commitment", self.approval_plan_commitment)
        proof = self.presenter_proof
        if (
            proof.target_kind
            not in (
                "computer_operation",
                "computer_operation_for_request",
                "computer_folder_for_request",
            )
            or proof.target_kind
            in ("computer_operation_for_request", "computer_folder_for_request")
            and proof.decision != "approve"
            or proof.target_id != approval_id
            or proof.decision != self.decision.value
            or proof.target_commitment != self.approval_plan_commitment
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return (
            "<SequentialHttpOperationApprovalDecisionCommand "
            f"decision={self.decision.value} material=redacted>"
        )


@dataclass(frozen=True, slots=True)
class SequentialHttpOperationApprovalDecisionResult:
    """Exact content-free operation approval decision result."""

    approval_id: str
    state: SequentialHttpOperationApprovalDecisionState
    schema_id: str = SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_RESULT_SCHEMA_ID
    schema_version: int = 1

    def __post_init__(self) -> None:
        if (
            self.schema_id != SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_RESULT_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != 1
            or type(self.state) is not SequentialHttpOperationApprovalDecisionState
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        canonical_uuid("approval_id", self.approval_id)


@dataclass(frozen=True, slots=True)
class SequentialHttpCancellationCommand:
    """Exact current-revision cancellation request for one live owner."""

    job_id: str
    run_id: str
    expected_delegation_revision: int

    def __post_init__(self) -> None:
        canonical_uuid("job_id", self.job_id)
        canonical_uuid("run_id", self.run_id)
        if (
            type(self.expected_delegation_revision) is not int
            or self.expected_delegation_revision < 1
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpCancellationDurablePreflightResult:
    """Content-free result of one fresh durable cancellation read.

    Every classifiable state carries the exact cancellation digest input. An
    unavailable read deliberately carries no input and therefore cannot be
    followed by an idempotency reservation.
    """

    state: SequentialHttpCancellationDurablePreflightState
    idempotency_input: SequentialHttpCancelIdempotencyInput | None = field(
        default=None,
        repr=False,
    )

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialHttpCancellationDurablePreflightState:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if self.state is SequentialHttpCancellationDurablePreflightState.UNAVAILABLE:
            if self.idempotency_input is not None:
                raise ValueError(HTTP_OWNER_UNAVAILABLE)
            return
        if type(self.idempotency_input) is not SequentialHttpCancelIdempotencyInput:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        exact = SequentialHttpCancelIdempotencyInput(self.idempotency_input.payload)
        if exact != self.idempotency_input:
            raise ValueError(HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return (
            "<SequentialHttpCancellationDurablePreflightResult "
            f"state={self.state.value!r} content-free>"
        )


class SequentialHttpCancellationDurablePreflightReader(Protocol):
    """Fresh durable read used before a cancellation row may be reserved."""

    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancellationDurablePreflightResult: ...


class SequentialHttpLiveRunControl(Protocol):
    """Only cross-thread operations admitted while the owner executes a worker.

    Implementations are trusted host controls, not provider callbacks. They
    must bound cancellation and host-shutdown completion with the accepted
    worker close/termination grace and their bounded database operations.
    """

    @property
    def challenge_id(self) -> str: ...

    @property
    def job_id(self) -> str: ...

    @property
    def run_id(self) -> str: ...

    @property
    def delegation_id(self) -> str: ...

    def inspection_probe(self) -> SequentialHttpLiveInspectionProbe: ...

    def get_computer_operation_approval(
        self,
        *,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult: ...

    def decide_computer_operation_approval(
        self,
        command: SequentialHttpOperationApprovalDecisionCommand,
    ) -> SequentialHttpOperationApprovalDecisionResult: ...

    def cancel(
        self,
        command: SequentialHttpCancellationCommand,
    ) -> AgentRunSequentialCommandResult: ...

    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancelIdempotencyInput: ...

    def request_host_shutdown(self) -> None: ...


def revalidate_http_prepare_result(
    value: SequentialRunPrepareResult,
) -> SequentialRunPrepareResult:
    if type(value) is not SequentialRunPrepareResult:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = parse_sequential_run_prepare_result(value.to_transport_payload())
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    plan = value.plan.payload
    if (
        plan["command_origin"] != "local.http"
        or value.challenge_packet.challenge_id != plan["challenge_id"]
        or value.challenge_packet.prepare_request.payload["presenter_session_id"]
        != plan["presenter_session_id"]
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    issued = timestamp("issued_at", plan["issued_at"])
    expires = timestamp("challenge_expires_at", plan["challenge_expires_at"])
    if expires != issued + timedelta(
        seconds=SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_PRESTART_SECONDS
    ) or SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_PRESTART_SECONDS != (
        SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_challenge_packet(
    value: SequentialRunChallengePacket,
) -> SequentialRunChallengePacket:
    if type(value) is not SequentialRunChallengePacket:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = parse_sequential_run_challenge_packet(value.to_transport_payload())
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_response_construction_challenge_packet(
    value: SequentialRunResponseConstructionChallengePacket,
) -> SequentialRunResponseConstructionChallengePacket:
    if type(value) is not SequentialRunResponseConstructionChallengePacket:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = parse_sequential_run_response_construction_challenge_packet(
        value.to_transport_payload()
    )
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_response_construction_prepare_request(
    value: object,
) -> SequentialRunResponseConstructionPrepareRequest:
    if type(value) is not SequentialRunResponseConstructionPrepareRequest:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = parse_sequential_run_response_construction_prepare_request(value.payload)
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_response_construction_prepare_result(
    value: object,
) -> SequentialRunResponseConstructionPrepareResult:
    if type(value) is not SequentialRunResponseConstructionPrepareResult:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = parse_sequential_run_response_construction_prepare_result(
        value.to_transport_payload()
    )
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    plan = value.plan.payload
    if (
        plan["command_origin"] != "local.http"
        or value.challenge_packet.challenge_id != plan["challenge_id"]
        or value.challenge_packet.prepare_request.payload["presenter_session_id"]
        != plan["presenter_session_id"]
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_response_construction_challenge_preparation(
    value: object,
) -> SequentialHttpResponseConstructionChallengePreparationResult:
    if type(value) is not SequentialHttpResponseConstructionChallengePreparationResult:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = SequentialHttpResponseConstructionChallengePreparationResult(
        state=value.state,
        prepare_result=value.prepare_result,
    )
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_challenge_preparation(
    value: object,
) -> SequentialHttpChallengePreparationResult:
    if type(value) is not SequentialHttpChallengePreparationResult:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = SequentialHttpChallengePreparationResult(
        state=value.state,
        reason=value.reason,
        prepare_result=value.prepare_result,
    )
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_prepare_request(value: object) -> SequentialRunPrepareRequest:
    if type(value) is not SequentialRunPrepareRequest:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    snapshot = SequentialRunPrepareRequest(value.payload)
    if snapshot != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def revalidate_command_result(
    value: object,
    *,
    namespace: AgentRunSequentialCommandNamespace,
) -> AgentRunSequentialCommandResult:
    if type(value) is not AgentRunSequentialCommandResult:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    exact = revalidate_agent_run_sequential_command_result(value)
    if exact.command_namespace is not namespace:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return exact


def canonical_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} is unavailable.")
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError(f"{field_name} is unavailable.") from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(f"{field_name} is unavailable.")
    return value


def hmac_sha256(field_name: str, value: object) -> str:
    if (
        type(value) is not str
        or not value.startswith("hmac-sha256:")
        or len(value) != 76
        or any(character not in "0123456789abcdef" for character in value[12:])
    ):
        raise ValueError(f"{field_name} is unavailable.")
    return value


def timestamp(field_name: str, value: object) -> datetime:
    if type(value) is not str:
        raise ValueError(f"{field_name} is unavailable.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError(f"{field_name} is unavailable.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError(f"{field_name} is unavailable.")
    return parsed


def utc_snapshot(clock: object) -> datetime:
    try:
        value = clock()  # type: ignore[operator]
    except Exception:
        raise RuntimeError(HTTP_OWNER_UNAVAILABLE) from None
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
    if value.microsecond != 0:
        raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
    return value.astimezone(UTC)


def default_utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def bounded_seconds(field_name: str, value: object, *, maximum: float) -> float:
    if (
        type(value) not in {int, float}
        or isinstance(value, bool)
        or not math.isfinite(value)
        or value <= 0
        or value > maximum
    ):
        raise ValueError(f"{field_name} is unavailable.")
    return float(value)


def unavailable_sequential_http_initial_approval_result(
    *,
    challenge_id: str,
) -> SequentialRunApprovalDecisionResult:
    """Build the exact metadata-only result used when no live owner exists."""

    return new_sequential_run_approval_decision_result(
        challenge_id=canonical_uuid("challenge_id", challenge_id),
        state=SequentialRunApprovalDecisionResultState.UNAVAILABLE,
    )


__all__ = (
    "SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_PRESTART_SECONDS",
    "SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_WAKE_SECONDS",
    "SequentialHttpCancellationCommand",
    "SequentialHttpCancellationDurablePreflightReader",
    "SequentialHttpCancellationDurablePreflightResult",
    "SequentialHttpCancellationDurablePreflightState",
    "SequentialHttpChallengeAbandonReason",
    "SequentialHttpChallengeCancellationDisposition",
    "SequentialHttpChallengeCancellationError",
    "SequentialHttpChallengeLaneState",
    "SequentialHttpChallengeOwnerShutdownError",
    "SequentialHttpChallengeOwnerUnavailableError",
    "SequentialHttpChallengeOwnershipDisposition",
    "SequentialHttpChallengePreparationResult",
    "SequentialHttpChallengeShutdownEvidence",
    "SequentialHttpChallengeStartDisposition",
    "SequentialHttpChallengeStartError",
    "SequentialHttpInitialApprovalCommand",
    "SequentialHttpInitialApprovalOutcome",
    "SequentialHttpLiveRunControl",
    "SequentialHttpOperationApprovalDecisionCommand",
    "SequentialHttpOperationApprovalDecisionResult",
    "SequentialHttpOperationApprovalDecisionState",
    "SequentialHttpOperationApprovalQueryResult",
    "SequentialHttpOperationApprovalQueryState",
    "SequentialHttpResponseConstructionChallengePreparationResult",
    "SequentialHttpResponseConstructionInitialApprovalCommand",
    "SequentialHttpResponseConstructionStartCommand",
    "SequentialHttpStartCommand",
    "unavailable_sequential_http_initial_approval_result",
)
