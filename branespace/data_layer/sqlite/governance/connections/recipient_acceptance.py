"""Recipient consent/fence metadata with canonical grant and connection ancestry."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import asdict

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    connection_binding_digest,
    parse_connection_created_payload,
    parse_connection_updated_payload,
)
from branespace.kernel.domain.tools.agent.authority.scopes import McpAuthorityScope
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.operations import CATALOG_CALLER_PLUGIN_ID
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
    RECIPIENT_ACCEPTANCE_EVENTS,
    RECIPIENT_ACCEPTANCE_RELATION,
    STATIC_MCP_RECIPIENT_SCHEMA_ID,
    StaticMcpRecipientAcceptance,
    recipient_accepted_event,
    recipient_invalidated_event,
    replay_recipient_acceptance,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptanceConflict as RecipientAcceptanceConflict,
)
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptancePersistenceError as RecipientAcceptancePersistenceError,
)


class SQLiteRecipientAcceptanceStore:
    def __init__(self, connection, *, transactions):
        self._connection, self._transactions = connection, transactions
        self._events, self._branes = SQLiteEventStore(connection), SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def get(self, acceptance_id):
        require_correlation_id(acceptance_id)
        with self._read_snapshot():
            current, first, relation_event = self._lineage(acceptance_id)
            brane = self._branes.get_brane(acceptance_id)
            if current is None:
                relation_id = str(
                    uuid.uuid5(uuid.UUID(acceptance_id), RECIPIENT_ACCEPTANCE_RELATION)
                )
                if brane is not None or self._relations.get_relation(relation_id) is not None:
                    raise ValueError
                return None
            self._require_brane(brane, first)
            self._require_relation(current, relation_event)
            return current

    def require_current(self, expected):
        with self._read_snapshot():
            if (
                type(expected) is not StaticMcpRecipientAcceptance
                or expected.payload["state"] != "accepted"
                or self.get(expected.payload["acceptance_id"]) != expected
            ):
                raise RecipientAcceptanceConflict("recipient_acceptance_stale")
            self._require_current_connection(expected)
            return expected

    def accept(
        self,
        *,
        scope,
        expected,
        replacement,
        presenter_origin,
        presenter_decision_proof_digest,
        catalog_grant_event_id,
    ):
        """Metadata participant; host proof/policy and grant share this transaction."""
        with self._mutation(scope):
            payload = recipient_accepted_event(
                expected,
                replacement,
                presenter_origin=presenter_origin,
                presenter_decision_proof_digest=presenter_decision_proof_digest,
                catalog_grant_event_id=catalog_grant_event_id,
            )
            if self.get(replacement.payload["acceptance_id"]) != expected:
                raise RecipientAcceptanceConflict("recipient_acceptance_revision_conflict")
            self._require_current_connection(replacement)
            grant_event, grant = self._require_grant_event(replacement, catalog_grant_event_id)
            record, revision = SQLiteScopedPermissionGrantStore(
                self._connection
            ).get_current_with_event_revision(**asdict(grant))
            if (
                record is None
                or record.status is not ScopedPermissionGrantStatus.ACTIVE
                or revision != grant_event.sequence
            ):
                raise RecipientAcceptanceConflict("recipient_acceptance_grant_stale")
            event = self._append(RECIPIENT_ACCEPTANCE_EVENTS[0], payload)
            if expected is None:
                self._branes.create_brane(
                    brane_id=replacement.payload["acceptance_id"],
                    brane_type=STATIC_MCP_RECIPIENT_SCHEMA_ID,
                    source_event_id=event.id,
                )
            self._write_relation(replacement, event.id)
            if self.get(replacement.payload["acceptance_id"]) != replacement:
                raise ValueError
            return replacement

    def invalidate(self, *, scope, expected):
        """Can share a catalog rejection transaction; no invocation settlement is invented."""
        with self._mutation(scope):
            payload = recipient_invalidated_event(expected)
            invalidated = replay_recipient_acceptance(
                expected, RECIPIENT_ACCEPTANCE_EVENTS[1], payload
            )
            current = self.get(expected.payload["acceptance_id"])
            if current == invalidated:
                return current
            if current != expected:
                raise RecipientAcceptanceConflict("recipient_acceptance_revision_conflict")
            self._append(RECIPIENT_ACCEPTANCE_EVENTS[1], payload)
            if self.get(expected.payload["acceptance_id"]) != invalidated:
                raise ValueError
            return invalidated

    def rebuild(self, *, scope, acceptance_id):
        """Reconstruct metadata projections only; never issue a grant or acceptance."""
        require_correlation_id(acceptance_id)
        with self._mutation(scope):
            current, first, relation_event = self._lineage(acceptance_id)
            if current is None:
                raise ValueError
            brane = self._branes.get_brane(acceptance_id)
            if brane is None:
                self._branes.create_brane(
                    brane_id=acceptance_id,
                    brane_type=STATIC_MCP_RECIPIENT_SCHEMA_ID,
                    source_event_id=first.id,
                )
            else:
                self._require_brane(brane, first)
            self._write_relation(current, relation_event.id)
            if self.get(acceptance_id) != current:
                raise ValueError
            return current

    def _lineage(self, identity):
        rows = self._connection.execute(
            """SELECT * FROM events WHERE event_type IN (?, ?)
               AND json_extract(payload_json, '$.acceptance_id') = ? ORDER BY sequence""",
            (*RECIPIENT_ACCEPTANCE_EVENTS, identity),
        )
        current = first = relation_event = None
        for row in rows:
            event = event_from_row(row)
            if (event.source, event.actor_id) != (
                RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
                "local.node.operator",
            ):
                raise ValueError
            payload = parse_bounded_json(row["payload_json"], maximum_bytes=8192)
            current = replay_recipient_acceptance(current, event.event_type, payload)
            if current.payload["acceptance_id"] != identity:
                raise ValueError
            self._require_connection_event(current, before_sequence=event.sequence)
            if event.event_type == RECIPIENT_ACCEPTANCE_EVENTS[0]:
                grant_event, _ = self._require_grant_event(
                    current, payload["catalog_grant_event_id"]
                )
                if not grant_event.sequence < event.sequence:
                    raise ValueError
                relation_event = event
            if first is None:
                first = event
        return current, first, relation_event

    def _require_grant_event(self, record, event_id):
        require_correlation_id(event_id)
        event = self._events.get_event(event_id)
        if event is None or (event.source, event.event_type, event.actor_id) != (
            SCOPED_PERMISSION_EVENT_SOURCE,
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
            "local.node.operator",
        ):
            raise ValueError
        value = event.payload
        if set(value) != {
            "caller_plugin_id",
            "capability_name",
            "risk_class",
            "authority_scope_schema_id",
            "authority_scope",
            "authority_scope_digest",
        }:
            raise ValueError
        grant = ScopedPermissionGrant(
            **{key: item for key, item in value.items() if key != "authority_scope"}
        )
        if (grant.caller_plugin_id, grant.capability_name, grant.authority_scope_schema_id) != (
            CATALOG_CALLER_PLUGIN_ID,
            "mcp.catalog.read",
            "mcp.catalog.read.authority_scope.v1",
        ):
            raise ValueError
        authority = McpAuthorityScope(grant.authority_scope_schema_id, value["authority_scope"])
        if authority.digest != grant.authority_scope_digest:
            raise ValueError
        expected = {
            "remote_source_id": record.payload["source_id"],
            "remote_source_binding_digest": record.payload["source_binding_digest"],
            "remote_client_binding_digest": record.payload["client_binding_digest"],
            "connection_binding_digest": record.payload["connection_binding_digest"],
            "bearer_response_guard_digest": record.payload["bearer_response_guard_digest"],
            "recipient_confidentiality_acceptance_digest": record.digest,
            "authorization_binding_digest": None,
        }
        if any(authority.payload[name] != item for name, item in expected.items()):
            raise ValueError
        return event, grant

    def _require_current_connection(self, record):
        value = record.payload
        connection, revision = SQLiteConnectionStore(
            self._connection
        ).get_active_with_event_revision(value["connection_id"])
        event = self._events.get_event(value["connection_event_id"])
        if (
            revision != value["connection_revision"]
            or event is None
            or event.sequence != revision
            or connection_binding_digest(connection) != value["connection_binding_digest"]
            or "bearer_token" not in connection.secret_refs
        ):
            raise RecipientAcceptanceConflict("recipient_acceptance_connection_stale")

    def _require_connection_event(self, record, *, before_sequence):
        value = record.payload
        event = self._events.get_event(value["connection_event_id"])
        if (
            event is None
            or event.source != CONNECTION_EVENT_SOURCE
            or not event.sequence < before_sequence
        ):
            raise ValueError
        parser = {
            CONNECTION_CREATED_EVENT_TYPE: parse_connection_created_payload,
            CONNECTION_UPDATED_EVENT_TYPE: parse_connection_updated_payload,
        }.get(event.event_type)
        if parser is None:
            raise ValueError
        connection = parser(event.payload)
        if (
            event.sequence != value["connection_revision"]
            or connection["connection_id"] != value["connection_id"]
            or "bearer_token" not in connection["secret_refs"]
        ):
            raise ValueError

    @staticmethod
    def _require_brane(brane, first):
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            STATIC_MCP_RECIPIENT_SCHEMA_ID,
            first.id,
        ):
            raise ValueError

    def _require_relation(self, record, event):
        relation = self._relations.get_relation(record.relation_id)
        related = tuple(
            item
            for item in self._relations.list_relations_for_brane(record.payload["acceptance_id"])
            if item.relation_type == RECIPIENT_ACCEPTANCE_RELATION
        )
        if (
            relation is None
            or related != (relation,)
            or (
                relation.relation_type,
                relation.participants,
                relation.source_event_id,
                relation.weight,
                relation.schema_version,
            )
            != (RECIPIENT_ACCEPTANCE_RELATION, record.relation_participants, event.id, 1.0, 1)
        ):
            raise ValueError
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
            for a, b in (record.relation_participants, record.relation_participants[::-1])
        )
        actual = self._connection.execute(
            "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation.id,)
        ).fetchall()
        if sorted(tuple(row) for row in actual) != expected:
            raise ValueError

    def _write_relation(self, record, event_id):
        relation = self._relations.get_relation(record.relation_id)
        if relation is not None and relation.relation_type != RECIPIENT_ACCEPTANCE_RELATION:
            raise ValueError
        self._connection.execute("DELETE FROM relations WHERE id = ?", (record.relation_id,))
        self._relations.create_relation(
            relation_id=record.relation_id,
            relation_type=RECIPIENT_ACCEPTANCE_RELATION,
            participants=record.relation_participants,
            source_event_id=event_id,
        )

    def _append(self, event_type, payload):
        return self._events.append(
            event_type=event_type,
            source=RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=payload,
        )

    @contextmanager
    def _boundary(self):
        try:
            yield
        except sqlite3.Error, ValueError, TypeError, KeyError, AttributeError:
            raise RecipientAcceptancePersistenceError(
                "recipient_acceptance_persistence_unavailable"
            ) from None

    @contextmanager
    def _read_snapshot(self):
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
        with self._boundary(), repository_write(self, scope):
            self._connection.execute("SAVEPOINT recipient_acceptance_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT recipient_acceptance_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT recipient_acceptance_mutation")
                    self._connection.execute("RELEASE SAVEPOINT recipient_acceptance_mutation")
                except BaseException:
                    from branespace.data_layer.sqlite.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(
                        self._connection, transactions=self._transactions
                    )
                    raise TransactionRollbackOutcomeUnknownError(
                        "recipient_acceptance_rollback_unknown"
                    ) from None
                raise
