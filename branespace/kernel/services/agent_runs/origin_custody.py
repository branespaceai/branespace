"""Durable origin custody without a competing remote execution history.

All results are tentative until caller commit/readback. Nothing here executes,
retries or resumes work. Unknown observations preserve references and block new
effects until a separately admitted inspection workflow establishes authority.
"""

from dataclasses import replace

from branespace.kernel.domain.agents.runs.managed_execution import (
    ORIGIN_CUSTODY_BRANE_TYPE,
    ORIGIN_CUSTODY_CHANGED,
    ORIGIN_CUSTODY_CONTEXT_RELATION,
    ORIGIN_CUSTODY_PREPARED,
    ORIGIN_CUSTODY_SOURCE,
    ORIGIN_UNKNOWN_PHASES,
    OriginAttemptAssignment,
    OriginAttemptCustody,
    OriginAttemptPreparation,
    OriginCustodyError,
    OriginModelDispatchObservation,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.agents.origin_attempts import (
    OriginAttemptStore,
    OriginCustodyDispositionOwner,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class OriginAttemptCustodyRegistry:
    def __init__(
        self,
        *,
        attempts: OriginAttemptStore,
        registry: BraneRegistryService,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ):
        self._attempts, self._registry = attempts, registry
        self._events, self._transactions = events, transactions

    def record_prepared(
        self,
        preparation: OriginAttemptPreparation,
        *,
        local_principal_id: str,
        vault_confirmed: bool,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        """Trusted app supplies vault readback; network callers cannot assert it."""
        self._transactions.require_active(scope)
        if type(vault_confirmed) is not bool:
            raise OriginCustodyError("Origin vault observation is invalid.")
        self._attempts.require_new_work(preparation, local_principal_id=local_principal_id)
        current = self._attempts.find_attempt(preparation, local_principal_id=local_principal_id)
        if current is not None:
            if current.preparation != preparation:
                raise OriginCustodyError("Origin attempt already has different custody.")
            return current
        brane = self._registry.create_brane_in_current_transaction(
            scope=scope, brane_type=ORIGIN_CUSTODY_BRANE_TYPE, actor_id=actor_id
        )
        relation = self._registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=ORIGIN_CUSTODY_CONTEXT_RELATION,
            participants=(
                RelationParticipant("context", RelationTargetType.BRANE, preparation.context_id, 1),
                RelationParticipant("custody", RelationTargetType.BRANE, brane.id, 2),
            ),
            actor_id=actor_id,
        )
        payload = {
            "custody_id": brane.id,
            "context_relation_id": relation.id,
            "local_principal_id": local_principal_id,
            "preparation": preparation.payload(),
            "assignment": None,
            "dispatch": None,
            "vault_confirmed": vault_confirmed,
            "engine_entered": False,
            "model_effect_entered": False,
            "model_start_child_id": None,
            "unknown_phases": [],
            "custody_state": "unresolved",
            "revision": 1,
        }
        event = self._events.append(
            event_type=ORIGIN_CUSTODY_PREPARED,
            source=ORIGIN_CUSTODY_SOURCE,
            actor_id=actor_id,
            payload=payload,
        )
        custody = OriginAttemptCustody.from_payload(
            payload, prepared_event_id=event.id, source_event_id=event.id
        )
        self._attempts.create(custody, scope=scope)
        return custody

    def confirm_vault(
        self,
        custody_id: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        if current.vault_confirmed:
            return current
        return self._write(current, actor_id, scope, vault_confirmed=True)

    def assign(
        self,
        custody_id: str,
        assignment: OriginAttemptAssignment,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        """Caller has verified the authenticated exact central acceptance receipt."""
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        if current.unknown_phases or not current.vault_confirmed:
            raise OriginCustodyError("Uncertain submission requires explicit canonical inspection.")
        if current.assignment is not None:
            if current.assignment == assignment:
                return current
            raise OriginCustodyError("Origin assignment is immutable.")
        return self._write(current, actor_id, scope, assignment=assignment)

    def mark_engine_entered(
        self,
        custody_id: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        self._new_effect(current)
        if current.engine_entered or current.assignment is None:
            raise OriginCustodyError("Origin Engine entry cannot be repeated or unassigned.")
        return self._write(current, actor_id, scope, engine_entered=True)

    def mark_model_start_requested(
        self,
        custody_id: str,
        child_id: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        self._new_effect(current)
        if not current.engine_entered or current.model_start_child_id is not None:
            raise OriginCustodyError(
                "Origin model start cannot be repeated or precede Engine entry."
            )
        return self._write(current, actor_id, scope, model_start_child_id=child_id)

    def record_model_dispatch(
        self,
        custody_id: str,
        dispatch: OriginModelDispatchObservation,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        if current.dispatch is not None:
            if current.dispatch == dispatch:
                return current
            raise OriginCustodyError("Origin model dispatch observation is immutable.")
        if "model_start" in current.unknown_phases:
            raise OriginCustodyError("Uncertain model start requires canonical inspection.")
        return self._write(current, actor_id, scope, dispatch=dispatch)

    def mark_model_effect_entered(
        self,
        custody_id: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        """Commit immediately before the physical membrane; this is not an effect result."""
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        self._new_effect(current)
        if current.model_effect_entered or current.dispatch is None:
            raise OriginCustodyError("Origin model effect entry cannot be repeated or unobserved.")
        return self._write(current, actor_id, scope, model_effect_entered=True)

    def observe_unknown(
        self,
        custody_id: str,
        phase: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        if type(phase) is not str or phase not in ORIGIN_UNKNOWN_PHASES:
            raise OriginCustodyError("Origin transport observation is unsupported.")
        if (
            (phase == "submission" and current.assignment is not None)
            or (
                phase == "model_start"
                and (current.model_start_child_id is None or current.dispatch is not None)
            )
            or (phase in {"evidence", "engine_result"} and not current.engine_entered)
        ):
            raise OriginCustodyError("Origin observation has no matching phase.")
        if phase in current.unknown_phases:
            return current
        return self._write(
            current, actor_id, scope, unknown_phases=tuple(sorted((*current.unknown_phases, phase)))
        )

    def settle(
        self,
        custody_id: str,
        *,
        owner: OriginCustodyDispositionOwner,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        return self._dispose(
            custody_id, owner, "settled", local_principal_id, expected_revision, actor_id, scope
        )

    def dispose(
        self,
        custody_id: str,
        *,
        owner: OriginCustodyDispositionOwner,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> OriginAttemptCustody:
        return self._dispose(
            custody_id, owner, "disposed", local_principal_id, expected_revision, actor_id, scope
        )

    def _dispose(
        self, custody_id, owner, state, local_principal_id, expected_revision, actor_id, scope
    ):
        current = self._current(custody_id, local_principal_id, expected_revision, scope)
        if state == "settled" and current.assignment is None:
            raise OriginCustodyError("Unassigned custody has no canonical settlement.")
        owner.require_disposition(current, disposition=state, scope=scope)
        return self._write(current, actor_id, scope, custody_state=state)

    def _current(self, custody_id, local_principal_id, expected_revision, scope):
        self._transactions.require_active(scope)
        current = self._attempts.get(custody_id, local_principal_id=local_principal_id)
        if (
            current is None
            or type(expected_revision) is not int
            or current.revision != expected_revision
        ):
            raise OriginCustodyError("Origin custody revision is unavailable or changed.")
        if current.custody_state != "unresolved":
            raise OriginCustodyError("Origin custody is already closed; historical facts remain.")
        return current

    def _new_effect(self, current):
        if current.unknown_phases or not current.vault_confirmed:
            raise OriginCustodyError("Uncertain origin custody cannot authorize a new effect.")
        self._attempts.require_new_work(
            current.preparation, local_principal_id=current.local_principal_id
        )

    def _write(self, current, actor_id, scope, **changes):
        updated = replace(current, revision=current.revision + 1, **changes)
        event = self._events.append(
            event_type=ORIGIN_CUSTODY_CHANGED,
            source=ORIGIN_CUSTODY_SOURCE,
            actor_id=actor_id,
            payload=updated.payload(),
        )
        updated = replace(updated, source_event_id=event.id)
        self._attempts.update(updated, expected_revision=current.revision, scope=scope)
        return updated
