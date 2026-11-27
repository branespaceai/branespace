"""Registration events, branes and exact slot CAS in one caller-owned transaction.

The caller supplies trusted origin/currentness admission for publication. This
store neither accepts operator consent nor registers client identity from an
HTTP request. Reads and rebuilds never rerun that admission or grant authority.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager, nullcontext

from psycopg.pq import TransactionStatus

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
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.tools.authorization_graph import read_registration_graph
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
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


class PostgreSQLAuthorizationRegistrationStore:
    def __init__(self, connection, *, transactions, require_origin_current):
        if (
            type(transactions) is not PostgreSQLUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("registration_transaction_invalid")
        self._connection, self._transactions = connection, transactions
        self._require_origin_current = require_origin_current
        self._events, self._branes = (
            PostgreSQLEventStore(connection, transactions),
            PostgreSQLBraneStore(connection, transactions),
        )
        self._relations = PostgreSQLRelationStore(connection, transactions)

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
            _, record = registration_publication(event.payload)
            self._require_actor(record, event.actor_id)
            graph = read_registration_graph(
                self, {registration_id: (record, event)}, "registration_id"
            )
            self._require_graph(record, event, graph=graph)
            return record, event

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
            and type(self) is PostgreSQLAuthorizationRegistrationStore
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
                and vars(participant)
                == {"_connection": self._connection, "_transactions": self._transactions}
                for participant, expected_type in (
                    (self._branes, PostgreSQLBraneStore),
                    (self._relations, PostgreSQLRelationStore),
                    (self._events, PostgreSQLEventStore),
                )
            )
        ):
            return observations.read(
                (PostgreSQLAuthorizationRegistrationStore, slot_digest),
                lambda: self._read_checked_slot(slot_digest),
            )
        return self._read_checked_slot(slot_digest)

    def audit(self, slot_digest):
        """Explicit full historical integrity check, separate from current-state reads."""
        with self._snapshot():
            return self._audit_slot(slot_digest)[0]

    def _head(self, slot_digest):
        rows = self._connection.execute(
            "SELECT * FROM events WHERE oauth_slot_digest = %s "
            "AND event_type IN (%s, %s) ORDER BY sequence DESC LIMIT 3",
            (slot_digest, *REGISTRATION_EVENTS),
        ).fetchall()
        return tuple(_event(row) for row in rows)

    def _read_checked_slot(self, slot_digest, *, _current=None):
        heads, row = (
            _current
            if _current is not None
            else read_current_slot(
                self,
                slot_digest,
                kind="registration",
                dialect="postgresql",
                event=_event,
            )
        )
        if not heads:
            if row is not None:
                raise RegistrationPersistenceUnavailable
            return ExternalRegistrationSlot(slot_digest), {}, None
        head = heads[0]
        if head.source != REGISTRATION_EVENT_SOURCE:
            raise RegistrationPersistenceUnavailable
        slot, record = registration_head(
            head.event_type,
            head.payload,
            None if len(heads) < 2 else (heads[1].event_type, heads[1].payload),
        )
        previous = ExternalRegistrationSlot(slot_digest)
        if len(heads) > 1:
            prior = heads[1]
            if prior.source != REGISTRATION_EVENT_SOURCE:
                raise RegistrationPersistenceUnavailable
            previous, prior_record = registration_head(
                prior.event_type,
                prior.payload,
                None if len(heads) < 3 else (heads[2].event_type, heads[2].payload),
            )
            if prior_record is not None:
                self._require_actor(prior_record, prior.actor_id)
            else:
                if prior.actor_id != "local.node.operator" or len(heads) < 3:
                    raise RegistrationPersistenceUnavailable
                before_prior = heads[2]
                if before_prior.source != REGISTRATION_EVENT_SOURCE:
                    raise RegistrationPersistenceUnavailable
                self._require_actor(
                    registration_publication(before_prior.payload)[1], before_prior.actor_id
                )
        try:
            observed = replay_registration_event(previous, head.event_type, head.payload)
        except ExternalRegistrationConflict:
            raise RegistrationPersistenceUnavailable from None
        if observed != (slot, record):
            raise RegistrationPersistenceUnavailable
        if row is None or tuple(row.values()) != self._pointer(slot, head.id):
            raise RegistrationPersistenceUnavailable
        publication = head
        if record is None:
            if head.actor_id != "local.node.operator" or len(heads) < 2:
                raise RegistrationPersistenceUnavailable
            publication = heads[1]
            _, record = registration_publication(publication.payload)
        if publication.source != REGISTRATION_EVENT_SOURCE:
            raise RegistrationPersistenceUnavailable
        self._require_actor(record, publication.actor_id)
        if self._validated_record(record.payload["registration_id"]) != (record, publication):
            raise RegistrationPersistenceUnavailable
        records = {record.payload["registration_id"]: (record, publication)}
        return slot, records, head

    def _audit_slot(self, slot_digest):
        slot, records, last = self._lineage(slot_digest)
        row = self._connection.execute(
            "SELECT slot_digest, revision, registration_id, record_digest, last_event_id "
            "FROM external_authorization_registration_slots WHERE slot_digest = %s",
            (slot_digest,),
        ).fetchone()
        if last is None:
            if row is not None:
                raise RegistrationPersistenceUnavailable
        elif row is None or tuple(row.values()) != self._pointer(slot, last.id):
            raise RegistrationPersistenceUnavailable
        graph = read_registration_graph(self, records, "registration_id") if records else None
        for registration, event in records.values():
            self._require_graph(registration, event, graph=graph)
        return slot, records, last

    def _lineage(self, slot_digest):
        current = ExternalRegistrationSlot(slot_digest)
        records, last = {}, None
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type IN (%s, %s) "
            "AND (payload_json::jsonb ->> 'slot_digest') COLLATE \"C\" = %s ORDER BY sequence",
            (*REGISTRATION_EVENTS, slot_digest),
        )
        for row in rows:
            event = _event(row)
            if event.source != REGISTRATION_EVENT_SOURCE:
                raise RegistrationPersistenceUnavailable
            payload = parse_protocol_json(row["payload_json"].encode("utf-8"), maximum_bytes=65_536)
            current, registration = replay_registration_event(current, event.event_type, payload)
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
        return current, records, last

    def _publications(self, identities):
        if type(self)._publication is not _PUBLICATION_READER or "_publication" in vars(self):
            return {identity: self._publication(identity) for identity in identities}
        return publications(
            self, identities, kind="registration", dialect="postgresql", event=_event
        )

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
        rows = self._connection.execute(
            "SELECT * FROM events WHERE oauth_registration_id = %s ORDER BY sequence LIMIT 2",
            (registration_id,),
        ).fetchall()
        if len(rows) > 1:
            raise RegistrationPersistenceUnavailable
        if not rows:
            return None
        event = _event(rows[0])
        if event.source != REGISTRATION_EVENT_SOURCE:
            raise RegistrationPersistenceUnavailable
        if event.event_type != REGISTRATION_PUBLISHED_EVENT:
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
            self._connection.execute("DELETE FROM relations WHERE id = %s", (relation_id,))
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
            "(slot_digest, revision, registration_id, record_digest, last_event_id) VALUES (%s, %s, %s, %s, %s) "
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
        with self._boundary():
            status = self._connection.info.transaction_status
            if status not in {TransactionStatus.IDLE, TransactionStatus.INTRANS}:
                raise RegistrationPersistenceUnavailable
            with (
                postgresql_read_snapshot(self._connection)
                if status == TransactionStatus.IDLE
                else nullcontext()
            ):
                yield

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
                except BaseException:
                    from branespace.data_layer.postgresql.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(
                        self._connection, transactions=self._transactions
                    )
                    raise TransactionRollbackOutcomeUnknownError(
                        "registration_rollback_unknown"
                    ) from None
                raise


class PostgreSQLOAuthClientSetupStore:
    def __init__(self, database, transactions):
        self._db, self._transactions = database, transactions

    def current(self, connection_id):
        row = self._db.execute(
            "SELECT (payload_json::jsonb #>> '{record,id}') AS id FROM events "
            "WHERE event_type = %s AND (payload_json::jsonb #>> '{record,parents,connection_id}') = %s "
            "ORDER BY sequence DESC LIMIT 1",
            (SETUP_EVENT, connection_id),
        ).fetchone()
        return self.get(row["id"]) if row else None

    def get(self, operation_id):
        identity(operation_id)
        previous = None
        first = None
        for row in self._db.execute(
            "SELECT * FROM events WHERE event_type = %s "
            "AND (payload_json::jsonb #>> '{record,id}') = %s ORDER BY sequence",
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
            previous, first = value, first or event
        if previous:
            brane = PostgreSQLBraneStore(self._db, self._transactions).get_brane(operation_id)
            if brane is None or (brane.brane_type, brane.source_event_id) != (
                SETUP_SCHEMA,
                first.id,
            ):
                raise ValueError("client_setup_journal_invalid")
            relation = PostgreSQLRelationStore(self._db, self._transactions).get_relation(
                operation_id + ":source_id"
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
            or expected
            and expected.payload["state"] not in ("ready", "declined", "failed_no_effect")
        ):
            raise ValueError("client_setup_conflict")
        event = PostgreSQLEventStore(self._db, self._transactions).append(
            event_type=SETUP_EVENT,
            source=SETUP_SOURCE,
            actor_id="local.node.operator",
            payload={"record": value.payload, "record_digest": value.digest},
        )
        if value.payload["revision"] == 1:
            PostgreSQLBraneStore(self._db, self._transactions).create_brane(
                brane_id=value.payload["id"], brane_type=SETUP_SCHEMA, source_event_id=event.id
            )
            for name in ("source_id",):
                PostgreSQLRelationStore(self._db, self._transactions).create_relation(
                    relation_id=value.payload["id"] + ":" + name,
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


_PUBLICATION_READER = PostgreSQLAuthorizationRegistrationStore._publication


_GRAPH_READERS = graph_reader_implementations(
    PostgreSQLAuthorizationRegistrationStore,
    PostgreSQLEventStore,
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)

_PROVENANCE_READERS = provenance_dependencies(_GRAPH_READERS, read_registration_graph)
