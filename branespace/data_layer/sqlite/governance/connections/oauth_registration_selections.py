"""Immutable client choices with atomic current projections and explicit historical audits."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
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
from branespace.data_layer.sqlite.governance.authorizations.ceremony_graph import (
    read_registration_graph,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registrations import (
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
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
    TransactionRollbackOutcomeUnknownError,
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


class SQLiteAuthorizationRegistrationSelectionStore:
    """The required admission participant checks the live presenter, option and consumer.

    Construction is not a public command boundary. Publication additionally
    checks the selected catalog slot and connection under the caller's writer.
    Reads/rebuilds validate historical parents without granting live eligibility.
    """

    def __init__(self, connection, *, transactions, require_choice_current):
        self._connection, self._transactions = connection, transactions
        self._require_choice_current = require_choice_current
        self._events, self._branes = SQLiteEventStore(connection), SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)
        self._registrations = SQLiteAuthorizationRegistrationStore(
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
            dialect="sqlite",
            event=event_from_row,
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
            _, record = selection_head(event.event_type, event.payload)
            self._require_historical_parents(record, event, **parent)
            graph = read_registration_graph(self, {selection_id: (record, event)}, "selection_id")
            self._require_graph(record, event, graph=graph)
            return record, event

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
            replacement, _ = selection_head(event.event_type, event.payload)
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
            self._write_pointer(slot, self._head(slot_digest)[0].id)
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
            and type(self._registrations) is SQLiteAuthorizationRegistrationStore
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
            and type(self) is SQLiteAuthorizationRegistrationSelectionStore
            and not any(
                name in vars(self)
                for name in (
                    "_lineage",
                    "_require_graph",
                    "_publication",
                    "_head",
                    "_read_checked_slot",
                )
            )
            and all(
                type(participant) is expected_type
                and vars(participant) == {"_connection": self._connection}
                for participant, expected_type in (
                    (self._branes, SQLiteBraneStore),
                    (self._relations, SQLiteRelationStore),
                    (self._events, SQLiteEventStore),
                )
            )
        ):
            return observations.read(
                (SQLiteAuthorizationRegistrationSelectionStore, slot_digest),
                lambda: self._read_checked_slot(slot_digest),
            )
        return self._read_checked_slot(slot_digest)

    def audit(self, slot_digest):
        """Explicit full historical integrity check, separate from current-state reads."""
        with self._snapshot():
            return self._audit_slot(slot_digest)[0]

    def _head(self, slot_digest):
        rows = self._connection.execute(
            "SELECT * FROM events WHERE oauth_slot_digest = ? "
            "AND event_type IN (?, ?) ORDER BY sequence DESC LIMIT 2",
            (slot_digest, *SELECTION_EVENTS),
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)

    def _read_checked_slot(self, slot_digest, *, _current=None, **parent):
        heads, row = (
            _current
            if _current is not None
            else read_current_slot(
                self,
                slot_digest,
                kind="selection",
                dialect="sqlite",
                event=event_from_row,
            )
        )
        if not heads:
            if row is not None:
                raise RegistrationSelectionUnavailable
            return ExternalRegistrationSlot(slot_digest), {}
        head = heads[0]
        if head.source != SELECTION_EVENT_SOURCE:
            raise RegistrationSelectionUnavailable
        slot, record = selection_head(head.event_type, head.payload)
        previous = ExternalRegistrationSlot(slot_digest)
        if len(heads) > 1:
            prior = heads[1]
            if (prior.source, prior.actor_id) != (SELECTION_EVENT_SOURCE, "local.node.operator"):
                raise RegistrationSelectionUnavailable
            previous, _ = selection_head(prior.event_type, prior.payload)
        try:
            observed = replay_selection_event(previous, head.event_type, head.payload)
        except ExternalRegistrationConflict:
            raise RegistrationSelectionUnavailable from None
        if observed != (slot, record):
            raise RegistrationSelectionUnavailable
        if row is None or tuple(row.values()) != self._pointer(slot, head.id):
            raise RegistrationSelectionUnavailable
        records = {}
        if record is not None:
            if self._validated_record(record.payload["selection_id"], **parent) != (record, head):
                raise RegistrationSelectionUnavailable
            if head.actor_id != "local.node.operator":
                raise RegistrationSelectionUnavailable
            records[record.payload["selection_id"]] = (record, head)
        elif head.actor_id != "local.node.operator":
            raise RegistrationSelectionUnavailable
        return slot, records

    def _audit_slot(self, slot_digest):
        slot, records = self._lineage(slot_digest)
        graph = read_registration_graph(self, records, "selection_id") if records else None
        for selection, event in records.values():
            self._require_graph(selection, event, graph=graph)
        row = self._connection.execute(
            "SELECT slot_digest, revision, selection_id, record_digest, last_event_id "
            "FROM external_authorization_registration_selection_slots WHERE slot_digest = ?",
            (slot_digest,),
        ).fetchone()
        heads = self._head(slot_digest)
        if heads and (row is None or tuple(row) != self._pointer(slot, heads[0].id)):
            raise RegistrationSelectionUnavailable
        if not heads and row is not None:
            raise RegistrationSelectionUnavailable
        return slot, records

    def _lineage(self, slot_digest):
        # All selections in this coherent replay share each registration slot.
        # Read and validate that history once, rather than once per selection.
        current, records = ExternalRegistrationSlot(slot_digest), {}
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type IN (?, ?) "
            "AND json_extract(payload_json, '$.slot_digest') = ? ORDER BY sequence",
            (*SELECTION_EVENTS, slot_digest),
        )
        for row in rows:
            event = event_from_row(row)
            if (event.source, event.actor_id) != (SELECTION_EVENT_SOURCE, "local.node.operator"):
                raise RegistrationSelectionUnavailable
            payload = parse_protocol_json(row["payload_json"].encode("utf-8"), maximum_bytes=65536)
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
            dialect="sqlite",
            event=event_from_row,
            audit=True,
        )
        for record, fact in records.values():
            self._require_historical_parents(
                record, fact, registrations=registrations, parents=parents
            )
        return current, records

    def _publications(self, identities):
        if type(self)._publication is not _PUBLICATION_READER or "_publication" in vars(self):
            return {identity: self._publication(identity) for identity in identities}
        return publications(
            self, identities, kind="selection", dialect="sqlite", event=event_from_row
        )

    def _publication(self, selection_id):
        rows = self._connection.execute(
            "SELECT * FROM events WHERE oauth_selection_id = ? ORDER BY sequence LIMIT 2",
            (selection_id,),
        ).fetchall()
        if len(rows) > 1:
            raise RegistrationSelectionUnavailable
        if not rows:
            return None
        event = event_from_row(rows[0])
        if (event.source, event.actor_id) != (SELECTION_EVENT_SOURCE, "local.node.operator"):
            raise RegistrationSelectionUnavailable
        if event.event_type != SELECTION_PUBLISHED_EVENT:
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
        connection, revision = SQLiteConnectionStore(
            self._connection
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
                dialect="sqlite",
                event=event_from_row,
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
        return relation_id, (
            RelationParticipant("selection", RelationTargetType.BRANE, value["selection_id"], 1),
            RelationParticipant(
                "registration", RelationTargetType.BRANE, value["registration_id"], 2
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
            self._connection.execute("DELETE FROM relations WHERE id = ?", (relation_id,))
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
        expected = sorted(
            (
                a.target_type.value,
                a.target_id,
                relation.relation_type,
                event.sequence,
                relation.id,
                b.role,
                b.target_type.value,
                b.target_id,
                relation.created_at,
                event.id,
            )
            for a, b in (participants, participants[::-1])
        )
        rows = (
            graph.adjacency.get(relation_id, ())
            if graph is not None
            else self._connection.execute(
                "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation_id,)
            ).fetchall()
        )
        if sorted(tuple(row) for row in rows) != expected:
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
        self._connection.execute(
            "INSERT INTO external_authorization_registration_selection_slots "
            "(slot_digest, revision, selection_id, record_digest, last_event_id) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(slot_digest) DO UPDATE SET revision=excluded.revision, "
            "selection_id=excluded.selection_id, record_digest=excluded.record_digest, "
            "last_event_id=excluded.last_event_id",
            self._pointer(slot, event_id),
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
        with (
            self._boundary(),
            (
                nullcontext()
                if self._connection.in_transaction
                else sqlite_read_snapshot(self._connection, transactions=self._transactions)
            ),
        ):
            yield

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary():
            self._connection.execute("SAVEPOINT authorization_registration_selection_mutation")
            try:
                yield
                self._connection.execute(
                    "RELEASE SAVEPOINT authorization_registration_selection_mutation"
                )
            except BaseException:
                try:
                    self._connection.execute(
                        "ROLLBACK TO SAVEPOINT authorization_registration_selection_mutation"
                    )
                    self._connection.execute(
                        "RELEASE SAVEPOINT authorization_registration_selection_mutation"
                    )
                except BaseException:
                    from branespace.data_layer.sqlite.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(
                        self._connection, transactions=self._transactions
                    )
                    raise TransactionRollbackOutcomeUnknownError(
                        "registration_selection_rollback_unknown"
                    ) from None
                raise


_PUBLICATION_READER = SQLiteAuthorizationRegistrationSelectionStore._publication


_GRAPH_READERS = graph_reader_implementations(
    SQLiteAuthorizationRegistrationSelectionStore,
    SQLiteEventStore,
    SQLiteBraneStore,
    SQLiteRelationStore,
    SQLiteAuthorizationRegistrationStore,
    SQLiteEventStore,
    SQLiteBraneStore,
    SQLiteRelationStore,
)

_PROVENANCE_READERS = provenance_dependencies(_GRAPH_READERS, read_registration_graph)
