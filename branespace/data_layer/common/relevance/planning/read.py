"""One coherent callback-free observation of fixed and fresh planning facts.

The host first validates the fixed facts. A subsequent acquisition compares the
complete expected raw DTO before counting source material, so revocation and
changed route inputs cannot move counting ahead of host policy. Source counts
are never retained, even when all fixed Core facts have an unchanged clock.
"""

from branespace.data_layer.common.relevance.planning.retention import (
    current_facts,
    discard,
    remember,
)
from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.fact_readers import read_committed_revision
from branespace.data_layer.common.transactions.observations import detached
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance.message_source import MAX_MESSAGE_SOURCE_PAGE
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.planning_current import (
    ProjectionPlanningCurrentFacts,
    ProjectionPlanningCurrentRequest,
    ProjectionPlanningFixedFacts,
    ProjectionPlanningSourceFacts,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def acquire_projection_planning_currentness(provider, request, *, expected_fixed=None, dialect):
    if type(request) is not ProjectionPlanningCurrentRequest:
        raise ValueError("Projection planning requires exact typed selectors.")
    request = detached(request)
    request.__post_init__()
    if expected_fixed is not None:
        if type(expected_fixed) is not ProjectionPlanningFixedFacts:
            raise ValueError("Projection planning expected facts have an invalid type.")
        expected_fixed = detached(expected_fixed)
        expected_fixed.__post_init__()
        if expected_fixed.request != request:
            raise ValueError("Projection planning expected facts changed selectors.")
    history = read_history_pin(provider.expected_history, request.history)
    session = retention_scope = None
    try:
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, observed_history),
        ):
            if observed_history != request.history:
                raise TransactionScopeError("Projection planning belongs to another history.")
            retention_scope = getattr(session, "_fact_retention_scope", None)
            # This clock and every source query use this original read snapshot.
            # A separately completed probe cannot admit facts into this snapshot.
            clock = (
                read_committed_revision(session, dialect=dialect)
                if retention_scope is not None
                else None
            )
            fixed = current_facts(session, request, clock)
            if fixed is None:
                fixed = _acquire_fixed(session, request, dialect=dialect)
                remember(session, request, fixed, clock)
            fixed.__post_init__()
            source = None
            if expected_fixed is not None and fixed == expected_fixed:
                source = _acquire_source(session, request, fixed)
            result = ProjectionPlanningCurrentFacts(fixed, source)
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionScopeError("Projection planning cleanup is unconfirmed.")
        return detached(result)
    except BaseException:
        discard(retention_scope, request)
        raise


def _acquire_fixed(session, request, *, dialect):
    from branespace.data_layer.common.relevance.planning.components import acquire_fixed_payload

    authority, activations, operation, promoted = acquire_fixed_payload(
        session,
        request,
        dialect=dialect,
    )
    durable, frozen, job, abandoned = (
        operation[name] for name in ("durable", "frozen", "job", "abandoned")
    )
    default = connection = None
    if request.connection_type_id is not None:
        default = session.connections.get_global_default(request.connection_type_id)
        if default is not None:
            connection = session.connections.get(default.connection_id)
    return ProjectionPlanningFixedFacts(
        request,
        authority,
        activations,
        durable,
        frozen,
        job,
        promoted,
        abandoned,
        default,
        connection,
    )


def _acquire_source(session, request, fixed):
    session.require_coherent_read()
    identity = fixed.authority.identity
    if (
        identity is None
        or PrincipalScope(
            identity.principal_id,
            identity.private_space_id,
        )
        != request.principal
    ):
        raise CoreStorageUnavailable("Projection planning personal source changed.")
    messages = conversations = growth = capabilities = ()
    if request.message_source:
        revision, event_sequence = session.relevance_messages.current_revision()
        counts = (session.relevance_messages.count(),)
        if request.messages is not None:
            messages = tuple(
                (identity, session.relevance_messages.get(identity))
                for identity in request.messages.message_ids
            )
            conversations = tuple(
                (identity, session.conversations.get_private_session(identity, request.principal))
                for identity in sorted(
                    {value.conversation_id for _, value in messages if value is not None}
                )
            )
            after = request.messages.growth_after_revision
            if after is not None and 0 < revision - after <= MAX_MESSAGE_SOURCE_PAGE:
                growth = session.relevance_messages.list_changes(
                    after_revision=after,
                    through_revision=revision,
                    limit=MAX_MESSAGE_SOURCE_PAGE,
                )
            capabilities = session.message_vectors.native_index_capabilities()
    else:
        records = session.domain_records.for_private_scope(request.principal)
        revision, event_sequence = records.corpus_revision()
        counts = records.count_active_records_for_declarations(
            declaring_plugin_id=request.record.authorization.payload["source_plugin_id"],
            declaration_identities=request.declaration_identities,
            expected_corpus_revision=revision,
        )
    session.require_coherent_read()
    return ProjectionPlanningSourceFacts(
        revision,
        event_sequence,
        counts,
        messages,
        conversations,
        growth,
        capabilities,
    )
