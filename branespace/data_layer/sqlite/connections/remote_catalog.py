"""Atomic catalog facts and their brane/causal projections; no transport or private seals."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from itertools import permutations

from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.connections.recipient_acceptance import (
    RecipientAcceptancePersistenceError,
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.connections.remote_sources import SQLiteRemoteSourceStore
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.json_values import parse_bounded_json
from branespace.kernel.domain.agent_tools.primitives import require_correlation_id
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.remote_tools.operations import (
    CATALOG_EVENT_SOURCE,
    CATALOG_EVENTS,
    CATALOG_OPERATION_RELATION,
    CATALOG_OPERATION_SCHEMA_ID,
    CatalogOperation,
    CatalogOperationRecord,
    catalog_dispatch_fact,
    catalog_observed_fact,
    catalog_rejected_fact,
    catalog_reservation_fact,
    replay_catalog_event,
)
from branespace.kernel.domain.remote_tools.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    connection_binding_digest,
    parse_connection_created_payload,
    parse_connection_updated_payload,
    validate_connection_id,
)


class CatalogPersistenceUnavailable(RuntimeError):
    """Fixed diagnostic; canonical payloads and database errors stay private."""


class CatalogCompareAndSetLost(CatalogPersistenceUnavailable):
    """The exact catalog prefix cannot make the requested transition."""


class SQLiteCatalogOperationStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork):
        self._connection, self._transactions = connection, transactions
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def get(self, operation_id: str) -> CatalogOperation | None:
        require_correlation_id(operation_id)
        with self._read_snapshot():
            current, first = self._lineage(operation_id)
            brane, relation = (
                self._branes.get_brane(operation_id),
                self._relations.get_relation(operation_id),
            )
            if current is None:
                if brane is not None or relation is not None:
                    raise ValueError
                return None
            self._require_brane(brane, first)
            if relation is None or (
                relation.relation_type,
                relation.participants,
                relation.source_event_id,
                relation.weight,
                relation.schema_version,
            ) != (
                CATALOG_OPERATION_RELATION,
                self._participants(current.record, first),
                first.id,
                1.0,
                1,
            ):
                raise ValueError
            related = tuple(
                item
                for item in self._relations.list_relations_for_brane(operation_id)
                if item.relation_type == CATALOG_OPERATION_RELATION
            )
            if related != (relation,):
                raise ValueError
            expected_adjacency = sorted(
                (
                    a.target_type.value,
                    a.target_id,
                    relation.relation_type,
                    first.sequence,
                    relation.id,
                    b.role,
                    b.target_type.value,
                    b.target_id,
                    relation.created_at,
                    first.id,
                )
                for a, b in permutations(relation.participants, 2)
            )
            actual_adjacency = self._connection.execute(
                "SELECT * FROM relation_adjacency WHERE relation_id = ?",
                (operation_id,),
            ).fetchall()
            if sorted(tuple(row) for row in actual_adjacency) != expected_adjacency:
                raise ValueError
            return current

    def observation_at(self, revision: int) -> CatalogOperation:
        """Resolve one exact canonical observation; never reconstruct its contents."""
        with self._read_snapshot():
            if type(revision) is not int or not 0 < revision < 2**63:
                raise ValueError
            row = self._connection.execute(
                "SELECT * FROM events WHERE sequence = ?", (revision,)
            ).fetchone()
            if row is None:
                raise ValueError
            event = event_from_row(row)
            if (event.source, event.event_type) != (CATALOG_EVENT_SOURCE, CATALOG_EVENTS[2]):
                raise ValueError
            current = self.get(event.payload["operation_id"])
            if (
                current is None
                or current.state != "observed"
                or current.terminal_fact != event.payload
                or self.require_observation_current(current) != revision
            ):
                raise ValueError
            return current

    def latest_for_source(self, *, source_id: str, connection_id: str):
        """Read the latest canonical reservation, including an interrupted prefix."""
        validate_connection_id(connection_id)
        if type(source_id) is not str or not 1 <= len(source_id) <= 255:
            raise ValueError
        with self._read_snapshot():
            row = self._connection.execute(
                """SELECT payload_json FROM events WHERE source = ? AND event_type = ?
                   AND json_extract(payload_json, '$.record.authority_scope.remote_source_id') = ?
                   AND json_extract(payload_json, '$.record.connection_id') = ?
                   ORDER BY sequence DESC LIMIT 1""",
                (CATALOG_EVENT_SOURCE, CATALOG_EVENTS[0], source_id, connection_id),
            ).fetchone()
            if row is None:
                return None
            fact = parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
            result = self.get(fact["operation_id"])
            if result is None or (
                result.record.payload["authority_scope"]["remote_source_id"],
                result.record.payload["connection_id"],
            ) != (source_id, connection_id):
                raise ValueError
            return result

    def require_observation_current(self, expected: CatalogOperation) -> int:
        """A later observed mismatch permanently invalidates this observation.

        Compare the same source/client/connection across operation identities,
        including observations by another host owner. A later change back does
        not revive an older catalog. Return its canonical observation event
        sequence; this read performs no refresh or dispatch.
        """
        with self._read_snapshot():
            if type(expected) is not CatalogOperation or expected.state != "observed":
                raise ValueError
            value = expected.record.payload
            self._require_recipient(expected.record, observation=True)
            if self.get(value["operation_id"]) != expected:
                raise ValueError
            own = self._connection.execute(
                """SELECT sequence FROM events WHERE event_type IN (
                       'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
                       'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
                   AND json_extract(payload_json, '$.operation_id') = ?
                   AND event_type = 'kernel.agent_tool.catalog.observed'""",
                (value["operation_id"],),
            ).fetchone()
            conflict = self._connection.execute(
                """SELECT later.payload_json FROM events AS later JOIN events AS reserved
                   ON reserved.event_type = 'kernel.agent_tool.catalog.reserved'
                   AND json_extract(reserved.payload_json, '$.operation_id') =
                       json_extract(later.payload_json, '$.operation_id')
                   WHERE later.event_type = 'kernel.agent_tool.catalog.observed'
                   AND later.sequence > ?
                   AND json_extract(later.payload_json, '$.source_binding_digest') = ?
                   AND json_extract(later.payload_json, '$.client_binding_digest') = ?
                   AND json_extract(reserved.payload_json, '$.record.connection_id') = ?
                   AND coalesce(json_extract(later.payload_json, '$.catalog_digest'), '') != ?
                   ORDER BY later.sequence LIMIT 1""",
                (
                    own["sequence"],
                    value["authority_scope"]["remote_source_binding_digest"],
                    value["authority_scope"]["remote_client_binding_digest"],
                    value["connection_id"],
                    expected.terminal_fact["catalog_digest"],
                ),
            ).fetchone()
            if conflict is not None:
                fact = parse_bounded_json(conflict["payload_json"], maximum_bytes=32_768)
                # Validate the conflicting canonical lineage and projections
                # before interpreting it. Corruption also blocks admission.
                current = self.get(fact["operation_id"])
                if current is None or current.state != "observed":
                    raise ValueError
                raise CatalogPersistenceUnavailable("catalog_observation_changed")
            return own["sequence"]

    def require_dispatch_current(self, expected: CatalogOperation) -> CatalogOperation:
        """Read the exact still-authorized dispatch before credential use or admission."""
        with self._read_snapshot():
            if type(expected) is not CatalogOperation or expected.state != "dispatch_started":
                raise ValueError
            if self.get(expected.record.payload["operation_id"]) != expected:
                raise ValueError
            self._require_current(expected.record)
            return expected

    def reserve(self, *, scope, record: CatalogOperationRecord) -> CatalogOperation:
        with self._mutation(scope):
            fact = catalog_reservation_fact(record)
            identity = record.payload["operation_id"]
            if self.get(identity) is not None:
                raise CatalogCompareAndSetLost("catalog_operation_identity_reused")
            self._require_current(record)
            event = self._append(CATALOG_EVENTS[0], fact)
            self._branes.create_brane(
                brane_id=identity, brane_type=CATALOG_OPERATION_SCHEMA_ID, source_event_id=event.id
            )
            self._write_relation(record, event)
            return self._readback(replay_catalog_event(None, event.event_type, fact))

    def mark_dispatch_started(
        self, *, scope, expected: CatalogOperation, dispatched_at_epoch_ms: int
    ):
        return self._transition(
            scope,
            expected,
            CATALOG_EVENTS[1],
            catalog_dispatch_fact(expected, dispatched_at_epoch_ms=dispatched_at_epoch_ms),
            require_current=True,
        )

    def observe(
        self,
        *,
        scope,
        expected: CatalogOperation,
        response,
        observed_at_epoch_ms: int,
        response_admission_digest: str | None,
    ):
        fact = catalog_observed_fact(
            expected,
            response=response,
            observed_at_epoch_ms=observed_at_epoch_ms,
            response_admission_digest=response_admission_digest,
        )
        return self._transition(scope, expected, CATALOG_EVENTS[2], fact, require_current=True)

    def reject(self, *, scope, expected: CatalogOperation, diagnostic_code: str):
        return self._transition(
            scope,
            expected,
            CATALOG_EVENTS[3],
            catalog_rejected_fact(expected, diagnostic_code=diagnostic_code),
            require_current=False,
        )

    def _transition(self, scope, expected, event_type, fact, *, require_current):
        with self._mutation(scope):
            if self.get(expected.record.payload["operation_id"]) != expected:
                raise CatalogCompareAndSetLost("catalog_operation_compare_and_set_lost")
            if require_current:
                self._require_current(expected.record)
            replacement = replay_catalog_event(expected, event_type, fact)
            self._append(event_type, fact)
            return self._readback(replacement)

    def rebuild(self, *, scope, operation_id: str):
        require_correlation_id(operation_id)
        with self._mutation(scope):
            current, first = self._lineage(operation_id)
            if current is None:
                raise ValueError
            brane = self._branes.get_brane(operation_id)
            if brane is None:
                self._branes.create_brane(
                    brane_id=operation_id,
                    brane_type=CATALOG_OPERATION_SCHEMA_ID,
                    source_event_id=first.id,
                )
            else:
                self._require_brane(brane, first)
            self._write_relation(current.record, first)
            return self._readback(current)

    def _lineage(self, identity):
        rows = self._connection.execute(
            """SELECT * FROM events WHERE event_type IN (
                   'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
                   'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
               AND json_extract(payload_json, '$.operation_id') = ? ORDER BY sequence LIMIT 4""",
            (identity,),
        ).fetchall()
        if len(rows) > 3:
            raise ValueError
        current = first = None
        for row in rows:
            event = event_from_row(row)
            if event.source != CATALOG_EVENT_SOURCE:
                raise ValueError
            current = replay_catalog_event(
                current,
                event.event_type,
                parse_bounded_json(row["payload_json"], maximum_bytes=32_768),
            )
            if current.record.payload["operation_id"] != identity:
                raise ValueError
            if first is None:
                first = event
                self._participants(current.record, first)
        return current, first

    def _require_current(self, record):
        value, authority = record.payload, record.payload["authority_scope"]
        self._require_recipient(record)
        connection, connection_revision = SQLiteConnectionStore(
            self._connection
        ).get_active_with_event_revision(value["connection_id"])
        grant, grant_revision = SQLiteScopedPermissionGrantStore(
            self._connection
        ).get_current_with_event_revision(**asdict(record.grant))
        if (
            connection_revision != value["connection_revision"]
            or connection_binding_digest(connection) != authority["connection_binding_digest"]
            or grant is None
            or grant_revision != value["grant_event_revision"]
            or grant.status is not ScopedPermissionGrantStatus.ACTIVE
            or grant.authority_scope != authority
        ):
            raise CatalogPersistenceUnavailable("catalog_operation_authority_stale")
        try:
            require_correlation_id(authority["remote_source_id"])
        except ValueError:
            return
        source = SQLiteRemoteSourceStore(self._connection, transactions=self._transactions).get(
            authority["remote_source_id"]
        )
        if (
            source is None
            or source.state != "active"
            or source.connection_id != value["connection_id"]
            or source.binding.digest != authority["remote_source_binding_digest"]
        ):
            raise CatalogPersistenceUnavailable("catalog_operation_source_stale")

    def _require_recipient(self, record, *, observation=False):
        authority = record.payload["authority_scope"]
        if authority["bearer_response_guard_digest"] is None:
            return
        if authority["authorization_binding_digest"] is not None:
            from branespace.data_layer.sqlite.authorizations.resource_use import (
                require_resource_observation,
                require_resource_reservation,
            )

            if observation:
                require_resource_observation(self._connection, self._transactions, record)
                return
            require_resource_reservation(
                self._connection, self._transactions, record, kind="catalog"
            )
            return
        store = SQLiteRecipientAcceptanceStore(self._connection, transactions=self._transactions)
        identity = static_mcp_recipient_acceptance_id(
            source_id=authority["remote_source_id"], connection_id=record.payload["connection_id"]
        )
        try:
            acceptance = store.get(identity)
            expected = {
                "source_binding_digest": authority["remote_source_binding_digest"],
                "client_binding_digest": authority["remote_client_binding_digest"],
                "connection_binding_digest": authority["connection_binding_digest"],
                "bearer_response_guard_digest": authority["bearer_response_guard_digest"],
                "connection_revision": record.payload["connection_revision"],
            }
            if (
                acceptance is None
                or acceptance.digest != authority["recipient_confidentiality_acceptance_digest"]
                or any(acceptance.payload[name] != item for name, item in expected.items())
            ):
                raise CatalogPersistenceUnavailable("catalog_recipient_unavailable")
            store.require_current(acceptance)
        except RecipientAcceptancePersistenceError:
            raise CatalogPersistenceUnavailable("catalog_recipient_unavailable") from None

    def _participants(self, record, first):
        value = record.payload
        parents = []
        for revision in (value["connection_revision"], value["grant_event_revision"]):
            row = self._connection.execute(
                "SELECT * FROM events WHERE sequence = ?", (revision,)
            ).fetchone()
            if row is None or revision >= first.sequence:
                raise ValueError
            parents.append(event_from_row(row))
        connection, grant = parents
        if connection.source != CONNECTION_EVENT_SOURCE:
            raise ValueError
        if connection.event_type == CONNECTION_CREATED_EVENT_TYPE:
            payload = parse_connection_created_payload(connection.payload)
        elif connection.event_type == CONNECTION_UPDATED_EVENT_TYPE:
            payload = parse_connection_updated_payload(connection.payload)
        else:
            raise ValueError
        if payload["connection_id"] != value["connection_id"] or (
            grant.source,
            grant.event_type,
        ) != (SCOPED_PERMISSION_EVENT_SOURCE, SCOPED_PERMISSION_GRANTED_EVENT_TYPE):
            raise ValueError
        expected_grant = asdict(record.grant) | {"authority_scope": value["authority_scope"]}
        if grant.payload != expected_grant:
            raise ValueError
        return (
            RelationParticipant("operation", RelationTargetType.BRANE, value["operation_id"], 1),
            RelationParticipant("connection", RelationTargetType.EVENT, connection.id, 2),
            RelationParticipant("grant", RelationTargetType.EVENT, grant.id, 3),
            RelationParticipant("reservation", RelationTargetType.EVENT, first.id, 4),
        )

    @staticmethod
    def _require_brane(brane, first):
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            CATALOG_OPERATION_SCHEMA_ID,
            first.id,
        ):
            raise ValueError

    def _write_relation(self, record, first):
        identity = record.payload["operation_id"]
        existing = self._relations.get_relation(identity)
        if existing is not None and existing.relation_type != CATALOG_OPERATION_RELATION:
            raise ValueError
        self._connection.execute("DELETE FROM relations WHERE id = ?", (identity,))
        self._relations.create_relation(
            relation_id=identity,
            relation_type=CATALOG_OPERATION_RELATION,
            participants=self._participants(record, first),
            source_event_id=first.id,
        )

    def _append(self, event_type, fact):
        return self._events.append(
            event_type=event_type,
            source=CATALOG_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=fact,
        )

    def _readback(self, expected):
        if self.get(expected.record.payload["operation_id"]) != expected:
            raise CatalogPersistenceUnavailable("catalog_operation_readback_uncertain")
        return expected

    @contextmanager
    def _read_snapshot(self):
        owns_snapshot = not self._connection.in_transaction
        with self._boundary():
            try:
                if owns_snapshot:
                    self._connection.execute("BEGIN")
                yield
            finally:
                if owns_snapshot and self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")

    @contextmanager
    def _boundary(self):
        try:
            yield
        except sqlite3.Error, ValueError, TypeError, KeyError, AttributeError:
            raise CatalogPersistenceUnavailable(
                "catalog_operation_persistence_unavailable"
            ) from None

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary():
            self._connection.execute("SAVEPOINT catalog_operation_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT catalog_operation_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT catalog_operation_mutation")
                    self._connection.execute("RELEASE SAVEPOINT catalog_operation_mutation")
                except sqlite3.Error:
                    raise CatalogPersistenceUnavailable(
                        "catalog_operation_rollback_uncertain"
                    ) from None
                raise
