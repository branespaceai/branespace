"""Persist a new catalog operation's canonical fact and its two causal projections."""

from dataclasses import asdict
from uuid import uuid4

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets import command
from branespace.data_layer.common.agent_custody.graph_sets.catalog_bindings import (
    binding_guard_ready,
)
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.authorization_journal.resource.current_projection import (
    project_event,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import (
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    parse_connection_created_payload,
    parse_connection_updated_payload,
)
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENT_SOURCE,
    CATALOG_EVENTS,
    CATALOG_OPERATION_RELATION,
    CATALOG_OPERATION_SCHEMA_ID,
    replay_catalog_event,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.catalog_operations import CatalogPersistenceUnavailable


def reservation_participants(record, event_id, connection, grant):
    value = record.payload
    if connection.source != CONNECTION_EVENT_SOURCE:
        raise ValueError("Catalog reservation has no connection parent.")
    if connection.event_type == CONNECTION_CREATED_EVENT_TYPE:
        payload = parse_connection_created_payload(connection.payload)
    elif connection.event_type == CONNECTION_UPDATED_EVENT_TYPE:
        payload = parse_connection_updated_payload(connection.payload)
    else:
        raise ValueError("Catalog reservation connection parent is invalid.")
    if (
        payload["connection_id"] != value["connection_id"]
        or grant.source != SCOPED_PERMISSION_EVENT_SOURCE
        or grant.event_type != SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        or grant.payload != asdict(record.grant) | {"authority_scope": value["authority_scope"]}
    ):
        raise ValueError("Catalog reservation parents differ from its exact scope.")
    return (
        RelationParticipant("operation", RelationTargetType.BRANE, value["operation_id"], 1),
        RelationParticipant("connection", RelationTargetType.EVENT, connection.id, 2),
        RelationParticipant("grant", RelationTargetType.EVENT, grant.id, 3),
        RelationParticipant("reservation", RelationTargetType.EVENT, event_id, 4),
    )


def publish_reservation(store, scope, record, fact, *, dialect, implementations):
    if not binding_guard_ready(store, dialect=dialect, implementations=implementations):
        return NotImplemented
    phase = store._transactions._storage_phase
    if phase.scope is not scope or not command.original_graph_command():
        return NotImplemented
    native = _Native(dialect)
    writer = RelationProjectionWriter(store._connection, store._transactions, dialect)
    value = record.payload
    identity = value["operation_id"]
    revisions = value["connection_revision"], value["grant_event_revision"]
    query = (
        f"SELECT e.*,CASE WHEN EXISTS (SELECT 1 FROM {native.table('relations')} WHERE id={native.bind('op')}) "
        f"OR EXISTS (SELECT 1 FROM {native.table('branes')} WHERE id={native.bind('op')}) "
        f"THEN 1 ELSE 0 END AS has_projection FROM {native.table('events')} e WHERE e.sequence IN "
        f"({native.bind('connection_revision')},{native.bind('grant_revision')})"
    )
    rows = _read(
        store._connection,
        query,
        dict(op=identity, connection_revision=revisions[0], grant_revision=revisions[1]),
        dialect=dialect,
        bound=2,
    )
    if any(row["has_projection"] for row in rows):
        # Preserve the original repair/conflict rules for pre-existing projections.
        return NotImplemented
    decode = event_decoder(dialect)
    parents = {row["sequence"]: decode(row) for row in rows}
    if len(parents) != 2 or set(parents) != set(revisions):
        raise ValueError("Catalog reservation requires both exact parent events.")
    event_id = str(uuid4())
    members = reservation_participants(record, event_id, *(parents[key] for key in revisions))
    event_type = CATALOG_EVENTS[0]
    fields = dict(
        event_type=event_type,
        source=CATALOG_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=fact,
    )
    try:
        with repository_write(store, scope):
            receipt = command.write_graph(
                writer,
                store._events,
                (fields,),
                allowed={(event_type, CATALOG_EVENT_SOURCE)},
                nodes=((identity, CATALOG_OPERATION_SCHEMA_ID, 0),),
                links=((identity, RelationDraft(CATALOG_OPERATION_RELATION, members), 0),),
                event_id_prefix=(event_id,),
            )
            if receipt is NotImplemented:
                return NotImplemented
            (event,), _, _ = receipt
            if event.id != event_id or event.sequence <= max(revisions):
                raise CatalogPersistenceUnavailable("catalog_reservation_parent_order_uncertain")
            # Catalog facts also advance the resource-use frontier, even for a
            # public source. Commit both projections under the reservation savepoint.
            project_event(store._connection, event, dialect=dialect)
    except TransactionScopeError:
        raise CatalogPersistenceUnavailable("catalog_operation_readback_uncertain") from None
    return store._readback(replay_catalog_event(None, event.event_type, fact))
