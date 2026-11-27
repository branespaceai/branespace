"""Only the typed fixed Core subset enters the existing selected fact owner."""

from branespace.data_layer.common.transactions.fact_retention import (
    ProjectionPlanningFactKey,
    ProjectionPlanningFactValue,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def current_facts(session, request, clock):
    scope = getattr(session, "_fact_retention_scope", None)
    if scope is None or clock is None:
        return None
    if scope.namespace.history != request.history:
        raise TransactionScopeError("Projection planning facts changed selected history.")
    key = ProjectionPlanningFactKey(request)
    known = scope.known(key)
    if known is None:
        return None
    value = known.value
    if type(clock) is not type(value.clock) or (
        type(clock) is tuple and clock[0] != value.clock[0]
    ):
        scope.owner._discard(scope.namespace, key)
        raise TransactionScopeError("Projection planning clock changed native coordinates.")
    head = ProjectionPlanningFactValue(clock, value.facts).head
    if len(head) != len(known.head) or any(
        observed < previous for observed, previous in zip(head, known.head, strict=True)
    ):
        scope.owner._discard(scope.namespace, key)
        raise TransactionScopeError("Projection planning committed clock regressed.")
    if clock != value.clock:
        scope.owner._discard(scope.namespace, key)
        return None
    return value.facts


def remember(session, request, facts, clock):
    scope = getattr(session, "_fact_retention_scope", None)
    if scope is not None and clock is not None:
        value = ProjectionPlanningFactValue(clock, facts)
        scope.remember(ProjectionPlanningFactKey(request), value.head, value)


def discard(scope, request):
    if scope is not None:
        scope.owner._discard(scope.namespace, ProjectionPlanningFactKey(request))
