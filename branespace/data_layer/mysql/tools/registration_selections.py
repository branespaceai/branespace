"""Immutable client choices replayed from events, with no independent pointer truth."""

from __future__ import annotations

from contextlib import closing, contextmanager
from uuid import UUID, uuid5

from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import execute as native_execute
from branespace.data_layer.mysql.database.statements import iter_rows
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.governance.connections.store import MySQLConnectionStore
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
from branespace.data_layer.mysql.tools.registrations import MySQLAuthorizationRegistrationStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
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
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
    parse_protocol_json,
)


def _inspection_only(*_args):
    raise RegistrationSelectionConflict


class MySQLAuthorizationRegistrationSelectionStore:
    """The required admission participant checks the live presenter, option and consumer.

    Construction is not a public command boundary. Publication additionally
    checks the selected catalog slot and connection under the caller's writer.
    Reads/rebuilds validate historical parents without granting live eligibility.
    """

    def __init__(self, connection, *, transactions, require_choice_current):
        if type(transactions) is not MySQLUnitOfWork or transactions._connection is not connection:
            raise TypeError("registration_selection_transaction_invalid")
        self._connection, self._transactions = (connection, transactions)
        self._require_choice_current = require_choice_current
        self._events, self._branes = (
            MySQLEventStore(connection, transactions),
            MySQLBraneStore(connection, transactions),
        )
        self._relations = MySQLRelationStore(connection, transactions)
        self._registrations = MySQLAuthorizationRegistrationStore(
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
        with self._snapshot():
            event = self._publication(selection_id)
            if event is None:
                if self._branes.get_brane(selection_id) is not None:
                    raise RegistrationSelectionUnavailable
                return None
            return self._checked_slot(event.payload["slot_digest"])[1][selection_id][0]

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
            if self.get_selection(selection.payload["selection_id"]) != selection:
                raise RegistrationSelectionUnavailable
            return selection

    def clear(self, *, scope, expected):
        with self._mutation(scope):
            kind, payload = selection_event(expected)
            if self.get_slot(expected.slot_digest) != expected:
                raise RegistrationSelectionConflict
            self._events.append(
                event_type=kind,
                source=SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            cleared, _ = replay_selection_event(expected, kind, payload)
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
            if self.get_slot(slot_digest) != slot:
                raise RegistrationSelectionUnavailable
            return slot

    def _checked_slot(self, slot_digest):
        slot, records = self._lineage(slot_digest)
        for selection, event in records.values():
            self._require_graph(selection, event)
        return (slot, records)

    def _lineage(self, slot_digest):
        current, records = (ExternalRegistrationSlot(slot_digest), {})
        rows = iter_rows(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type IN (%(1)s, %(2)s) AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.slot_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.slot_digest')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.slot_digest')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.slot_digest')) COLLATE utf8mb4_0900_bin) END END)) = %(3)s ORDER BY "
                "sequence"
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
                    self._require_historical_parents(selection, event)
                    records[selected_id] = (selection, event)
        return (current, records)

    def _publication(self, selection_id):
        rows = native_rows(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type = %(1)s AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.selection_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.selection_id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.selection_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.selection_id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s ORDER BY "
                "sequence LIMIT 2"
            ),
            (SELECTION_PUBLISHED_EVENT, selection_id),
        )
        if len(rows) > 1:
            raise RegistrationSelectionUnavailable
        return None if not rows else _event(rows[0])

    def _registration(self, selection):
        value = selection.payload
        registration = self._registrations.get_registration(value["registration_id"])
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
        connection, revision = MySQLConnectionStore(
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

    def _require_historical_parents(self, selection, event):
        registration = self._registration(selection)
        value = selection.payload
        row = native_row(
            self._connection,
            (
                "SELECT sequence FROM events WHERE event_type = %(1)s AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.registration_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.registration_id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s"
            ),
            (REGISTRATION_PUBLISHED_EVENT, value["registration_id"]),
        )
        if row is None or row["sequence"] >= event.sequence:
            raise RegistrationSelectionUnavailable
        row = native_row(
            self._connection,
            (
                "SELECT event_type, payload_json FROM events WHERE event_type IN (%(1)s, "
                "%(2)s) AND sequence < %(3)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.slot_digest')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.slot_digest')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.slot_digest')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.slot_digest')) COLLATE utf8mb4_0900_bin) END END)) = %(4)s ORDER BY "
                "sequence DESC LIMIT 1"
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
                "SELECT sequence FROM events WHERE source = %(1)s AND event_type IN "
                "(%(2)s, %(3)s, %(4)s, %(5)s) AND sequence < %(6)s AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.connection_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.connection_id')) COLLATE utf8mb4_0900_bin) END END)) = %(7)s ORDER BY "
                "sequence DESC LIMIT 1"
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
                source = None
                rows = iter_rows(
                    self._connection,
                    (
                        "SELECT * FROM events WHERE event_type IN (%(1)s, %(2)s, %(3)s, "
                        "%(4)s) AND sequence < %(5)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                        "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.source_brane_id')) "
                        "COLLATE utf8mb4_0900_bin)='STRING' THEN "
                        "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.source_brane_id')) "
                        "COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                        "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.source_brane_id')) "
                        "COLLATE utf8mb4_0900_bin)='STRING' THEN "
                        "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.source_brane_id')) "
                        "COLLATE utf8mb4_0900_bin) END END)) = %(6)s ORDER BY sequence"
                    ),
                    (*REMOTE_SOURCE_EVENTS, event.sequence, binding["source_brane_id"]),
                )
                with closing(rows):
                    for row in rows:
                        fact = _event(row)
                        if (fact.source, fact.actor_id) != (
                            REMOTE_SOURCE_EVENT_SOURCE,
                            "local.node.operator",
                        ):
                            raise RegistrationSelectionUnavailable
                        source = replay_remote_source_event(
                            source,
                            fact.event_type,
                            parse_protocol_json(
                                row["payload_json"].encode("utf-8"), maximum_bytes=16384
                            ),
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

    def _require_graph(self, selection, event):
        selected_id = selection.payload["selection_id"]
        brane = self._branes.get_brane(selected_id)
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
            event.id,
        ):
            raise RegistrationSelectionUnavailable
        relation_id, participants = self._relation(selection)
        relation = self._relations.get_relation(relation_id)
        related = tuple(
            item
            for item in self._relations.list_relations_for_brane(selected_id)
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
