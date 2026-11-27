"""Registration events, branes and exact slot CAS in one caller-owned transaction.

The caller supplies trusted origin/currentness admission for publication. This
store neither accepts operator consent nor registers client identity from an
HTTP request. Reads and rebuilds never rerun that admission or grant authority.
"""

from __future__ import annotations

import uuid
from contextlib import closing, contextmanager

from branespace.data_layer.common.authorization_journal.source.current_slot import read_current_slot
from branespace.data_layer.common.authorization_journal.source.provenance import (
    provenance_dependencies,
    provenance_readers_match,
    read_provenance,
)
from branespace.data_layer.common.authorization_journal.source.selection_history import (
    publications,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    read_graph_observation,
)
from branespace.data_layer.mysql.database.records import project
from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import execute as native_execute
from branespace.data_layer.mysql.database.statements import iter_rows
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
from branespace.data_layer.mysql.tools.authorization_graph import read_registration_graph
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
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
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    SETUP_EVENT,
    SETUP_SCHEMA,
    SETUP_SOURCE,
    OAuthClientSetup,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENT_SOURCE,
    REGISTRATION_EVENTS,
    REGISTRATION_PUBLISHED_EVENT,
    REGISTRATION_RETIRED_EVENT,
    publication_event,
    registration_head,
    registration_publication,
    replay_registration_event,
    retirement_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
    parse_protocol_json,
)


class MySQLAuthorizationRegistrationStore:
    def __init__(self, connection, *, transactions, require_origin_current):
        if type(transactions) is not MySQLUnitOfWork or transactions._connection is not connection:
            raise TypeError("registration_transaction_invalid")
        self._connection, self._transactions = (connection, transactions)
        self._require_origin_current = require_origin_current
        self._events, self._branes = (
            MySQLEventStore(connection, transactions),
            MySQLBraneStore(connection, transactions),
        )
        self._relations = MySQLRelationStore(connection, transactions)

    def get_slot(self, slot_digest):
        with self._snapshot():
            return self._checked_slot(slot_digest)[0]

    def get_current(self, slot_digest):
        """Current in the canonical slot; eligibility still requires live origin/profile checks."""
        with self._snapshot():
            slot, records, _ = self._checked_slot(slot_digest)
            return None if slot.current is None else records[slot.current.registration_id][0]

    def get_registration(self, registration_id):
        verified = self._validated_record(registration_id)
        return None if verified is None else verified[0]

    def _validated_record(self, registration_id):
        identity(registration_id)
        return read_provenance(
            self,
            ("registration", registration_id),
            lambda: self._read_registration(registration_id),
            implementations=_GRAPH_READERS,
            dependencies=_PROVENANCE_READERS,
        )

    def _read_registration(self, registration_id):
        with self._snapshot():
            event = self._publication(registration_id)
            if event is None:
                return None
            _, registration = registration_publication(event.payload)
            self._require_actor(registration, event.actor_id)
            graph = read_registration_graph(
                self, {registration_id: (registration, event)}, "registration_id"
            )
            self._require_graph(registration, event, graph=graph)
            return registration, event

    def audit(self, slot_digest):
        """Explicit complete historical and projection audit, never a current-read prerequisite."""
        with self._snapshot():
            return self._audit_slot(slot_digest)[0]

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
        if not provenance_readers_match(_PROVENANCE_READERS):
            return self._read_checked_slot(slot_digest)
        return read_graph_observation(
            self,
            ("slot", slot_digest),
            lambda: self._read_phase_slot(slot_digest),
            participant=None,
            implementations=_GRAPH_READERS,
        )

    def _read_phase_slot(self, slot_digest):
        observations = getattr(self._transactions, "observations", None)
        if (
            observations is not None
            and self._transactions._connection is self._connection
            and type(self) is MySQLAuthorizationRegistrationStore
            and not any(
                name in vars(self)
                for name in (
                    "_lineage",
                    "_require_graph",
                    "_publication",
                    "_head",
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
                    (self._branes, MySQLBraneStore),
                    (self._relations, MySQLRelationStore),
                    (self._events, MySQLEventStore),
                )
            )
        ):
            return observations.read(
                (MySQLAuthorizationRegistrationStore, slot_digest),
                lambda: self._read_checked_slot(slot_digest),
            )
        return self._read_checked_slot(slot_digest)

    def _read_checked_slot(self, slot_digest, *, _current=None):
        heads, row = (
            _current
            if _current is not None
            else read_current_slot(
                self,
                slot_digest,
                kind="registration",
                dialect="mysql",
                event=_event,
            )
        )
        last = heads[0] if heads else None
        records = {}
        if last is None:
            slot = ExternalRegistrationSlot(slot_digest)
        else:
            if last.source != REGISTRATION_EVENT_SOURCE:
                raise RegistrationPersistenceUnavailable
            previous = heads[1] if len(heads) > 1 else None
            slot, registration = registration_head(
                last.event_type,
                last.payload,
                None if previous is None else (previous.event_type, previous.payload),
            )
            predecessor = ExternalRegistrationSlot(slot_digest)
            if previous is not None:
                if previous.source != REGISTRATION_EVENT_SOURCE:
                    raise RegistrationPersistenceUnavailable
                before_previous = heads[2] if len(heads) > 2 else None
                predecessor, previous_record = registration_head(
                    previous.event_type,
                    previous.payload,
                    None
                    if before_previous is None
                    else (before_previous.event_type, before_previous.payload),
                )
                if previous_record is not None:
                    self._require_actor(previous_record, previous.actor_id)
                else:
                    if previous.actor_id != "local.node.operator" or before_previous is None:
                        raise RegistrationPersistenceUnavailable
                    if before_previous.source != REGISTRATION_EVENT_SOURCE:
                        raise RegistrationPersistenceUnavailable
                    self._require_actor(
                        registration_publication(before_previous.payload)[1],
                        before_previous.actor_id,
                    )
            try:
                observed = replay_registration_event(predecessor, last.event_type, last.payload)
            except ExternalRegistrationConflict:
                raise RegistrationPersistenceUnavailable from None
            if observed != (slot, registration):
                raise RegistrationPersistenceUnavailable
            publication = last if registration is not None else previous
            if registration is None:
                if last.actor_id != "local.node.operator" or publication is None:
                    raise RegistrationPersistenceUnavailable
                _, registration = registration_publication(publication.payload)
            if publication.source != REGISTRATION_EVENT_SOURCE:
                raise RegistrationPersistenceUnavailable
            self._require_actor(registration, publication.actor_id)
            registration_id = registration.payload["registration_id"]
            if self._validated_record(registration_id) != (registration, publication):
                raise RegistrationPersistenceUnavailable
            records[registration_id] = (registration, publication)
        if (last is None and row is not None) or (
            last is not None
            and (row is None or tuple(row.values()) != self._pointer(slot, last.id))
        ):
            raise RegistrationPersistenceUnavailable
        return slot, records, last

    def _head(self, slot_digest):
        rows = native_rows(
            self._connection,
            "SELECT * FROM events WHERE oauth_slot_digest = %(1)s "
            "AND event_type IN (%(2)s, %(3)s) ORDER BY sequence DESC LIMIT 3",
            (slot_digest, *REGISTRATION_EVENTS),
        )
        return tuple(_event(row) for row in rows)

    def _audit_slot(self, slot_digest):
        slot, records, last = self._lineage(slot_digest)
        row = native_row(
            self._connection,
            (
                "SELECT slot_digest, revision, registration_id, record_digest, last_event_id "
                "FROM external_authorization_registration_slots WHERE slot_digest = %(1)s"
            ),
            (slot_digest,),
        )
        if last is None:
            if row is not None:
                raise RegistrationPersistenceUnavailable
        elif row is None or tuple(row.values()) != self._pointer(slot, last.id):
            raise RegistrationPersistenceUnavailable
        graph = read_registration_graph(self, records, "registration_id") if records else None
        for registration, event in records.values():
            self._require_graph(registration, event, graph=graph)
        return (slot, records, last)

    def _lineage(self, slot_digest):
        current = ExternalRegistrationSlot(slot_digest)
        records, last = ({}, None)
        rows = iter_rows(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type IN (%(1)s, %(2)s) "
                "AND oauth_slot_digest = %(3)s ORDER BY sequence"
            ),
            (*REGISTRATION_EVENTS, slot_digest),
        )
        with closing(rows):
            for row in rows:
                event = _event(row)
                if event.source != REGISTRATION_EVENT_SOURCE:
                    raise RegistrationPersistenceUnavailable
                payload = parse_protocol_json(
                    row["payload_json"].encode("utf-8"), maximum_bytes=65536
                )
                current, registration = replay_registration_event(
                    current, event.event_type, payload
                )
                if registration is not None:
                    self._require_actor(registration, event.actor_id)
                    identity = registration.payload["registration_id"]
                    if identity in records:
                        raise RegistrationPersistenceUnavailable
                    records[identity] = (registration, event)
                elif event.actor_id != "local.node.operator":
                    raise RegistrationPersistenceUnavailable
                last = event
        published = self._publications(records)
        if any(published[identity] != fact for identity, (_, fact) in records.items()):
            raise RegistrationPersistenceUnavailable
        return (current, records, last)

    def _publications(self, identities):
        if type(self)._publication is not _PUBLICATION_READER or "_publication" in vars(self):
            return {identity: self._publication(identity) for identity in identities}
        return publications(self, identities, kind="registration", dialect="mysql", event=_event)

    def _historical_records(self, identities):
        """Audit each distinct parent slot once; publication identity is a set read."""
        published = self._publications(identities)
        slots, result = {}, {}
        for registration_id, publication in published.items():
            if publication is None:
                raise RegistrationPersistenceUnavailable
            slot = publication.payload["slot_digest"]
            if slot not in slots:
                slots[slot] = self._audit_slot(slot)[1]
            saved = slots[slot].get(registration_id)
            if saved is not None and saved[1] != publication:
                raise RegistrationPersistenceUnavailable
            result[registration_id] = None if saved is None else saved[0]
        return result

    def _publication(self, registration_id):
        rows = native_rows(
            self._connection,
            "SELECT * FROM events WHERE oauth_registration_id = %(1)s ORDER BY sequence LIMIT 2",
            (registration_id,),
        )
        if len(rows) > 1:
            raise RegistrationPersistenceUnavailable
        if not rows:
            return None
        event = _event(rows[0])
        if (event.event_type, event.source) != (
            REGISTRATION_PUBLISHED_EVENT,
            REGISTRATION_EVENT_SOURCE,
        ):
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
            native_execute(
                self._connection, "DELETE FROM relations WHERE id = %(1)s", (relation_id,)
            )
        self._relations.create_relation(
            relation_id=relation_id,
            relation_type=OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
            participants=participants,
            source_event_id=event.id,
        )
        self._require_graph(registration, event)

    def _require_graph(self, registration, event, *, graph=None):
        branes, relations = (self._branes, self._relations) if graph is None else (graph, graph)
        identity = registration.payload["registration_id"]
        brane = branes.get_brane(identity)
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
            event.id,
        ):
            raise RegistrationPersistenceUnavailable
        relation_id, participants = self._relation(registration)
        related = tuple(
            item
            for item in relations.list_relations_for_brane(identity)
            if item.relation_type == OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION
        )
        if participants is None:
            if related:
                raise RegistrationPersistenceUnavailable
            return
        source = branes.get_brane(participants[1].target_id)
        if source is None or source.brane_type != CUSTOM_REMOTE_SOURCE_SCHEMA_ID:
            raise RegistrationPersistenceUnavailable
        relation = relations.get_relation(relation_id)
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

    @staticmethod
    def _relation(registration):
        identity, origin = (registration.payload["registration_id"], registration.payload["origin"])
        if origin["origin_class"] != "local_operator":
            return (None, None)
        relation_id = str(
            uuid.uuid5(uuid.UUID(identity), OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION)
        )
        return (
            relation_id,
            (
                RelationParticipant("registration", RelationTargetType.BRANE, identity, 1),
                RelationParticipant(
                    "source", RelationTargetType.BRANE, origin["remote_source_brane_id"], 2
                ),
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
        project(
            self._connection,
            self._transactions,
            "external_authorization_registration_slots",
            dict(
                zip(
                    (
                        "slot_digest",
                        "revision",
                        "registration_id",
                        "record_digest",
                        "last_event_id",
                    ),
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
        with self._boundary(), authority_snapshot(self._connection, self._transactions):
            yield

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary(), self._transactions.savepoint():
            yield


class MySQLOAuthClientSetupStore:
    def __init__(self, database, transactions):
        self._db, self._transactions = (database, transactions)

    def current(self, connection_id):
        row = native_row(
            self._db,
            (
                "SELECT ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.id')) COLLATE utf8mb4_0900_bin) END END)) AS id FROM events "
                "WHERE event_type = %(1)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.parents.connection_id')) "
                "COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.parents.connection_id')) COLLATE utf8mb4_0900_bin) END)<=4000 "
                "THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.record.parents.connection_id')) COLLATE utf8mb4_0900_bin)='STRING' "
                "THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.parents.connection_id')) COLLATE utf8mb4_0900_bin) END END)) = "
                "%(2)s ORDER BY sequence DESC LIMIT 1"
            ),
            (SETUP_EVENT, connection_id),
        )
        return self.get(row["id"]) if row else None

    def get(self, operation_id):
        identity(operation_id)
        previous = None
        first = None
        for row in native_rows(
            self._db,
            (
                "SELECT * FROM events WHERE event_type = %(1)s AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.record.id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s ORDER BY "
                "sequence"
            ),
            (SETUP_EVENT, operation_id),
        ):
            event = _event(row)
            if (
                event.source != SETUP_SOURCE
                or event.actor_id != "local.node.operator"
                or set(event.payload) != {"record", "record_digest"}
            ):
                raise ValueError("client_setup_journal_invalid")
            value = OAuthClientSetup(event.payload["record"])
            if value.digest != event.payload["record_digest"]:
                raise ValueError("client_setup_journal_invalid")
            if previous:
                previous.require_successor(value)
            elif value.payload["revision"] != 1 or value.payload["state"] != "metadata_review":
                raise ValueError("client_setup_journal_invalid")
            previous, first = (value, first or event)
        if previous:
            brane = MySQLBraneStore(self._db, self._transactions).get_brane(operation_id)
            if brane is None or (brane.brane_type, brane.source_event_id) != (
                SETUP_SCHEMA,
                first.id,
            ):
                raise ValueError("client_setup_journal_invalid")
            relation = MySQLRelationStore(self._db, self._transactions).get_relation(
                operation_id + "%(source_id)s"
            )
            expected = (
                RelationParticipant("setup", RelationTargetType.BRANE, operation_id, 1),
                RelationParticipant(
                    "source_id",
                    RelationTargetType.BRANE,
                    previous.payload["parents"]["source_id"],
                    2,
                ),
            )
            if relation is None or (
                relation.relation_type,
                relation.source_event_id,
                relation.participants,
            ) != (SETUP_SCHEMA + ".source_id", first.id, expected):
                raise ValueError("client_setup_journal_invalid")
        return previous

    def publish(self, scope, expected, value):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        if self.current(value.payload["parents"]["connection_id"]) != expected:
            raise ValueError("client_setup_conflict")
        if expected and value.payload["id"] == expected.payload["id"]:
            expected.require_successor(value)
        elif (
            value.payload["revision"] != 1
            or value.payload["state"] != "metadata_review"
            or (
                expected
                and expected.payload["state"] not in ("ready", "declined", "failed_no_effect")
            )
        ):
            raise ValueError("client_setup_conflict")
        event = MySQLEventStore(self._db, self._transactions).append(
            event_type=SETUP_EVENT,
            source=SETUP_SOURCE,
            actor_id="local.node.operator",
            payload={"record": value.payload, "record_digest": value.digest},
        )
        if value.payload["revision"] == 1:
            MySQLBraneStore(self._db, self._transactions).create_brane(
                brane_id=value.payload["id"], brane_type=SETUP_SCHEMA, source_event_id=event.id
            )
            for name in ("source_id",):
                MySQLRelationStore(self._db, self._transactions).create_relation(
                    relation_id=value.payload["id"] + "%(" + name + ")s",
                    relation_type=SETUP_SCHEMA + "." + name,
                    participants=(
                        RelationParticipant(
                            "setup", RelationTargetType.BRANE, value.payload["id"], 1
                        ),
                        RelationParticipant(
                            name, RelationTargetType.BRANE, value.payload["parents"][name], 2
                        ),
                    ),
                    source_event_id=event.id,
                )
        return self.get(value.payload["id"])


_PUBLICATION_READER = MySQLAuthorizationRegistrationStore._publication


_GRAPH_READERS = graph_reader_implementations(
    MySQLAuthorizationRegistrationStore,
    MySQLEventStore,
    MySQLBraneStore,
    MySQLRelationStore,
)

_PROVENANCE_READERS = provenance_dependencies(_GRAPH_READERS, read_registration_graph)
