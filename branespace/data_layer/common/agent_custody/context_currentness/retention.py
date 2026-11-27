"""Raw private-context observations in the existing bounded selected owner."""

from dataclasses import replace

from branespace.data_layer.common.transactions.fact_readers import (
    installed_fact_components,
)
from branespace.data_layer.common.transactions.fact_retention import (
    ContextFactKey,
    ContextFactValue,
    FactNamespace,
)
from branespace.data_layer.common.transactions.observations import detached
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_ACQUISITION_KEY = "00000000-0000-0000-0000-000000000000"


def fact_key(request):
    return ContextFactKey(replace(detached(request), acquisition_id=_ACQUISITION_KEY))


def known_facts(provider, request, *, dialect):
    attribute = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    owner = getattr(provider, attribute)
    if owner is None or provider.expected_revision is None:
        return None
    retention = owner.fact_retention
    components = retention.components(dialect, lambda: installed_fact_components(dialect))
    namespace = FactNamespace(request.history, provider.expected_revision, components.manifest)
    key = fact_key(request)
    scope = retention.scope(namespace, readonly=True)
    try:
        known = scope.known(key)
    finally:
        scope.close()
    return None if known is None else (retention, namespace, key, known)


def current_facts(known, request, observation, observed_namespace, clock):
    retention, namespace, key, fact = known
    if (
        observation.history != request.history
        or observation.revision != namespace.revision
        or observed_namespace != namespace
        or type(clock) is not type(fact.value.clock)
        or type(clock) is tuple
        and clock[0] != fact.value.clock[0]
    ):
        discard(known)
        raise TransactionScopeError("Context retained facts changed storage coordinates.")
    head = ContextFactValue(clock, fact.value.facts).head
    if len(head) != len(fact.head) or any(a < b for a, b in zip(head, fact.head, strict=True)):
        discard(known)
        raise TransactionScopeError("Context committed-change evidence regressed.")
    if clock != fact.value.clock:
        discard(known)
        return None
    changes = fact.value.facts.authority.runtime_changes
    if len(changes) != len(request.authority.runtime_cursors) or any(
        value.cursor != observation.cursor for value in changes
    ):
        discard(known)
        raise TransactionScopeError("Context clock contradicts its canonical event head.")
    return replace(fact.value.facts, request=detached(request))


def discard(known):
    retention, namespace, key, _ = known
    retention._discard(namespace, key)


def remember(session, request, facts, clock):
    scope = getattr(session, "_fact_retention_scope", None)
    if scope is not None and clock is not None:
        key = fact_key(request)
        value = ContextFactValue(clock, replace(facts, request=key.request))
        scope.remember(key, value.head, value)
