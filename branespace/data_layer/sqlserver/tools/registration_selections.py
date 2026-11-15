"""Event-backed immutable choices with atomic bounded current-state projections."""

from __future__ import annotations

from contextlib import closing, contextmanager
from uuid import UUID, uuid5

from branespace.data_layer.sqlserver.database.records import project
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import execute as native_execute
from branespace.data_layer.sqlserver.database.statements import iter_rows
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.governance.connections.store import SQLServerConnectionStore
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.sqlserver.tools.authorization_graph import read_registration_graph
from branespace.data_layer.sqlserver.tools.registrations import (
    SQLServerAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.data_layer.transactions.observations import (
    graph_reader_implementations,
    read_graph_observation,
)
from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
    ExternalRegistrationSlot,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    connection_binding_digest,
    parse_connection_created_payload,
    parse_connection_updated_payload,
)
from branespace.kernel.domain.tools.remote.sources import (
    REMOTE_SOURCE_EVENT_SOURCE,
    REMOTE_SOURCE_EVENTS,
    replay_remote_source_event,
)
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionConflict as RegistrationSelectionConflict,
)
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionUnavailable as RegistrationSelectionUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENTS,
    REGISTRATION_PUBLISHED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    SELECTION_EVENTS,
    SELECTION_PUBLISHED_EVENT,
    replay_selection_event,
    selection_event,
    selection_head,
    selection_source_at_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
    parse_protocol_json,
)


def _inspection_only(*_args):
    raise RegistrationSelectionConflict


class SQLServerAuthorizationRegistrationSelectionStore:
    """The required admission participant checks the live presenter, option and consumer.

    Construction is not a public command boundary. Publication additionally
    checks the selected catalog slot and connection under the caller's writer.
    Reads/rebuilds validate historical parents without granting live eligibility.
    """

    def __init__(self, connection, *, transactions, require_choice_current):
        if (
            type(transactions) is not SQLServerUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("registration_selection_transaction_invalid")
        self._connection, self._transactions = (connection, transactions)
        self._require_choice_current = require_choice_current
        self._events, self._branes = (
            SQLServerEventStore(connection, transactions),
            SQLServerBraneStore(connection, transactions),
        )
        self._relations = SQLServerRelationStore(connection, transactions)
        self._registrations = SQLServerAuthorizationRegistrationStore(
            connection, transactions=transactions, require_origin_current=_inspection_only
        )

    def get_slot(self, slot_digest):
        with self._snapshot():
            return self._checked_slot(slot_digest)[0]

    def get_current(self, slot_digest):
        with self._snapshot():
            slot, records = self._checked_slot(slot_digest)
            return None if slot.current is None else records[slot.current.registration_id][0]

    def get_selection(self, selection_id):
        identity(selection_id)
        return read_graph_observation(
            self, ("selection", selection_id), lambda: self._read_selection(selection_id),
            participant=None, implementations=_GRAPH_READERS,
            additional_readers=(self._registrations, self._registrations._events,
                                self._registrations._branes, self._registrations._relations),
        )

    def _read_selection(self, selection_id):
        with self._snapshot():
            event = self._publication(selection_id)
            if event is None:
                if self._branes.get_brane(selection_id) is not None:
                    raise RegistrationSelectionUnavailable
                return None
            _, selection = selection_head(event.event_type, event.payload)
            self._require_historical_parents(selection, event)
            graph = read_registration_graph(
                self, {selection_id: (selection, event)}, "selection_id"
            )
            self._require_graph(selection, event, graph=graph)
            return selection

    def audit(self, slot_digest):
        """Inspect complete canonical ancestry and graphs independently of bounded current reads."""
        with self._snapshot():
            return self._audit_slot(slot_digest)[0]

    def publish(self, *, scope, expected, selection):
        with self._mutation(scope):
            kind, payload = selection_event(expected, selection)
            original = self._publication(selection.payload["selection_id"])
            if original is not None:
                if original.payload != payload:
                    raise RegistrationSelectionConflict
                if self.get_selection(selection.payload["selection_id"]) != selection:
                    raise RegistrationSelectionUnavailable
                return selection
            if self.get_slot(expected.slot_digest) != expected:
                raise RegistrationSelectionConflict
            self._require_current_parents(selection)
            if self._require_choice_current(selection, scope) is not None:
                raise RegistrationSelectionConflict
            event = self._events.append(
                event_type=kind,
                source=SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            self._ensure_graph(selection, event, rebuild=False)
            replacement, _ = replay_selection_event(expected, kind, payload)
            self._write_pointer(replacement, event.id)
            if self.get_selection(selection.payload["selection_id"]) != selection:
                raise RegistrationSelectionUnavailable
            return selection

    def clear(self, *, scope, expected):
        with self._mutation(scope):
            kind, payload = selection_event(expected)
            if self.get_slot(expected.slot_digest) != expected:
                raise RegistrationSelectionConflict
            event = self._events.append(
                event_type=kind,
                source=SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            cleared, _ = replay_selection_event(expected, kind, payload)
            self._write_pointer(cleared, event.id)
            if self.get_slot(expected.slot_digest) != cleared:
                raise RegistrationSelectionUnavailable
            return cleared

    def rebuild(self, *, scope, slot_digest):
        with self._mutation(scope):
            slot, records = self._lineage(slot_digest)
            if not records:
                raise RegistrationSelectionConflict
            for selection, event in records.values():
                self._ensure_graph(selection, event, rebuild=True)
            self._write_pointer(slot, self._head(slot_digest).id)
            if self.get_slot(slot_digest) != slot:
                raise RegistrationSelectionUnavailable
            return slot

    def _checked_slot(self, slot_digest):
        return read_graph_observation(
            self, ("slot", slot_digest), lambda: self._read_phase_slot(slot_digest),
            participant=None, implementations=_GRAPH_READERS,
            additional_readers=(self._registrations, self._registrations._events,
                                self._registrations._branes, self._registrations._relations),
        )

    def _read_phase_slot(self, slot_digest):
        observations = getattr(self._transactions, "observations", None)
        if (
            observations is not None
            and self._transactions._connection is self._connection
            and type(self._registrations) is SQLServerAuthorizationRegistrationStore
            and self._registrations._connection is self._connection
            and self._registrations._transactions is self._transactions
            and set(vars(self._registrations))
            == {
                "_connection",
                "_transactions",
                "_require_origin_current",
                "_events",
                "_branes",
                "_relations",
            }
            and type(self) is SQLServerAuthorizationRegistrationSelectionStore
            and not any(
                name in vars(self)
                for name in (
                    "_lineage",
                    "_require_graph",
                    "_publication",
                    "_head",
                    "_heads",
                    "_read_checked_slot",
                    "_require_pointer",
                    "_source_at_publication",
                )
            )
            and all(
                type(participant) is expected_type
                and vars(participant)
                == {"_connection": self._connection, "_transactions": self._transactions}
                for participant, expected_type in (
                    (self._branes, SQLServerBraneStore),
                    (self._relations, SQLServerRelationStore),
                    (self._events, SQLServerEventStore),
                )
            )
        ):
            return observations.read(
                (SQLServerAuthorizationRegistrationSelectionStore, slot_digest),
                lambda: self._read_checked_slot(slot_digest),
            )
        return self._read_checked_slot(slot_digest)

    def _read_checked_slot(self, slot_digest):
        heads = self._heads(slot_digest)
        last = heads[0] if heads else None
        records = {}
        slot = ExternalRegistrationSlot(slot_digest)
        if last is not None:
            if (last.source, last.actor_id) != (SELECTION_EVENT_SOURCE, "local.node.operator"):
                raise RegistrationSelectionUnavailable
            slot, selection = selection_head(last.event_type, last.payload)
            predecessor = ExternalRegistrationSlot(slot_digest)
            if len(heads) > 1:
                previous = heads[1]
                if (previous.source, previous.actor_id) != (
                    SELECTION_EVENT_SOURCE,
                    "local.node.operator",
                ):
                    raise RegistrationSelectionUnavailable
                predecessor, _ = selection_head(previous.event_type, previous.payload)
            try:
                observed = replay_selection_event(predecessor, last.event_type, last.payload)
            except ExternalRegistrationConflict:
                raise RegistrationSelectionUnavailable from None
            if observed != (slot, selection):
                raise RegistrationSelectionUnavailable
            if selection is not None:
                selected_id = selection.payload["selection_id"]
                if self._publication(selected_id) != last:
                    raise RegistrationSelectionUnavailable
                self._require_historical_parents(selection, last)
                records[selected_id] = (selection, last)
        self._require_pointer(slot, last)
        graph = read_registration_graph(self, records, "selection_id") if records else None
        for selection, event in records.values():
            self._require_graph(selection, event, graph=graph)
        return slot, records

    def _heads(self, slot_digest):
        rows = native_rows(
            self._connection,
            "SELECT * FROM events WHERE oauth_slot_digest = %(1)s "
            "AND event_type IN (%(2)s, %(3)s) ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY",
            (slot_digest, *SELECTION_EVENTS),
        )
        return tuple(_event(row) for row in rows)

    def _head(self, slot_digest):
        heads = self._heads(slot_digest)
        return heads[0] if heads else None

    def _require_pointer(self, slot, event):
        row = native_row(
            self._connection,
            "SELECT slot_digest, revision, selection_id, record_digest, last_event_id "
            "FROM external_authorization_registration_selection_slots WHERE slot_digest = %(1)s",
            (slot.slot_digest,),
        )
        if (event is None and row is not None) or (
            event is not None
            and (row is None or tuple(row.values()) != self._pointer(slot, event.id))
        ):
            raise RegistrationSelectionUnavailable

    def _audit_slot(self, slot_digest):
        slot, records = self._lineage(slot_digest)
        self._require_pointer(slot, self._head(slot_digest))
        graph = read_registration_graph(self, records, "selection_id") if records else None
        for selection, event in records.values():
            self._require_graph(selection, event, graph=graph)
        return slot, records

    def _lineage(self, slot_digest):
        # All selections in this coherent replay share each registration slot.
        # Read and validate that history once, rather than once per selection.
        registrations = {}
        current, records = (ExternalRegistrationSlot(slot_digest), {})
        rows = iter_rows(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type IN (%(1)s, %(2)s) "
                "AND oauth_slot_digest = %(3)s ORDER BY sequence"
            ),
            (*SELECTION_EVENTS, slot_digest),
        )
        with closing(rows):
            for row in rows:
                event = _event(row)
                if (event.source, event.actor_id) != (
                    SELECTION_EVENT_SOURCE,
                    "local.node.operator",
                ):
                    raise RegistrationSelectionUnavailable
                payload = parse_protocol_json(
                    row["payload_json"].encode("utf-8"), maximum_bytes=65536
                )
                current, selection = replay_selection_event(current, event.event_type, payload)
                if selection is not None:
                    selected_id = selection.payload["selection_id"]
                    if selected_id in records or self._publication(selected_id) != event:
                        raise RegistrationSelectionUnavailable
                    self._require_historical_parents(selection, event, registrations=registrations)
                    records[selected_id] = (selection, event)
        return (current, records)

    def _publication(self, selection_id):
        rows = native_rows(
            self._connection,
            "SELECT * FROM events WHERE oauth_selection_id = %(1)s "
            "ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY",
            (selection_id,),
        )
        if len(rows) > 1:
            raise RegistrationSelectionUnavailable
        if not rows:
            return None
        event = _event(rows[0])
        if (event.event_type, event.source, event.actor_id) != (
            SELECTION_PUBLISHED_EVENT,
            SELECTION_EVENT_SOURCE,
            "local.node.operator",
        ):
            raise RegistrationSelectionUnavailable
        return event

    def _registration(self, selection, *, registrations=None):
        value = selection.payload
        if registrations is None:
            registration = self._registrations.get_registration(value["registration_id"])
        else:
            publication = self._registrations._publication(value["registration_id"])
            if publication is None:
                raise RegistrationSelectionUnavailable
            slot = publication.payload["slot_digest"]
            if slot not in registrations:
                registrations[slot] = self._registrations._audit_slot(slot)[1]
            saved = registrations[slot].get(value["registration_id"])
            registration = None if saved is None else saved[0]
        if (
            registration is None
            or registration.digest != value["registration_record_digest"]
            or any(
                registration.payload[name] != value[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            )
        ):
            raise RegistrationSelectionConflict
        return registration

    def _require_current_parents(self, selection):
        registration = self._registration(selection)
        if self._registrations.get_current(registration.payload["slot_digest"]) != registration:
            raise RegistrationSelectionConflict
        value = selection.payload
        connection, revision = SQLServerConnectionStore(
            self._connection, self._transactions
        ).get_active_with_event_revision(value["connection_id"])
        if (
            revision,
            connection_binding_digest(connection),
            connection.connection_type_id,
            connection.connection_type_digest,
        ) != (
            value["connection_revision"],
            value["connection_binding_digest"],
            value["connection_type_id"],
            value["connection_type_declaration_digest"],
        ):
            raise RegistrationSelectionConflict

    def _require_historical_parents(self, selection, event, *, registrations=None):
        registration = self._registration(selection, registrations=registrations)
        value = selection.payload
        row = native_row(
            self._connection,
            ("SELECT sequence, event_type FROM events WHERE oauth_registration_id = %(1)s"),
            (value["registration_id"],),
        )
        if (
            row is None
            or row["event_type"] != REGISTRATION_PUBLISHED_EVENT
            or row["sequence"] >= event.sequence
        ):
            raise RegistrationSelectionUnavailable
        row = native_row(
            self._connection,
            (
                "SELECT event_type, payload_json FROM events WHERE event_type IN (%(1)s, %(2)s) AND "
                "sequence < %(3)s AND oauth_slot_digest = %(4)s ORDER BY sequence DESC OFFSET 0 ROWS "
                "FETCH NEXT 1 ROWS ONLY"
            ),
            (*REGISTRATION_EVENTS, event.sequence, registration.payload["slot_digest"]),
        )
        if (
            row is None
            or row["event_type"] != REGISTRATION_PUBLISHED_EVENT
            or parse_protocol_json(row["payload_json"].encode("utf-8"), maximum_bytes=65536)[
                "registration_id"
            ]
            != value["registration_id"]
        ):
            raise RegistrationSelectionUnavailable
        row = native_row(
            self._connection,
            "SELECT * FROM events WHERE sequence = %(1)s",
            (value["connection_revision"],),
        )
        if row is None:
            raise RegistrationSelectionUnavailable
        parent = _event(row)
        last_connection = native_row(
            self._connection,
            (
                "SELECT sequence FROM events WHERE source = %(1)s AND event_type IN (%(2)s, %(3)s, %(4)s, "
                "%(5)s) AND sequence < %(6)s AND oauth_connection_id = %(7)s ORDER BY sequence DESC "
                "OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
            ),
            (
                CONNECTION_EVENT_SOURCE,
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_UPDATED_EVENT_TYPE,
                CONNECTION_DISABLED_EVENT_TYPE,
                CONNECTION_DELETED_EVENT_TYPE,
                event.sequence,
                value["connection_id"],
            ),
        )
        if last_connection is None or last_connection["sequence"] != parent.sequence:
            raise RegistrationSelectionUnavailable
        parser = {
            CONNECTION_CREATED_EVENT_TYPE: parse_connection_created_payload,
            CONNECTION_UPDATED_EVENT_TYPE: parse_connection_updated_payload,
        }.get(parent.event_type)
        if (
            parent.source != CONNECTION_EVENT_SOURCE
            or parent.sequence >= event.sequence
            or parser is None
        ):
            raise RegistrationSelectionUnavailable
        connection = parser(parent.payload)
        if any(
            (
                connection[key] != value[field]
                for key, field in (
                    ("connection_id", "connection_id"),
                    ("connection_type_id", "connection_type_id"),
                    ("connection_type_digest", "connection_type_declaration_digest"),
                )
            )
        ):
            raise RegistrationSelectionUnavailable
        if value["consumer_class"] == "remote_mcp":
            binding = value["consumer_binding"]["remote_source_binding"]
            if binding["origin_class"] == "custom_brane":
                source = self._source_at_publication(
                    event, binding, audit=registrations is not None
                )
                origin = registration.payload["origin"]
                if (
                    source is None
                    or source.state != "active"
                    or source.binding.payload != binding
                    or (source.connection_id != value["connection_id"])
                    or any(
                        (
                            origin[key] != binding[field]
                            for key, field in (
                                ("remote_source_brane_id", "source_brane_id"),
                                ("source_revision", "source_revision"),
                                ("source_content_digest", "source_content_digest"),
                                ("source_relation_digest", "source_relation_digest"),
                            )
                        )
                    )
                    or (origin["origin_class"] != "local_operator")
                ):
                    raise RegistrationSelectionUnavailable

    def _source_at_publication(self, event, binding, *, audit):
        statement = (
            "SELECT * FROM events WHERE event_type IN (%(1)s, %(2)s, %(3)s, %(4)s) "
            "AND sequence < %(5)s AND remote_source_id = %(6)s ORDER BY sequence"
        )
        parameters = (*REMOTE_SOURCE_EVENTS, event.sequence, binding["source_brane_id"])
        if not audit:
            row = native_row(
                self._connection,
                statement + " DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY",
                parameters,
            )
            if row is None:
                raise RegistrationSelectionUnavailable
            fact = _event(row)
            if (fact.source, fact.actor_id) != (REMOTE_SOURCE_EVENT_SOURCE, "local.node.operator"):
                raise RegistrationSelectionUnavailable
            return selection_source_at_event(fact.event_type, fact.payload)
        source = None
        with closing(iter_rows(self._connection, statement, parameters)) as rows:
            for row in rows:
                fact = _event(row)
                if (fact.source, fact.actor_id) != (
                    REMOTE_SOURCE_EVENT_SOURCE,
                    "local.node.operator",
                ):
                    raise RegistrationSelectionUnavailable
                source = replay_remote_source_event(source, fact.event_type, fact.payload)
        return source

    @staticmethod
    def _relation(selection):
        value = selection.payload
        relation_id = str(
            uuid5(UUID(value["selection_id"]), OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION)
        )
        return (
            relation_id,
            (
                RelationParticipant(
                    "selection", RelationTargetType.BRANE, value["selection_id"], 1
                ),
                RelationParticipant(
                    "registration", RelationTargetType.BRANE, value["registration_id"], 2
                ),
            ),
        )

    def _ensure_graph(self, selection, event, *, rebuild):
        selected_id = selection.payload["selection_id"]
        brane = self._branes.get_brane(selected_id)
        if brane is None:
            self._branes.create_brane(
                brane_id=selected_id,
                brane_type=OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
                source_event_id=event.id,
            )
        elif not rebuild or (brane.brane_type, brane.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
            event.id,
        ):
            raise RegistrationSelectionConflict
        relation_id, participants = self._relation(selection)
        old = self._relations.get_relation(relation_id)
        if old is not None:
            if not rebuild or (old.relation_type, old.source_event_id) != (
                OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
                event.id,
            ):
                raise RegistrationSelectionConflict
            native_execute(
                self._connection, "DELETE FROM relations WHERE id = %(1)s", (relation_id,)
            )
        self._relations.create_relation(
            relation_id=relation_id,
            relation_type=OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
            participants=participants,
            source_event_id=event.id,
        )
        self._require_graph(selection, event)

    def _require_graph(self, selection, event, *, graph=None):
        branes, relations = (self._branes, self._relations) if graph is None else (graph, graph)
        selected_id = selection.payload["selection_id"]
        brane = branes.get_brane(selected_id)
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
            event.id,
        ):
            raise RegistrationSelectionUnavailable
        relation_id, participants = self._relation(selection)
        relation = relations.get_relation(relation_id)
        related = tuple(
            item
            for item in relations.list_relations_for_brane(selected_id)
            if item.relation_type == OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION
        )
        if (
            relation is None
            or related != (relation,)
            or (
                relation.relation_type,
                relation.participants,
                relation.source_event_id,
                relation.schema_version,
                relation.weight,
            )
            != (OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION, participants, event.id, 1, 1.0)
        ):
            raise RegistrationSelectionUnavailable

    @staticmethod
    def _pointer(slot, event_id):
        return (
            slot.slot_digest,
            slot.revision,
            None if slot.current is None else slot.current.registration_id,
            None if slot.current is None else slot.current.record_digest,
            event_id,
        )

    def _write_pointer(self, slot, event_id):
        project(
            self._connection,
            self._transactions,
            "external_authorization_registration_selection_slots",
            dict(
                zip(
                    ("slot_digest", "revision", "selection_id", "record_digest", "last_event_id"),
                    self._pointer(slot, event_id),
                    strict=True,
                )
            ),
            keys=("slot_digest",),
        )

    @contextmanager
    def _boundary(self):
        try:
            yield
        except (
            TransactionOutcomeUnknownError,
            RegistrationSelectionUnavailable,
            RegistrationSelectionConflict,
        ):
            raise
        except ExternalRegistrationConflict:
            raise RegistrationSelectionConflict from None
        except Exception:
            raise RegistrationSelectionUnavailable from None

    @contextmanager
    def _snapshot(self):
        with self._boundary(), authority_snapshot(self._connection, self._transactions):
            yield

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary(), self._transactions.savepoint():
            yield


_GRAPH_READERS = graph_reader_implementations(
    SQLServerAuthorizationRegistrationSelectionStore, SQLServerEventStore, SQLServerBraneStore, SQLServerRelationStore,
    SQLServerAuthorizationRegistrationStore, SQLServerEventStore, SQLServerBraneStore, SQLServerRelationStore,
)
