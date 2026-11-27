"""Selected-owner raw Run facts behind complete committed-change evidence.

No decision, callback, native handle or object-store content is retained. The
existing selected owner accounts for both pending and published payloads, and
clears them at closure. Cold candidates publish only after native read cleanup.
"""

from dataclasses import replace

from branespace.data_layer.common.transactions.fact_readers import (
    installed_fact_components,
)
from branespace.data_layer.common.transactions.fact_retention import (
    FactNamespace,
    FunctionToolFactKey,
    FunctionToolFactValue,
)
from branespace.data_layer.common.transactions.observations import detached
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChanges
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_ACQUISITION_KEY = "00000000-0000-0000-0000-000000000000"


def fact_key(request):
    request = detached(request)
    if request.context is not None:
        request = replace(
            request, context=replace(request.context, acquisition_id=_ACQUISITION_KEY)
        )
    return FunctionToolFactKey(replace(request, acquisition_id=_ACQUISITION_KEY))


def _with_request(facts, request):
    context = None if facts.context is None else replace(facts.context, request=request.context)
    return replace(facts, request=request, context=context)


def known_facts(provider, request, *, dialect):
    """Return private backing plus its owner coordinates, without any SQL."""
    attribute = {"mysql": "resources", "sqlserver": "connections"}.get(
        dialect,
        "connection_owner",
    )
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
    """Pure comparison after the fresh probe and its physical cleanup succeed."""
    retention, namespace, key, fact = known
    if (
        observation.history != request.history
        or observation.revision != namespace.revision
        or observed_namespace != namespace
        or type(clock) is not type(fact.value.clock)
        or type(clock) is tuple
        and clock[0] != fact.value.clock[0]
    ):
        retention._discard(namespace, key)
        raise TransactionScopeError("Selected Run retained facts changed storage coordinates.")
    head = FunctionToolFactValue(clock, fact.value.facts).head
    if len(head) != len(fact.head) or any(a < b for a, b in zip(head, fact.head, strict=True)):
        retention._discard(namespace, key)
        raise TransactionScopeError("Selected Run committed-change evidence regressed.")
    if clock != fact.value.clock:
        retention._discard(namespace, key)
        return None
    if (
        observation.cursor != fact.value.facts.profile_changes.cursor
        or observation.cursor != fact.value.facts.runtime_changes.cursor
        or fact.value.facts.context is not None
        and any(
            changes.cursor != observation.cursor
            for changes in fact.value.facts.context.authority.runtime_changes
        )
    ):
        retention._discard(namespace, key)
        raise TransactionScopeError("Selected Run clock contradicts its canonical event head.")
    # The lookup already detached the complete DTO. Fresh provenance is supplied
    # only for this acquisition; every host authority validator still runs.
    return _with_request(fact.value.facts, detached(request))


def discard(known):
    retention, namespace, key, _ = known
    retention._discard(namespace, key)


def retained_model_facts(session, provider, request, clock, *, dialect):
    """Reuse the model subset against this fixed acquisition's existing clock.

    The context selectors remain separate; a missing combined cache entry does
    not justify reloading unchanged model facts. Nothing leaves the enclosing
    native scope before its original cleanup succeeds.
    """
    scope = getattr(session, "_fact_retention_scope", None)
    if scope is None or clock is None:
        return None
    known = known_facts(provider, request, dialect=dialect)
    if known is None:
        return None
    return current_facts(
        known,
        request,
        session.transactions._storage_phase.observation,
        scope.namespace,
        clock,
    )


def remember(session, request, facts, clock, *, observation=None):
    scope = getattr(session, "_fact_retention_scope", None)
    if scope is not None and clock is not None:
        key = fact_key(request)
        value = FunctionToolFactValue(clock, _with_request(facts, key.request))
        scope.remember(key, value.head, value)
        phase = session.transactions._storage_phase
        head = (
            observation if observation is not None else None if phase is None else phase.observation
        )
        _remember_returned_profile_head(scope, key, value, head)


def _remember_returned_profile_head(scope, key, value, observation):
    """The same snapshot also proves its exact head-to-itself empty interval.

    This additional exact selector remains charged to the existing owner and
    publishes only after native cleanup. It does not replace the original read
    witness or skip the fresh complete-clock probe on subsequent acquisition.
    """
    facts = value.facts
    head = facts.profile_changes.cursor
    if (
        key.request.profile_cursor == head
        or facts.profile_changes.invalidate_all
        or facts.runtime_changes.invalidate_all
        or head != facts.runtime_changes.cursor
        or observation is None
        or head != observation.cursor
    ):
        return
    advanced = replace(key.request, profile_cursor=head)
    advanced_key = FunctionToolFactKey(advanced)
    advanced_value = FunctionToolFactValue(
        value.clock,
        replace(
            facts,
            request=advanced,
            profile_changes=ProfilePreparationChanges(head, frozenset(), False, None),
        ),
    )
    scope.remember(advanced_key, advanced_value.head, advanced_value)
