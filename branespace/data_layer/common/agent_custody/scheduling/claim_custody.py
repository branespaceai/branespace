"""One issued claim acquisition bound to its original writer and native witness."""

from dataclasses import dataclass

from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.agents.scheduling.claims import ScheduleClaimFacts
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@dataclass(frozen=True, slots=True)
class _ClaimCustody:
    facts: ScheduleClaimFacts
    store: object
    connection: object
    transactions: object
    phase: object
    scope: object
    checkpoint: object
    definition: tuple


def _phase(store, scope):
    transactions = store._transactions
    phase = None if transactions is None else transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or scope is None
        or phase.scope is not scope
        or phase.session.schedules is not store
        or phase.session.transactions is not transactions
        or phase.session._connection is not store._connection
        or transactions._connection is not store._connection
    ):
        raise TransactionScopeError("Schedule claim requires its exact admitted writer.")
    phase.require_scope(scope)
    return phase


def begin(store, scope):
    store._claim_custody = None
    phase = _phase(store, scope)
    checkpoint = phase.checkpoint(scope)
    if checkpoint != phase._accepted:
        raise TransactionScopeError("Schedule claim follows unacknowledged writer changes.")
    return phase, checkpoint


def seal(store, scope, phase, checkpoint, facts, definition):
    if _phase(store, scope) is not phase or type(facts) is not ScheduleClaimFacts:
        raise TransactionScopeError("Schedule claim acquisition lost its original owner.")
    phase.require_unchanged(scope, checkpoint)
    store._claim_custody = _ClaimCustody(
        facts,
        store,
        store._connection,
        store._transactions,
        phase,
        scope,
        checkpoint,
        tuple(sorted(definition.items())),
    )
    return facts


def consume(store, scope, facts):
    issued = getattr(store, "_claim_custody", None)
    store._claim_custody = None
    phase = _phase(store, scope)
    if (
        type(issued) is not _ClaimCustody
        or issued.facts is not facts
        or issued.store is not store
        or issued.connection is not store._connection
        or issued.transactions is not store._transactions
        or issued.phase is not phase
        or issued.scope is not scope
    ):
        raise TransactionScopeError("Schedule claim facts were not issued by this exact writer.")
    phase.require_unchanged(scope, issued.checkpoint)
    return phase, dict(issued.definition)
