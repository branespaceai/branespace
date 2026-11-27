"""Explicit canonical ceremony audit using the same reducer as online writes."""

from types import SimpleNamespace

from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
    REQUEST_SCHEMA,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.reducer import (
    CeremonyReducer,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    EFFECT_OPERATION_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    operation_authority,
    replay_approval_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAUTH_AUTHORIZATION_RELATION,
    OAUTH_OPERATION_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
)


def replay_ceremony(journal, authorization_id, *, repair=False, fold_factory=None, prefetch=None):
    snapshot, _, facts = _reconstruct(
        journal, authorization_id, repair=repair, fold_factory=fold_factory, prefetch=prefetch
    )
    return snapshot, facts


def read_ceremony_state(journal, authorization_id, *, repair=False, prefetch=None):
    """Full canonical inventory for an owned append audit, with identical validation."""
    _, state, _ = _reconstruct(
        journal, authorization_id, repair=repair, fold_factory=None, prefetch=prefetch
    )
    return state


def _reconstruct(journal, authorization_id, *, repair, fold_factory, prefetch):
    identity(authorization_id)
    facts = journal._facts(authorization_id)
    if not facts:
        return None, None, ()
    graph = journal._graph.for_replay()
    fold = None if fold_factory is None else fold_factory(journal, authorization_id)
    factory = getattr(journal, "_history_dependencies", None)
    dependencies = journal if factory is None else factory(facts)
    if fold is not None:
        dependencies = fold.dependencies_for(dependencies)
        journal = getattr(fold, "journal", journal)
    resumed = None if fold is None else fold.restore(dependencies, facts)
    start, state = (0, None) if resumed is None else resumed
    reducer = CeremonyReducer(
        authorization_id,
        rules=journal,
        dependencies=SimpleNamespace(
            _reservation=dependencies._reservation,
            _effect_reservation_ids=dependencies._effect_reservation_ids,
            _require_refresh_grant=dependencies._require_refresh_grant,
            _require_single_identity=dependencies._require_single_identity
            if fold is None
            else lambda operation: fold.identity(dependencies, operation),
        ),
        graph=graph,
        state=state,
        operation_replay=replay_operation_event,
        approval_replay=replay_approval_event,
        authority=operation_authority,
    )
    if start and reducer.last_event != facts[start - 1]:
        raise AuthorizationCeremonyUnavailable
    for event in facts[start:]:
        reducer.apply(event)
    checkpoint = None if fold is None else fold.capture(reducer.state(), len(facts))
    if prefetch is not None:
        disconnect_ids = tuple(
            item.request["subject_id"] for item in reducer.disconnects.items.values()
        )
        prefetch(
            graph,
            branes=(
                authorization_id,
                *reducer.operations,
                *(a.payload["approval_id"] for a in reducer.approvals.values()),
                *reducer.effects.effects,
                *reducer.custody.items,
                *disconnect_ids,
            ),
            relations=(
                (authorization_id, OAUTH_AUTHORIZATION_RELATION),
                *((key, OAUTH_OPERATION_RELATION) for key in reducer.operations),
                *((key, EFFECT_OPERATION_RELATION) for key in reducer.effects.effects),
                *((key, f"{REQUEST_SCHEMA}.authorization") for key in disconnect_ids),
            ),
            repair=repair,
        )
    snapshot = reducer.finish(repair=repair)
    if fold is not None:
        fold.publish(checkpoint)
    return snapshot, reducer.state(), facts
