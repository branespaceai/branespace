"""Kernel-owned operational envelope; execution remains with the operation owner."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, replace

from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.operational_failures import (
    OBSERVED,
    OPERATIONAL_FAILURE_BRANE_TYPE,
    OPERATIONAL_FAILURE_EVENT_TYPES,
    OPERATIONAL_FAILURE_SOURCE,
    RECOVERY_OPTIONS_UPDATED,
    RECOVERY_REQUESTED,
    RECOVERY_RESULT,
    RESOLVED,
    FailureEvidence,
    FailureObservation,
    OperationalFailure,
    OperationalFailureConflict,
    RecoveryClaim,
    RecoveryRequest,
    identity,
    revision,
    validate_evidence,
)
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.relations import RelationStore
from branespace.kernel.ports.substrate.status import OperationalFailureStore
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


@dataclass
class OperationalFailureService:
    store: OperationalFailureStore
    events: EventAppender
    branes: BraneStore
    relations: RelationStore
    transactions: ScopedTransactionManager

    def list_active_failures(
        self,
        *,
        limit: int = 50,
        after: str = "",
    ) -> tuple[OperationalFailure, ...]:
        self.store.require_ready()
        return self.store.list_active(limit=limit, after=after)

    def get_failure(self, failure_id: str) -> OperationalFailure | None:
        self.store.require_ready()
        return self.store.get(failure_id)

    def observe_failure(
        self,
        observation: FailureObservation,
        *,
        scope: TransactionScope,
    ) -> OperationalFailure:
        self.transactions.require_active(scope)
        self.store.require_ready()
        receipt = self.store.observation_receipt(observation.receipt_id)
        if receipt is not None:
            current = self.store.get_active(observation.problem_key)
            # A new owner implementation can add explicit recovery without
            # manufacturing a new failure or changing its uncertain outcome.
            if (
                current is not None
                and current.failure_id == receipt.failure_id
                and current.evidence == observation.evidence
                and current.actions != observation.actions
            ):
                return self._record(
                    RECOVERY_OPTIONS_UPDATED,
                    current,
                    observation=replace(current.observation, actions=observation.actions),
                )
            return receipt
        current = self.store.get_active(observation.problem_key)
        previous = self.store.latest(observation.problem_key) if current is None else None
        if current is not None:
            if (current.plugin_id, current.operation, current.scope_id) != (
                observation.plugin_id,
                observation.operation,
                observation.scope_id,
            ):
                raise OperationalFailureConflict("operational problem identity changed")
            if current.outcome == "outcome_unknown":
                observation = replace(observation, outcome="outcome_unknown")
        return self._record(
            OBSERVED,
            current,
            observation=observation,
            failure_id=str(uuid.uuid4()) if current is None else current.failure_id,
            previous_failure_id=None if previous is None else previous.failure_id,
            receipt_id=observation.receipt_id,
        )

    def request_recovery(
        self,
        *,
        failure_id: str,
        expected_revision: int,
        action_id: str,
        request_id: str,
        operation_id: str,
        scope: TransactionScope,
    ) -> RecoveryClaim:
        self.transactions.require_active(scope)
        self.store.require_ready()
        for value in (failure_id, action_id, request_id, operation_id):
            identity(value)
        previous = self.store.request(request_id)
        if previous is not None:
            if (
                previous.failure_id != failure_id
                or previous.expected_revision != expected_revision
                or previous.action.action_id != action_id
                or previous.operation_id != operation_id
            ):
                raise OperationalFailureConflict("recovery request identity was reused")
            return RecoveryClaim(previous, claimed=False)
        current = self._current(failure_id, expected_revision)
        action = next((item for item in current.actions if item.action_id == action_id), None)
        if action is None:
            raise OperationalFailureConflict("recovery action is unavailable")
        if current.last_request is not None and current.last_request.status == "pending":
            raise OperationalFailureConflict("recovery request is already pending")
        if current.outcome == "outcome_unknown" and action.mode not in {"reconcile", "abandon"}:
            raise OperationalFailureConflict("unknown outcomes cannot be retried")
        request = RecoveryRequest(
            request_id=request_id,
            failure_id=failure_id,
            expected_revision=expected_revision,
            observation_revision=current.observation_revision,
            action=action,
            operation_id=operation_id,
        )
        self._record(RECOVERY_REQUESTED, current, request=request)
        return RecoveryClaim(request, claimed=True)

    def record_recovery_result(
        self,
        *,
        request_id: str,
        status: str,
        evidence: tuple[FailureEvidence, ...],
        scope: TransactionScope,
        resolves: bool = False,
        reconciles: bool = False,
    ) -> OperationalFailure:
        self.transactions.require_active(scope)
        self.store.require_ready()
        validate_evidence(evidence)
        request = self.store.request(request_id)
        if request is None:
            raise OperationalFailureConflict("recovery request is unknown")
        if (
            type(resolves) is not bool
            or type(reconciles) is not bool
            or (resolves and status != "succeeded")
            or (reconciles and status != "succeeded")
        ):
            raise ValueError("only proved successful recovery can resolve a failure")
        current = self.store.get(request.failure_id)
        if current is None:
            raise OperationalFailureConflict("operational failure is unknown")
        if request.status != "pending":
            if request.status == status and request.evidence == evidence:
                return current
            if not (reconciles and request.status == "outcome_unknown"):
                raise OperationalFailureConflict("recovery already has a result")
        applies = (
            resolves
            and current.active
            and current.observation_revision == request.observation_revision
            and request.action in current.actions
            and current.last_request is not None
            and current.last_request.request_id == request_id
        )
        result = replace(request, status=status, evidence=evidence, resolution_applied=applies)
        observation = current.observation
        if status == "outcome_unknown":
            observation = replace(observation, outcome="outcome_unknown")
        return self._record(
            RECOVERY_RESULT,
            current,
            observation=observation,
            request=result,
            active=current.active and not applies,
            evidence=evidence,
        )

    def resolve_failure(
        self,
        *,
        failure_id: str,
        expected_revision: int,
        evidence: tuple[FailureEvidence, ...],
        scope: TransactionScope,
    ) -> OperationalFailure:
        self.transactions.require_active(scope)
        self.store.require_ready()
        validate_evidence(evidence)
        current = self._current(failure_id, expected_revision)
        if current.last_request is not None and current.last_request.status in (
            "pending",
            "outcome_unknown",
        ):
            raise OperationalFailureConflict("recovery outcome still requires settlement")
        return self._record(RESOLVED, current, active=False, evidence=evidence)

    def _current(self, failure_id: str, expected_revision: int) -> OperationalFailure:
        revision(expected_revision, minimum=1)
        current = self.store.get(failure_id)
        if current is None or not current.active or current.revision != expected_revision:
            raise OperationalFailureConflict("operational failure changed; refresh its status")
        return current

    def _record(
        self,
        event_type: str,
        current: OperationalFailure | None,
        *,
        observation: FailureObservation | None = None,
        failure_id: str | None = None,
        previous_failure_id: str | None = None,
        receipt_id: str | None = None,
        request: RecoveryRequest | None = None,
        active: bool = True,
        evidence: tuple[FailureEvidence, ...] = (),
    ) -> OperationalFailure:
        observation = observation or current.observation
        event = self.events.append(
            event_type=event_type,
            source=OPERATIONAL_FAILURE_SOURCE,
            actor_id=None,
            payload={
                "schema_version": 1,
                "failure_id": failure_id if current is None else current.failure_id,
                "revision": 1 if current is None else current.revision + 1,
                "observation_revision": (
                    1
                    if current is None
                    else current.observation_revision + (event_type == OBSERVED)
                ),
                "observation": observation.payload(),
                "active": active,
                "previous_failure_id": (
                    previous_failure_id if current is None else current.previous_failure_id
                ),
                "request": None if request is None else request.payload(),
                "receipt_id": receipt_id,
                "evidence": [
                    {**asdict(item), "target_type": item.target_type.value} for item in evidence
                ],
            },
        )
        failure = failure_from_event(event, current)
        project_failure_links(event, failure, self.branes, self.relations)
        self.store.put(failure, event=event, request=request, receipt_id=receipt_id)
        return failure


def failure_from_event(event: Event, current: OperationalFailure | None) -> OperationalFailure:
    """Validate a closed canonical event before constructing its projection."""
    payload = event.payload
    if (
        event.source != OPERATIONAL_FAILURE_SOURCE
        or event.event_type not in OPERATIONAL_FAILURE_EVENT_TYPES
        or set(payload)
        != {
            "schema_version",
            "failure_id",
            "revision",
            "observation_revision",
            "observation",
            "active",
            "previous_failure_id",
            "request",
            "receipt_id",
            "evidence",
        }
        or payload["schema_version"] != 1
        or payload["revision"] != (1 if current is None else current.revision + 1)
        or (current is None and event.event_type != OBSERVED)
        or (current is not None and not current.active)
    ):
        raise ValueError("operational event history is inconsistent")
    observation = FailureObservation.from_payload(payload["observation"])
    if current is not None and (
        payload["failure_id"] != current.failure_id
        or payload["previous_failure_id"] != current.previous_failure_id
        or (
            observation.problem_key,
            observation.plugin_id,
            observation.operation,
            observation.scope_id,
        )
        != (current.problem_key, current.plugin_id, current.operation, current.scope_id)
    ):
        raise ValueError("operational event changed immutable identity")
    expected_observation = (
        1 if current is None else current.observation_revision + (event.event_type == OBSERVED)
    )
    if payload["observation_revision"] != expected_observation:
        raise ValueError("operational observation history is inconsistent")
    request = (
        None if payload["request"] is None else RecoveryRequest.from_payload(payload["request"])
    )
    proof = tuple(FailureEvidence(**item) for item in payload["evidence"])
    if event.event_type == OBSERVED:
        if payload["receipt_id"] != observation.receipt_id or request is not None or proof:
            raise ValueError("operational observation event is invalid")
    elif payload["receipt_id"] is not None:
        raise ValueError("operational receipt is invalid")
    if event.event_type == RECOVERY_OPTIONS_UPDATED and (
        request is not None
        or proof
        or current is None
        or observation == current.observation
        or replace(observation, actions=current.actions) != current.observation
    ):
        raise ValueError("operational recovery options event is invalid")
    if event.event_type in (RECOVERY_REQUESTED, RECOVERY_RESULT):
        if request is None or request.failure_id != payload["failure_id"]:
            raise ValueError("operational request event is invalid")
        if event.event_type == RECOVERY_REQUESTED and (
            request.status != "pending"
            or request.expected_revision != current.revision
            or request.observation_revision != current.observation_revision
            or request.action not in current.actions
            or (current.last_request is not None and current.last_request.status == "pending")
            or (
                current.outcome == "outcome_unknown"
                and request.action.mode not in {"reconcile", "abandon"}
            )
        ):
            raise ValueError("operational recovery admission history is invalid")
        if event.event_type == RECOVERY_RESULT and (
            request.status == "pending"
            or proof != request.evidence
            or current.last_request is None
            or replace(request, status="pending", evidence=(), resolution_applied=False)
            != replace(
                current.last_request, status="pending", evidence=(), resolution_applied=False
            )
            or current.last_request.status not in ("pending", "outcome_unknown")
            or (current.last_request.status == "outcome_unknown" and request.status != "succeeded")
            or (
                request.resolution_applied
                and (
                    request.observation_revision != current.observation_revision
                    or request.action not in current.actions
                )
            )
        ):
            raise ValueError("operational recovery result history is invalid")
    elif request is not None:
        raise ValueError("operational event has an unexpected recovery request")
    if event.event_type == RESOLVED:
        validate_evidence(proof)
    expected_active = not (
        event.event_type == RESOLVED or (request is not None and request.resolution_applied)
    )
    if payload["active"] is not expected_active:
        raise ValueError("operational resolution history is invalid")
    return OperationalFailure(
        failure_id=payload["failure_id"],
        observation=observation,
        revision=payload["revision"],
        observation_revision=expected_observation,
        active=payload["active"],
        previous_failure_id=payload["previous_failure_id"],
        first_observed_at=event.created_at if current is None else current.first_observed_at,
        last_observed_at=(
            event.created_at if event.event_type == OBSERVED else current.last_observed_at
        ),
        event_id=event.id,
        event_sequence=event.sequence,
        last_request=request or (None if current is None else current.last_request),
    )


def project_failure_links(
    event: Event,
    failure: OperationalFailure,
    branes: BraneStore,
    relations: RelationStore,
) -> None:
    """Recreate substrate identity and typed evidence links without executing providers."""
    brane = branes.get_brane(failure.failure_id)
    if brane is None:
        branes.create_brane(
            brane_id=failure.failure_id,
            brane_type=OPERATIONAL_FAILURE_BRANE_TYPE,
            source_event_id=event.id,
        )
    elif brane.brane_type != OPERATIONAL_FAILURE_BRANE_TYPE:
        raise ValueError("operational failure identity belongs to another brane type")
    evidence = list(failure.evidence)
    evidence.extend(FailureEvidence(**item) for item in event.payload["evidence"])
    evidence.append(FailureEvidence(RelationTargetType.PLUGIN, failure.plugin_id))
    if failure.previous_failure_id:
        evidence.append(FailureEvidence(RelationTargetType.BRANE, failure.previous_failure_id))
    seen = {(RelationTargetType.BRANE, failure.failure_id)}
    for item in evidence:
        target = (item.target_type, item.target_id)
        if target in seen:
            continue
        seen.add(target)
        relation_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"{event.id}:{item.target_type}:{item.target_id}")
        )
        if relations.get_relation(relation_id) is None:
            relations.create_relation(
                relation_id=relation_id,
                relation_type="core.operational_failure.evidence",
                source_event_id=event.id,
                participants=(
                    RelationParticipant("failure", RelationTargetType.BRANE, failure.failure_id, 1),
                    RelationParticipant("evidence", item.target_type, item.target_id, 2),
                ),
            )
