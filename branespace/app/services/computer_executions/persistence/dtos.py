from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Never

from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    ComputerExecutionIntentFact,
    ComputerExecutionTerminalFact,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyScope,
    validate_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
)

__all__ = (
    "PERSISTENCE_OUTCOME_UNKNOWN_REASON",
    "PERSISTENCE_UNAVAILABLE_REASON",
    "ComputerChallengePreparationPersistenceResult",
    "ComputerChallengePreparationReceipt",
    "ComputerChallengePresenterDecisionReceipt",
    "ComputerChallengePresenterDecisionResult",
    "ComputerChallengePresenterDecisionState",
    "ComputerExecutionDuplicateClassification",
    "ComputerExecutionDuplicateClassificationResult",
    "ComputerExecutionHttpIdempotency",
    "ComputerExecutionPersistenceOutcomeUnknownError",
    "ComputerExecutionPersistenceUnavailableError",
    "ComputerExecutionQuarantineHint",
    "ComputerExecutionT1Confirmation",
    "ComputerExecutionT1PersistenceResult",
    "ComputerExecutionT1PersistenceState",
    "ComputerExecutionT1WriteReceipt",
    "ComputerExecutionT2Confirmation",
    "ComputerExecutionT2WriteReceipt",
)

PERSISTENCE_UNAVAILABLE_REASON = "computer execution persistence is unavailable."
PERSISTENCE_OUTCOME_UNKNOWN_REASON = "computer execution persistence outcome is unknown."


class ComputerExecutionPersistenceUnavailableError(RuntimeError):
    """A fixed, non-echoing persistence rejection with a proven safe rollback."""

    def __init__(self) -> None:
        super().__init__(PERSISTENCE_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<ComputerExecutionPersistenceUnavailableError>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionQuarantineHint:
    operation_id: str
    physical_resource_lock_id: str

    def __repr__(self) -> str:
        return "<Computer execution quarantine hint>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


class ComputerExecutionPersistenceOutcomeUnknownError(RuntimeError):
    """A commit, rollback, or fresh-readback result that cannot be trusted."""

    __slots__ = ("quarantine_hint",)

    def __init__(
        self,
        *,
        quarantine_hint: ComputerExecutionQuarantineHint | None,
    ) -> None:
        if (
            quarantine_hint is not None
            and type(quarantine_hint) is not ComputerExecutionQuarantineHint
        ):
            raise TypeError("quarantine_hint is invalid.")
        self.quarantine_hint = quarantine_hint
        super().__init__(PERSISTENCE_OUTCOME_UNKNOWN_REASON)

    def __repr__(self) -> str:
        return "<ComputerExecutionPersistenceOutcomeUnknownError>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePreparationReceipt:
    challenge: ComputerSupervisedChallenge

    def __post_init__(self) -> None:
        exact = revalidate_computer_supervised_challenge(self.challenge)
        if exact.state is not ComputerSupervisedChallengeState.PREPARED:
            raise TypeError("challenge preparation receipt is invalid.")

    def __repr__(self) -> str:
        return "<Computer challenge preparation receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePreparationPersistenceResult:
    state: ComputerChallengePreparationState
    receipt: ComputerChallengePreparationReceipt | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerChallengePreparationState:
            raise TypeError("challenge preparation persistence state is invalid.")
        if self.state is ComputerChallengePreparationState.PREPARED:
            if type(self.receipt) is not ComputerChallengePreparationReceipt:
                raise TypeError("prepared challenge state requires one receipt.")
        elif self.receipt is not None:
            raise TypeError("non-prepared challenge state cannot carry a receipt.")

    def __repr__(self) -> str:
        return f"<Computer challenge preparation persistence state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


class ComputerChallengePresenterDecisionState(StrEnum):
    APPROVED = "approved"
    PRESENTER_DENIED = "presenter_denied"
    EXPIRED = "expired"
    MISSING = "missing"
    NOT_PREPARED = "not_prepared"
    CAS_LOST = "cas_lost"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePresenterDecisionReceipt:
    challenge: ComputerSupervisedChallenge

    def __post_init__(self) -> None:
        exact = revalidate_computer_supervised_challenge(self.challenge)
        if exact.state is ComputerSupervisedChallengeState.APPROVED:
            return
        if exact.state is ComputerSupervisedChallengeState.EXPIRED:
            return
        if (
            exact.state is ComputerSupervisedChallengeState.INVALIDATED
            and exact.invalidation_code
            is ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED
        ):
            return
        raise TypeError("computer challenge presenter-decision receipt is invalid.")

    def __repr__(self) -> str:
        return "<Computer challenge presenter-decision receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePresenterDecisionResult:
    state: ComputerChallengePresenterDecisionState
    receipt: ComputerChallengePresenterDecisionReceipt | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerChallengePresenterDecisionState:
            raise TypeError("computer challenge presenter-decision state is invalid.")
        receipt_states = {
            ComputerChallengePresenterDecisionState.APPROVED: (
                ComputerSupervisedChallengeState.APPROVED,
                None,
            ),
            ComputerChallengePresenterDecisionState.PRESENTER_DENIED: (
                ComputerSupervisedChallengeState.INVALIDATED,
                ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            ),
            ComputerChallengePresenterDecisionState.EXPIRED: (
                ComputerSupervisedChallengeState.EXPIRED,
                ComputerSupervisedChallengeInvalidationCode.EXPIRED,
            ),
        }
        expected = receipt_states.get(self.state)
        if expected is None:
            if self.receipt is not None:
                raise TypeError("unapplied presenter-decision state cannot carry a receipt.")
            return
        if type(self.receipt) is not ComputerChallengePresenterDecisionReceipt:
            raise TypeError("applied presenter-decision state requires one receipt.")
        if (
            self.receipt.challenge.state is not expected[0]
            or self.receipt.challenge.invalidation_code is not expected[1]
        ):
            raise TypeError("presenter-decision receipt does not match its persistence state.")

    def __repr__(self) -> str:
        return f"<Computer challenge presenter-decision state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


class ComputerExecutionDuplicateClassification(StrEnum):
    ABSENT = "absent"
    CONFLICT = "conflict"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionHttpIdempotency:
    scope: CommandIdempotencyScope
    idempotency_key: str
    request_digest: str
    now: str
    expires_at: str

    def __post_init__(self) -> None:
        if type(self.scope) is not CommandIdempotencyScope:
            raise TypeError("HTTP idempotency scope is invalid.")
        for field_name in (
            "command_name",
            "command_origin",
            "authority_scope",
        ):
            if type(getattr(self.scope, field_name)) is not str:
                raise TypeError("HTTP idempotency scope is invalid.")
        for field_name in (
            "profile_namespace",
            "caller_plugin_id",
            "capability_name",
            "requested_provider_id",
        ):
            value = getattr(self.scope, field_name)
            if value is not None and type(value) is not str:
                raise TypeError("HTTP idempotency scope is invalid.")
        for field_name in ("idempotency_key", "request_digest", "now", "expires_at"):
            if type(getattr(self, field_name)) is not str:
                raise TypeError("HTTP idempotency input is invalid.")
        scope = CommandIdempotencyScope(
            command_name=self.scope.command_name,
            command_origin=self.scope.command_origin,
            authority_scope=self.scope.authority_scope,
            profile_namespace=self.scope.profile_namespace,
            caller_plugin_id=self.scope.caller_plugin_id,
            capability_name=self.scope.capability_name,
            requested_provider_id=self.scope.requested_provider_id,
        )
        idempotency_key = validate_idempotency_key(self.idempotency_key)
        request_digest = validate_digest(self.request_digest)
        now, now_value = _canonical_timestamp("now", self.now)
        expires_at, expires_at_value = _canonical_timestamp(
            "expires_at",
            self.expires_at,
        )
        if expires_at_value <= now_value:
            raise ValueError("HTTP idempotency expiry must be later than now.")
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "idempotency_key", idempotency_key)
        object.__setattr__(self, "request_digest", request_digest)
        object.__setattr__(self, "now", now)
        object.__setattr__(self, "expires_at", expires_at)

    def __repr__(self) -> str:
        return "<Computer execution HTTP idempotency input redacted>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionDuplicateClassificationResult:
    classification: ComputerExecutionDuplicateClassification
    record: CommandIdempotencyRecord | None
    inspection: ComputerExecutionOperationInspection | None

    def __post_init__(self) -> None:
        if type(self.classification) is not ComputerExecutionDuplicateClassification:
            raise TypeError("duplicate classification is invalid.")
        if self.classification is ComputerExecutionDuplicateClassification.ABSENT:
            if self.record is not None or self.inspection is not None:
                raise TypeError("an absent classification cannot carry durable evidence.")
        elif self.classification is ComputerExecutionDuplicateClassification.CONFLICT:
            if type(self.record) is not CommandIdempotencyRecord or self.inspection is not None:
                raise TypeError("a conflict requires only its existing idempotency record.")
        elif (
            type(self.record) is not CommandIdempotencyRecord
            or type(self.inspection) is not ComputerExecutionOperationInspection
        ):
            raise TypeError("a duplicate requires exact durable operation evidence.")

    def __repr__(self) -> str:
        return f"<Computer execution duplicate classification state={self.classification.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


class ComputerExecutionT1PersistenceState(StrEnum):
    WRITTEN = "written"
    EXPIRED = "expired"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT1WriteReceipt:
    challenge: ComputerSupervisedChallenge
    authority: ComputerSupervisedAuthority
    intent_fact: ComputerExecutionIntentFact
    intent_event: Event
    operation: ComputerExecutionOperationRecord
    idempotency_reservation: CommandIdempotencyRecord | None

    def __repr__(self) -> str:
        return "<Computer execution T1 write receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT1PersistenceResult:
    state: ComputerExecutionT1PersistenceState
    receipt: ComputerExecutionT1WriteReceipt | None
    idempotency_record: CommandIdempotencyRecord | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerExecutionT1PersistenceState:
            raise TypeError("T1 persistence state is invalid.")
        if self.state is ComputerExecutionT1PersistenceState.WRITTEN:
            if type(self.receipt) is not ComputerExecutionT1WriteReceipt:
                raise TypeError("written T1 state requires one write receipt.")
            if self.idempotency_record is not None:
                raise TypeError("written T1 state cannot carry duplicate evidence.")
        elif self.state is ComputerExecutionT1PersistenceState.EXPIRED:
            if self.receipt is not None or self.idempotency_record is not None:
                raise TypeError("expired T1 state cannot carry write or duplicate evidence.")
        elif (
            self.receipt is not None
            or type(self.idempotency_record) is not CommandIdempotencyRecord
        ):
            raise TypeError("non-written T1 state requires existing idempotency evidence.")

    def __repr__(self) -> str:
        return f"<Computer execution T1 persistence state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT1Confirmation:
    receipt: ComputerExecutionT1WriteReceipt
    inspection: ComputerExecutionOperationInspection

    def __repr__(self) -> str:
        return "<Computer execution T1 confirmation>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT2WriteReceipt:
    t1: ComputerExecutionT1Confirmation
    terminal_fact: ComputerExecutionTerminalFact
    terminal_event: Event
    operation: ComputerExecutionOperationRecord
    completed_idempotency: CommandIdempotencyRecord | None

    def __repr__(self) -> str:
        return "<Computer execution T2 write receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT2Confirmation:
    receipt: ComputerExecutionT2WriteReceipt
    inspection: ComputerExecutionOperationInspection

    def __repr__(self) -> str:
        return "<Computer execution T2 confirmation>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


def _canonical_timestamp(field_name: str, value: str) -> tuple[str, datetime]:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a canonical UTC timestamp.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError(f"{field_name} must be a canonical UTC timestamp.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError(f"{field_name} must be a canonical UTC timestamp.")
    return value, parsed
