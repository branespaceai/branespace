"""Event-backed immutable choices with atomic bounded current-state projections."""

from __future__ import annotations

from contextlib import closing, contextmanager
from uuid import UUID, uuid5

from branespace.data_layer.common.authorization_journal.source.current_slot import (
    read_current_slot,
    read_current_slot_pair,
)
from branespace.data_layer.common.authorization_journal.source.provenance import (
    provenance_dependencies,
    provenance_readers_match,
    read_provenance,
    registration_for_pair,
    selection_for_approval,
    selection_readers,
    selection_readers_current,
)
from branespace.data_layer.common.authorization_journal.source.selection_history import (
    parent_facts,
    publications,
    require_parent_facts,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    read_graph_observation,
)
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
from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
    ExternalRegistrationSlot,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    connection_binding_digest,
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
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    SELECTION_EVENTS,
    SELECTION_PUBLISHED_EVENT,
    replay_selection_event,
    selection_event,
    selection_head,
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

    def get_current_with_registration(self, *, registration_slot_digest, selection_slot_digest):
        owners = selection_readers(self)
        if (
            type(registration_slot_digest) is not str
            or type(selection_slot_digest) is not str
            or not selection_readers_current(self, owners, _GRAPH_READERS, _PROVENANCE_READERS)
        ):
            return (
                self._registrations.get_current(registration_slot_digest),
                self.get_current(selection_slot_digest),
            )
        with self._snapshot():
            return read_provenance(
                self,
                ("current_pair", registration_slot_digest, selection_slot_digest),
                lambda: self._read_current_pair(registration_slot_digest, selection_slot_digest),
                implementations=_GRAPH_READERS,
                dependencies=_PROVENANCE_READERS,
                additional_readers=owners[4:],
                current_configuration=True,
            )

    def _read_current_pair(self, registration_slot_digest, selection_slot_digest):
        registration, selection = read_current_slot_pair(
            self,
            registration_slot_digest,
            selection_slot_digest,
            dialect="sqlserver",
            event=_event,
        )
        slot, records, _ = self._registrations._read_checked_slot(
            registration_slot_digest,
            _current=registration,
        )
        current_registration = (
            None if slot.current is None else records[slot.current.registration_id][0]
        )
        slot, records = self._read_checked_slot(
            selection_slot_digest,
            _current=selection,
            **registration_for_pair(self, current_registration),
        )
        current_selection = (
            None if slot.current is None else records[slot.current.registration_id][0]
        )
        return current_registration, current_selection

    def get_approved_selection(self, journal, approval):
        return selection_for_approval(self, journal, approval, _GRAPH_READERS, _PROVENANCE_READERS)

    def get_selection(self, selection_id):
        verified = self._validated_record(selection_id)
        return None if verified is None else verified[0]

    def _validated_record(self, selection_id, **parent):
        identity(selection_id)
        return read_provenance(
            self,
            ("selection", selection_id),
            lambda: self._read_selection(selection_id, **parent),
            implementations=_GRAPH_READERS,
            dependencies=_PROVENANCE_READERS,
            additional_readers=(
                self._registrations,
                self._registrations._events,
                self._registrations._branes,
                self._registrations._relations,
            ),
        )

    def _read_selection(self, selection_id, **parent):
        with self._snapshot():
            event = self._publication(selection_id)
            if event is None:
                if self._branes.get_brane(selection_id) is not None:
                    raise RegistrationSelectionUnavailable
                return None
            _, selection = selection_head(event.event_type, event.payload)
            self._require_historical_parents(selection, event, **parent)
            graph = read_registration_graph(
                self, {selection_id: (selection, event)}, "selection_id"
            )
            self._require_graph(selection, event, graph=graph)
            return selection, event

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
        if not provenance_readers_match(_PROVENANCE_READERS):
            return self._read_checked_slot(slot_digest)
        return read_graph_observation(
            self,
            ("slot", slot_digest),
            lambda: self._read_phase_slot(slot_digest),
            participant=None,
            implementations=_GRAPH_READERS,
            additional_readers=(
                self._registrations,
                self._registrations._events,
                self._registrations._branes,
                self._registrations._relations,
            ),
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

    def _read_checked_slot(self, slot_digest, *, _current=None, **parent):
        heads, row = (
            _current
            if _current is not None
            else read_current_slot(
                self,
                slot_digest,
                kind="selection",
                dialect="sqlserver",
                event=_event,
            )
        )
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
                if self._validated_record(selected_id, **parent) != (selection, last):
                    raise RegistrationSelectionUnavailable
                records[selected_id] = (selection, last)
        if (last is None and row is not None) or (
            last is not None
            and (row is None or tuple(row.values()) != self._pointer(slot, last.id))
        ):
            raise RegistrationSelectionUnavailable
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
                    if selected_id in records:
                        raise RegistrationSelectionUnavailable
                    records[selected_id] = (selection, event)
        published = self._publications(records)
        if any(published[identity] != fact for identity, (_, fact) in records.items()):
            raise RegistrationSelectionUnavailable
        registrations = self._registrations._historical_records(
            {record.payload["registration_id"] for record, _ in records.values()}
        )
        for record, _ in records.values():
            self._registration(record, registrations=registrations)
        parents = parent_facts(
            self,
            records,
            registrations,
            dialect="sqlserver",
            event=_event,
            audit=True,
        )
        for record, fact in records.values():
            self._require_historical_parents(
                record, fact, registrations=registrations, parents=parents
            )
        return (current, records)

    def _publications(self, identities):
        if type(self)._publication is not _PUBLICATION_READER or "_publication" in vars(self):
            return {identity: self._publication(identity) for identity in identities}
        return publications(self, identities, kind="selection", dialect="sqlserver", event=_event)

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
            registration = registrations.get(value["registration_id"])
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

    def _require_historical_parents(
        self, selection, event, *, registrations=None, parents=None, paired_registration=None
    ):
        known = registrations
        if (
            paired_registration is not None
            and paired_registration.payload["registration_id"]
            == selection.payload["registration_id"]
        ):
            known = {selection.payload["registration_id"]: paired_registration}
        registration = self._registration(selection, registrations=known)
        if parents is None:
            parents = parent_facts(
                self,
                {selection.payload["selection_id"]: (selection, event)},
                {selection.payload["registration_id"]: registration},
                dialect="sqlserver",
                event=_event,
                audit=registrations is not None,
            )
        require_parent_facts(
            selection, event, registration, parents[selection.payload["selection_id"]]
        )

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


_PUBLICATION_READER = SQLServerAuthorizationRegistrationSelectionStore._publication


_GRAPH_READERS = graph_reader_implementations(
    SQLServerAuthorizationRegistrationSelectionStore,
    SQLServerEventStore,
    SQLServerBraneStore,
    SQLServerRelationStore,
    SQLServerAuthorizationRegistrationStore,
    SQLServerEventStore,
    SQLServerBraneStore,
    SQLServerRelationStore,
)

_PROVENANCE_READERS = provenance_dependencies(_GRAPH_READERS, read_registration_graph)
