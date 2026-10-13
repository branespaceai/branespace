"""Registration events, branes and exact slot CAS in one caller-owned transaction.

The caller supplies trusted origin/currentness admission for publication. This
store neither accepts operator consent nor registers client identity from an
HTTP request. Reads and rebuilds never rerun that admission or grant authority.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
    ExternalRegistrationSlot,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.tools.remote.sources import CUSTOM_REMOTE_SOURCE_SCHEMA_ID
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable as RegistrationPersistenceUnavailable,
)
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPublicationConflict as RegistrationPublicationConflict,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENT_SOURCE,
    REGISTRATION_EVENTS,
    REGISTRATION_PUBLISHED_EVENT,
    REGISTRATION_RETIRED_EVENT,
    publication_event,
    replay_registration_event,
    retirement_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
    parse_protocol_json,
)


class SQLiteAuthorizationRegistrationStore:
    def __init__(self, connection, *, transactions, require_origin_current):
        self._connection, self._transactions = connection, transactions
        self._require_origin_current = require_origin_current
        self._events, self._branes = SQLiteEventStore(connection), SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def get_slot(self, slot_digest):
        with self._snapshot():
            return self._checked_slot(slot_digest)[0]

    def get_current(self, slot_digest):
        """Current in the canonical slot; eligibility still requires live origin/profile checks."""
        with self._snapshot():
            slot, records, _ = self._checked_slot(slot_digest)
            return None if slot.current is None else records[slot.current.registration_id][0]

    def get_registration(self, registration_id):
        identity(registration_id)
        with self._snapshot():
            event = self._publication(registration_id)
            if event is None:
                return None
            _, records, _ = self._checked_slot(event.payload["slot_digest"])
            return records[registration_id][0]

    def publish(self, *, scope, expected, registration, actor_id):
        """Idempotency returns historical metadata; it never makes a retired record current."""
        with self._mutation(scope):
            payload = publication_event(expected, registration)
            self._require_actor(registration, actor_id)
            original = self._publication(registration.payload["registration_id"])
            if original is not None:
                if original.payload != payload or original.actor_id != actor_id:
                    raise RegistrationPublicationConflict
                if self.get_registration(registration.payload["registration_id"]) != registration:
                    raise RegistrationPersistenceUnavailable
                return registration
            if self.get_slot(expected.slot_digest) != expected:
                raise RegistrationPublicationConflict
            if self._require_origin_current(registration, scope) is not None:
                raise RegistrationPublicationConflict
            event = self._events.append(
                event_type=REGISTRATION_PUBLISHED_EVENT,
                source=REGISTRATION_EVENT_SOURCE,
                actor_id=actor_id,
                payload=payload,
            )
            self._ensure_graph(registration, event, rebuild=False)
            replacement, _ = replay_registration_event(expected, event.event_type, payload)
            self._write_pointer(replacement, event.id)
            if self.get_registration(registration.payload["registration_id"]) != registration:
                raise RegistrationPersistenceUnavailable
            return registration

    def retire(self, *, scope, expected, actor_id):
        with self._mutation(scope):
            if actor_id != "local.node.operator":
                raise RegistrationPublicationConflict
            payload = retirement_event(expected)
            if self.get_slot(expected.slot_digest) != expected:
                raise RegistrationPublicationConflict
            event = self._events.append(
                event_type=REGISTRATION_RETIRED_EVENT,
                source=REGISTRATION_EVENT_SOURCE,
                actor_id=actor_id,
                payload=payload,
            )
            retired, _ = replay_registration_event(expected, event.event_type, payload)
            self._write_pointer(retired, event.id)
            if self.get_slot(retired.slot_digest) != retired:
                raise RegistrationPersistenceUnavailable
            return retired

    def rebuild(self, *, scope, slot_digest):
        with self._mutation(scope):
            slot, records, last = self._lineage(slot_digest)
            if last is None:
                raise RegistrationPublicationConflict
            for registration, event in records.values():
                self._ensure_graph(registration, event, rebuild=True)
            self._write_pointer(slot, last.id)
            if self.get_slot(slot_digest) != slot:
                raise RegistrationPersistenceUnavailable
            return slot

    def _checked_slot(self, slot_digest):
        slot, records, last = self._lineage(slot_digest)
        row = self._connection.execute(
            "SELECT slot_digest, revision, registration_id, record_digest, last_event_id "
            "FROM external_authorization_registration_slots WHERE slot_digest = ?",
            (slot_digest,),
        ).fetchone()
        if last is None:
            if row is not None:
                raise RegistrationPersistenceUnavailable
        elif row is None or tuple(row) != self._pointer(slot, last.id):
            raise RegistrationPersistenceUnavailable
        for registration, event in records.values():
            self._require_graph(registration, event)
        return slot, records, last

    def _lineage(self, slot_digest):
        current = ExternalRegistrationSlot(slot_digest)
        records, last = {}, None
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type IN (?, ?) "
            "AND json_extract(payload_json, '$.slot_digest') = ? ORDER BY sequence",
            (*REGISTRATION_EVENTS, slot_digest),
        )
        for row in rows:
            event = event_from_row(row)
            if event.source != REGISTRATION_EVENT_SOURCE:
                raise RegistrationPersistenceUnavailable
            payload = parse_protocol_json(row["payload_json"].encode("utf-8"), maximum_bytes=65_536)
            current, registration = replay_registration_event(current, event.event_type, payload)
            if registration is not None:
                self._require_actor(registration, event.actor_id)
                identity = registration.payload["registration_id"]
                if identity in records or self._publication(identity) != event:
                    raise RegistrationPersistenceUnavailable
                records[identity] = (registration, event)
            elif event.actor_id != "local.node.operator":
                raise RegistrationPersistenceUnavailable
            last = event
        return current, records, last

    def _publication(self, registration_id):
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? "
            "AND json_extract(payload_json, '$.registration_id') = ? ORDER BY sequence LIMIT 2",
            (REGISTRATION_PUBLISHED_EVENT, registration_id),
        ).fetchall()
        if len(rows) > 1:
            raise RegistrationPersistenceUnavailable
        if not rows:
            return None
        event = event_from_row(rows[0])
        if event.source != REGISTRATION_EVENT_SOURCE:
            raise RegistrationPersistenceUnavailable
        return event

    @staticmethod
    def _require_actor(registration, actor_id):
        allowed = (
            ("local.node.operator",)
            if registration.payload["origin"]["origin_class"] == "local_operator"
            else (None, "local.node.operator")
        )
        if actor_id not in allowed:
            raise RegistrationPublicationConflict

    def _ensure_graph(self, registration, event, *, rebuild):
        identity = registration.payload["registration_id"]
        brane = self._branes.get_brane(identity)
        if brane is None:
            self._branes.create_brane(
                brane_id=identity,
                brane_type=OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
                source_event_id=event.id,
            )
        elif not rebuild or (brane.brane_type, brane.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
            event.id,
        ):
            raise RegistrationPublicationConflict
        relation_id, participants = self._relation(registration)
        if participants is None:
            self._require_graph(registration, event)
            return
        source = self._branes.get_brane(participants[1].target_id)
        if source is None or source.brane_type != CUSTOM_REMOTE_SOURCE_SCHEMA_ID:
            raise RegistrationPublicationConflict
        old = self._relations.get_relation(relation_id)
        if old is not None:
            if not rebuild or (old.relation_type, old.source_event_id) != (
                OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
                event.id,
            ):
                raise RegistrationPublicationConflict
            self._connection.execute("DELETE FROM relations WHERE id = ?", (relation_id,))
        self._relations.create_relation(
            relation_id=relation_id,
            relation_type=OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
            participants=participants,
            source_event_id=event.id,
        )
        self._require_graph(registration, event)

    def _require_graph(self, registration, event):
        identity = registration.payload["registration_id"]
        brane = self._branes.get_brane(identity)
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
            event.id,
        ):
            raise RegistrationPersistenceUnavailable
        relation_id, participants = self._relation(registration)
        related = tuple(
            item
            for item in self._relations.list_relations_for_brane(identity)
            if item.relation_type == OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION
        )
        if participants is None:
            if related:
                raise RegistrationPersistenceUnavailable
            return
        source = self._branes.get_brane(participants[1].target_id)
        if source is None or source.brane_type != CUSTOM_REMOTE_SOURCE_SCHEMA_ID:
            raise RegistrationPersistenceUnavailable
        relation = self._relations.get_relation(relation_id)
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
            != (OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION, participants, event.id, 1, 1.0)
        ):
            raise RegistrationPersistenceUnavailable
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
        rows = self._connection.execute(
            "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation.id,)
        ).fetchall()
        if sorted(tuple(row) for row in rows) != expected:
            raise RegistrationPersistenceUnavailable

    @staticmethod
    def _relation(registration):
        identity, origin = registration.payload["registration_id"], registration.payload["origin"]
        if origin["origin_class"] != "local_operator":
            return None, None
        relation_id = str(
            uuid.uuid5(uuid.UUID(identity), OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION)
        )
        return relation_id, (
            RelationParticipant("registration", RelationTargetType.BRANE, identity, 1),
            RelationParticipant(
                "source", RelationTargetType.BRANE, origin["remote_source_brane_id"], 2
            ),
        )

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
            "INSERT INTO external_authorization_registration_slots "
            "(slot_digest, revision, registration_id, record_digest, last_event_id) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(slot_digest) DO UPDATE SET revision=excluded.revision, "
            "registration_id=excluded.registration_id, record_digest=excluded.record_digest, "
            "last_event_id=excluded.last_event_id",
            self._pointer(slot, event_id),
        )

    @contextmanager
    def _boundary(self):
        try:
            yield
        except (
            TransactionOutcomeUnknownError,
            RegistrationPersistenceUnavailable,
            RegistrationPublicationConflict,
        ):
            raise
        except ExternalRegistrationConflict:
            raise RegistrationPublicationConflict from None
        except Exception:
            raise RegistrationPersistenceUnavailable from None

    @contextmanager
    def _snapshot(self):
        owns = not self._connection.in_transaction
        with self._boundary():
            try:
                if owns:
                    self._connection.execute("BEGIN")
                yield
            finally:
                if owns and self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary():
            self._connection.execute("SAVEPOINT authorization_registration_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT authorization_registration_mutation")
            except BaseException:
                try:
                    self._connection.execute(
                        "ROLLBACK TO SAVEPOINT authorization_registration_mutation"
                    )
                    self._connection.execute(
                        "RELEASE SAVEPOINT authorization_registration_mutation"
                    )
                except sqlite3.Error:
                    raise TransactionRollbackOutcomeUnknownError(
                        "registration_rollback_unknown"
                    ) from None
                raise
