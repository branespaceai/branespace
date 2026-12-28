"""Write a routing event, its projection and its typed link as one native command."""

import json
from dataclasses import dataclass

from branespace.data_layer.common.agent_custody.graph_sets import command
from branespace.data_layer.common.agent_custody.graph_sets.events import (
    _ordered_values,
    original_event_store,
)
from branespace.data_layer.common.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    _projection_rows,
    projection_documents,
)
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import native_readers_match
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    poison_failed_fragment,
    repository_write,
)
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttempt,
    RoutingAttemptConflict,
)
from branespace.kernel.domain.substrate.branes import RelationDraft


@dataclass(frozen=True)
class _RouteProjection:
    record: RoutingAttempt
    previous: RoutingAttempt | None
    payload: str

    def parameters(self, event_id):
        record, previous = self.record, self.previous
        return dict(
            route_id=record.attempt_id,
            route_conversation=record.session_id,
            route_digest=record.request_key_digest,
            route_state=record.state,
            route_revision=record.revision,
            route_turn=record.turn_id,
            route_event=event_id,
            route_payload=self.payload,
            route_before=None if previous is None else previous.revision,
            route_prior_state=None if previous is None else previous.state,
        )

    def sql(self, dialect, event_id):
        native = _Native(dialect)
        table, bind = native.table("conversation_routing_attempts"), native.bind
        params = self.parameters(event_id)
        if self.previous is None:
            for key in ("route_before", "route_prior_state"):
                del params[key]
            columns = (
                "attempt_id,conversation_id,request_key_digest,state,"
                "revision,turn_id,latest_event_id,payload_json"
            )
            binds = ",".join(bind(key) for key in params)
            source = (
                f"SELECT {binds} FROM written_branes WHERE id={bind('route_id')}"
                if dialect == "postgresql"
                else f"VALUES ({binds})"
            )
            return f"INSERT INTO {table} ({columns}) {source}", params
        for key in ("route_conversation", "route_digest"):
            del params[key]
        sql = (
            f"UPDATE {table} SET state={bind('route_state')},revision={bind('route_revision')},"
            f"turn_id={bind('route_turn')},latest_event_id={bind('route_event')},"
            f"payload_json={bind('route_payload')} "
            f"WHERE attempt_id={bind('route_id')} AND revision={bind('route_before')} "
            f"AND state={bind('route_prior_state')}"
        )
        if dialect == "postgresql":
            sql += f" AND EXISTS (SELECT 1 FROM written_events WHERE id={bind('route_event')})"
        return sql, params


def publish_route(store, adapter, previous, record, scope):
    phase = getattr(store._transactions, "_storage_phase", None)
    writer = RelationProjectionWriter(store._connection, store._transactions, adapter.dialect)
    if (
        type(phase) is not StorageObservationPhase
        or scope is None
        or phase.scope is not scope
        or phase.session.routing_attempts is not store
        or phase.session._connection is not store._connection
        or not adapter.eligible(store)
        or not adapter.write_participants
        or not native_readers_match(
            (store._events, store._branes, store._relations),
            adapter.write_participants,
            store._connection,
        )
        or not command.original_graph_command()
        or not original_event_store(writer, store._events)
        or not command_implementations_current(_IMPLEMENTATIONS)
    ):
        return NotImplemented
    facts = (
        dict(
            event_type=ROUTING_ATTEMPT_EVENT,
            actor_id="local.node.operator",
            source=ROUTING_ATTEMPT_SOURCE,
            payload=record.payload(),
        ),
    )
    values = _ordered_values(
        adapter.dialect, facts, {(ROUTING_ATTEMPT_EVENT, ROUTING_ATTEMPT_SOURCE)}
    )
    if values is None:
        return NotImplemented
    event_id = values[0][0]
    projection = _RouteProjection(record, previous, values[0][4])
    nodes = ((record.attempt_id, ROUTING_ATTEMPT_BRANE, event_id),) if previous is None else ()
    edges = ()
    if nodes or record.turn_id is not None:
        role, target = ("conversation", record.session_id) if nodes else ("turn", record.turn_id)
        fields = store._relation_fields(record, role, target, event_id)
        edge = RelationDraft(fields["relation_type"], fields["participants"])
        edges = ((fields["relation_id"], event_id, edge),)
    tables = (("branes", command._NODES, nodes), *_projection_rows(edges))
    with poison_failed_fragment(phase):
        with repository_write(store, scope):
            if adapter.dialect == "postgresql":
                command._postgres_graph(writer, values, tables, route=projection)
            elif adapter.dialect in ("oracle", "sqlserver"):
                command._server_graph(writer, values, tables, route=projection)
            else:
                _document_write(writer, values, nodes, edges, projection)
        # Prove the actual committed prefix, event, projection and link. This
        # ordinary reader also supplies the next lookup in the same writer.
        result = adapter.published(store, writer, record.attempt_id)
        if result != record:
            raise RoutingAttemptConflict("routing_attempt_projection_invalid")
        return result


def _document_write(writer, values, nodes, edges, projection):
    documents = tuple(projection_documents(edges, ()))
    if len(documents) > 1 or documents and documents[0][1] is not None:
        raise RoutingAttemptConflict("routing_attempt_relation_invalid")
    params = dict(
        facts=json.dumps(values, separators=(",", ":")),
        nodes=json.dumps(nodes, separators=(",", ":")),
        links=documents[0][0] if documents else "[]",
        **projection.parameters(values[0][0]),
    )
    if writer.dialect == "sqlite":
        sql = "INSERT INTO routing_attempt_commands (" + ",".join(params) + ") VALUES ("
        writer.connection.execute(sql + ",".join(":" + key for key in params) + ")", params).close()
    else:
        from branespace.data_layer.mysql.database.statements import execute

        execute(
            writer.connection,
            "CALL core_write_routing_attempt(" + ",".join("%s" for _ in params) + ")",
            tuple(params.values()),
        )


def reserve_route(store, record, scope):
    previous = store.by_request(record.request_key_digest)
    if previous is not None:
        if previous.request_digest != record.request_digest:
            raise RoutingAttemptConflict("routing_attempt_request_changed")
        return previous, False
    if store.active_for_conversation(record.session_id) is not None:
        raise RoutingAttemptConflict("routing_conversation_busy")
    return store._publish(None, record, scope), True


def advance(self, expected, *, scope=None, **changes):
    self._writer(scope)
    # Check the expected revision in the original writer cut before the
    # projection CAS and canonical post-write receipt.
    if self.get(expected.attempt_id) != expected:
        raise RoutingAttemptConflict("routing_attempt_revision_changed")
    current = expected.advance(**changes)
    return self._publish(expected, current, scope)


def publish_scalar(store, previous, record, encode):
    """Preserve native fallback order inside the store's repository write."""
    event = store._append(record)
    if previous is None:
        store._branes.create_brane(
            brane_id=record.attempt_id,
            brane_type=ROUTING_ATTEMPT_BRANE,
            source_event_id=event.id,
        )
        store._insert(
            (
                record.attempt_id,
                record.session_id,
                record.request_key_digest,
                record.state,
                record.revision,
                record.turn_id,
                event.id,
                encode(record.payload()).decode(),
            )
        )
        store._create_relation(record, "conversation", record.session_id, event.id)
    else:
        store._update(
            (
                record.state,
                record.revision,
                record.turn_id,
                event.id,
                encode(record.payload()).decode(),
                record.attempt_id,
                previous.revision,
            )
        )
        if record.turn_id is not None:
            store._create_relation(record, "turn", record.turn_id, event.id)
    return store.get(record.attempt_id)


def _append(self, record):
    return self._events.append(
        event_type=ROUTING_ATTEMPT_EVENT,
        actor_id="local.node.operator",
        source=ROUTING_ATTEMPT_SOURCE,
        payload=record.payload(),
    )


def _create_relation(self, record, role, target_id, event_id):
    self._relations.create_relation(**self._relation_fields(record, role, target_id, event_id))


_IMPLEMENTATIONS = capture_command_implementations(globals())
