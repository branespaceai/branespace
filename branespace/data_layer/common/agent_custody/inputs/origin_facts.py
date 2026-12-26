"""Exact metadata and historical facts for native origin custody."""

import json

from branespace.kernel.domain.agents.runs.managed_execution import (
    ORIGIN_CUSTODY_BRANE_TYPE,
    ORIGIN_CUSTODY_CHANGED,
    ORIGIN_CUSTODY_CONTEXT_RELATION,
    ORIGIN_CUSTODY_SOURCE,
    OriginAttemptCustody,
    OriginAttemptPreparation,
    OriginCustodyError,
    require_origin_custody_transition,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


def origin_context(store, preparation, local_principal_id):
    if not isinstance(preparation, OriginAttemptPreparation):
        raise OriginCustodyError("Origin preparation is invalid.")
    context = store._contexts.get(preparation.context_id, local_principal_id=local_principal_id)
    authority = preparation.binding.authority_scope
    if (
        context is None
        or context.configuration.service_origin != preparation.service_origin
        or context.remote_scope != authority.principal_scope
        or (
            (
                context.configuration.store_id,
                context.configuration.history_id,
                context.configuration.context_id,
            )
            != (authority.store_id, authority.history_id, authority.context_id)
        )
    ):
        raise OriginCustodyError("Origin custody target differs from the immutable context.")
    return context


def origin_values(custody):
    binding = custody.preparation.binding
    return {
        "custody_id": custody.custody_id,
        "context_id": custody.preparation.context_id,
        "local_principal_id": custody.local_principal_id,
        "store_id": binding.authority_scope.store_id,
        "history_id": binding.authority_scope.history_id,
        "node_id": binding.node_id,
        "operation_id": binding.operation_id,
        "attempt_id": binding.attempt_id,
        "custody_state": custody.custody_state,
        "revision": custody.revision,
        "payload_json": json.dumps(
            custody.payload(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ),
        "prepared_event_id": custody.prepared_event_id,
        "source_event_id": custody.source_event_id,
    }


def verify_origin_history(custody, first, recent):
    initial = OriginAttemptCustody.from_payload(
        first.payload, prepared_event_id=first.id, source_event_id=first.id
    )
    if (
        first.source != ORIGIN_CUSTODY_SOURCE
        or first.id != custody.prepared_event_id
        or initial.revision != 1
        or (initial.assignment is not None)
        or (initial.dispatch is not None)
        or initial.engine_entered
        or initial.model_effect_entered
        or (initial.model_start_child_id is not None)
        or initial.unknown_phases
        or (initial.custody_state != "unresolved")
        or (initial.preparation != custody.preparation)
        or (initial.context_relation_id != custody.context_relation_id)
        or (initial.local_principal_id != custody.local_principal_id)
    ):
        raise OriginCustodyError("Origin custody contradicts its preparation fact.")
    latest = recent[0]
    if (
        latest.source != ORIGIN_CUSTODY_SOURCE
        or latest.id != custody.source_event_id
        or latest.payload != custody.payload()
        or (len(recent) != min(2, custody.revision))
    ):
        raise OriginCustodyError("Origin custody projection is stale or inconsistent.")
    if custody.revision == 1:
        if latest != first:
            raise OriginCustodyError("Origin preparation is ambiguous.")
        return
    previous = OriginAttemptCustody.from_payload(
        recent[1].payload, prepared_event_id=first.id, source_event_id=recent[1].id
    )
    if (
        latest.event_type != ORIGIN_CUSTODY_CHANGED
        or recent[1].source != ORIGIN_CUSTODY_SOURCE
        or first.sequence > recent[1].sequence
    ):
        raise OriginCustodyError("Origin custody transition provenance is inconsistent.")
    require_origin_custody_transition(previous, custody)


def verified_origin_brane_event(events, brane):
    brane_event = None if brane is None else events.get_event(brane.source_event_id)
    require_brane_fact(brane, brane_event, brane_type=ORIGIN_CUSTODY_BRANE_TYPE)
    return brane_event


def verify_origin_relation(events, relations, *, custody, brane_event, before):
    if len(relations) != 1 or relations[0].id != custody.context_relation_id:
        raise OriginCustodyError("Origin custody context ownership is ambiguous.")
    relation = relations[0]
    relation_event = events.get_event(relation.source_event_id)
    require_relation_fact(
        relation,
        relation_event,
        relation_type=ORIGIN_CUSTODY_CONTEXT_RELATION,
        participants=(
            RelationParticipant(
                "context", RelationTargetType.BRANE, custody.preparation.context_id, 1
            ),
            RelationParticipant("custody", RelationTargetType.BRANE, custody.custody_id, 2),
        ),
    )
    if not brane_event.sequence < relation_event.sequence < before:
        raise OriginCustodyError("Origin custody graph causality is inconsistent.")


def decode_origin_payload(raw):
    return json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)


def read_origin_projection(store, row, custody_id, local_principal_id, *, decode):
    first = store._events(custody_id, first=True)
    recent = store._events(custody_id, first=False)
    if row is None and not first and not recent:
        return None
    if row is None or len(first) != 1 or not recent:
        raise OriginCustodyError("Origin custody projection needs repair.")
    custody = OriginAttemptCustody.from_payload(
        decode(row["payload_json"]),
        prepared_event_id=row["prepared_event_id"],
        source_event_id=row["source_event_id"],
    )
    values = store._values(custody)
    if custody.local_principal_id != local_principal_id or any(
        row[key] != value for key, value in values.items()
    ):
        raise OriginCustodyError("Origin custody projection differs from retained metadata.")
    store._context(custody.preparation, local_principal_id)
    store._history(custody, first[0], recent)
    store._graph(custody, first[0].sequence)
    return custody
