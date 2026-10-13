"""Local context projections validated against complete canonical lifecycle facts."""

import sqlite3
from dataclasses import fields, replace

from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE, PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_CONTEXT_BRANE_TYPE,
    MANAGED_CONTEXT_EVENTS,
    MANAGED_CONTEXT_JOINED,
    MANAGED_CONTEXT_LEFT,
    MANAGED_CONTEXT_OWNER_RELATION,
    MANAGED_CONTEXT_REJOINED,
    LocalManagedContext,
    ManagedContextConfiguration,
    ManagedContextError,
    _node_uuid,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class SQLiteManagedContextStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def get(self, context_id: str, *, local_principal_id: str) -> LocalManagedContext | None:
        self._local_owner(local_principal_id)
        _node_uuid(context_id)
        row = self._connection.execute(
            "SELECT * FROM local_managed_contexts WHERE context_id = ?", (context_id,)
        ).fetchone()
        first = tuple(
            event_from_row(item)
            for item in self._connection.execute(
                "SELECT * FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.context_id') = ? COLLATE BINARY "
                "ORDER BY sequence LIMIT 2",
                (MANAGED_CONTEXT_JOINED, context_id),
            ).fetchall()
        )
        recent = tuple(
            event_from_row(item)
            for item in self._connection.execute(
                "SELECT * FROM events WHERE event_type IN (?, ?, ?) "
                "AND json_extract(payload_json, '$.context_id') = ? COLLATE BINARY "
                "ORDER BY sequence DESC LIMIT 2",
                (*MANAGED_CONTEXT_EVENTS, context_id),
            ).fetchall()
        )
        brane = SQLiteBraneStore(self._connection).get_brane(context_id)
        if row is None and not first and not recent and brane is None:
            return None
        if row is None or len(first) != 1 or not recent or brane is None:
            raise ManagedContextError("Managed context projection needs repair.")
        context = self._record(row)
        if context.local_principal_id != local_principal_id:
            raise ManagedContextError("Managed context does not belong to this local principal.")
        if context.configuration.digest != row["configuration_digest"]:
            raise ManagedContextError("Managed context configuration digest differs.")
        self._history(context, first[0], recent)
        self._graph(context, brane, first[0].sequence)
        return context

    def list(self, local_principal_id: str) -> tuple[LocalManagedContext, ...]:
        self._local_owner(local_principal_id)
        # Include canonical identities as well as rows so a deleted/stale
        # projection cannot hide an existing context and allow a replacement.
        rows = self._connection.execute(
            "SELECT context_id FROM local_managed_contexts "
            "UNION SELECT json_extract(payload_json, '$.context_id') FROM events "
            "WHERE event_type IN (?, ?, ?) "
            "UNION SELECT id FROM branes WHERE brane_type = ? ORDER BY 1",
            (*MANAGED_CONTEXT_EVENTS, MANAGED_CONTEXT_BRANE_TYPE),
        ).fetchall()
        return tuple(self.get(row[0], local_principal_id=local_principal_id) for row in rows)

    def find_exact(
        self,
        local_principal_id: str,
        configuration: ManagedContextConfiguration,
        remote_scope: PrincipalScope,
    ) -> LocalManagedContext | None:
        if not isinstance(configuration, ManagedContextConfiguration) or not isinstance(
            remote_scope, PrincipalScope
        ):
            raise ManagedContextError("Managed context selection is invalid.")
        self._local_owner(local_principal_id)
        rows = self._connection.execute(
            "SELECT context_id FROM local_managed_contexts WHERE local_principal_id = ? "
            "AND configuration_digest = ? AND remote_principal_id = ? AND remote_private_space_id = ? "
            "UNION SELECT json_extract(payload_json, '$.context_id') FROM events "
            "WHERE event_type = ? AND json_extract(payload_json, '$.local_principal_id') = ? "
            "AND json_extract(payload_json, '$.remote_principal_id') = ? "
            "AND json_extract(payload_json, '$.remote_private_space_id') = ? "
            "AND json_extract(payload_json, '$.configuration') = ? COLLATE BINARY",
            (
                local_principal_id,
                configuration.digest,
                remote_scope.principal_id,
                remote_scope.private_space_id,
                MANAGED_CONTEXT_JOINED,
                local_principal_id,
                remote_scope.principal_id,
                remote_scope.private_space_id,
                encode_canonical_json(configuration.payload()),
            ),
        ).fetchall()
        matches = tuple(self.get(row[0], local_principal_id=local_principal_id) for row in rows)
        if len(matches) > 1 or any(
            context.configuration != configuration or context.remote_scope != remote_scope
            for context in matches
        ):
            raise ManagedContextError("Managed context has conflicting local identities.")
        return matches[0] if matches else None

    def create(self, context: LocalManagedContext, *, scope: TransactionScope) -> None:
        self._active(scope)
        self._local_owner(context.local_principal_id)
        values = self._values(context)
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        self._connection.execute(
            f"INSERT INTO local_managed_contexts ({columns}) VALUES ({placeholders})",
            tuple(values.values()),
        )
        if self.get(context.context_id, local_principal_id=context.local_principal_id) != context:
            raise ManagedContextError("Managed context write differs from canonical facts.")

    def update(
        self, context: LocalManagedContext, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        self._local_owner(context.local_principal_id)
        current = self._connection.execute(
            "SELECT * FROM local_managed_contexts WHERE context_id = ?", (context.context_id,)
        ).fetchone()
        if current is None or type(expected_revision) is not int:
            raise ManagedContextError("Managed context revision changed.")
        previous = self._record(current)
        if (
            previous.revision != expected_revision
            or context.revision != expected_revision + 1
            or previous.state == context.state
            or replace(
                previous,
                state=context.state,
                revision=context.revision,
                source_event_id=context.source_event_id,
            )
            != context
        ):
            raise ManagedContextError("Managed context transition changes immutable facts.")
        changed = self._connection.execute(
            "UPDATE local_managed_contexts SET state = ?, revision = ?, source_event_id = ? "
            "WHERE context_id = ? AND revision = ?",
            (
                context.state,
                context.revision,
                context.source_event_id,
                context.context_id,
                expected_revision,
            ),
        ).rowcount
        if changed != 1:
            raise ManagedContextError("Managed context revision changed.")
        self.get(context.context_id, local_principal_id=context.local_principal_id)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _local_owner(self, local_principal_id):
        if not self._connection.in_transaction:
            raise ManagedContextError("Managed context reads require a coherent caller snapshot.")
        identity = SQLiteLocalIdentityStore(
            self._connection, transactions=self._transactions
        ).read()
        if identity is None or identity.principal_id != local_principal_id:
            raise ManagedContextError("Managed context requires this home's canonical principal.")

    @staticmethod
    def _record(row):
        configuration = ManagedContextConfiguration(
            **{
                item.name: row["remote_context_id" if item.name == "context_id" else item.name]
                for item in fields(ManagedContextConfiguration)
            }
        )
        return LocalManagedContext(
            row["context_id"],
            row["ownership_relation_id"],
            row["local_principal_id"],
            configuration,
            PrincipalScope(row["remote_principal_id"], row["remote_private_space_id"]),
            row["state"],
            row["revision"],
            row["joined_event_id"],
            row["source_event_id"],
        )

    @staticmethod
    def _values(context):
        return {
            "context_id": context.context_id,
            "ownership_relation_id": context.ownership_relation_id,
            "local_principal_id": context.local_principal_id,
            "configuration_digest": context.configuration.digest,
            **{
                "remote_context_id" if key == "context_id" else key: value
                for key, value in context.configuration.payload().items()
            },
            "remote_principal_id": context.remote_scope.principal_id,
            "remote_private_space_id": context.remote_scope.private_space_id,
            "state": context.state,
            "revision": context.revision,
            "joined_event_id": context.joined_event_id,
            "source_event_id": context.source_event_id,
        }

    @staticmethod
    def _history(context, first, recent):
        expected = context.payload() | {"state": "active", "revision": 1}
        if (
            first.id != context.joined_event_id
            or first.event_type != MANAGED_CONTEXT_JOINED
            or first.source != IDENTITY_EVENT_SOURCE
            or first.payload != expected
        ):
            raise ManagedContextError("Managed context contradicts its initial join.")
        if len(recent) != min(context.revision, 2):
            raise ManagedContextError("Managed context lifecycle history is incomplete.")
        # Full snapshots make the initial identity and adjacent current
        # transition sufficient for admission; do not replay all historical joins.
        for offset, event in enumerate(recent):
            revision = context.revision - offset
            state = "left" if revision % 2 == 0 else "active"
            event_type = (
                MANAGED_CONTEXT_JOINED
                if revision == 1
                else (MANAGED_CONTEXT_LEFT if state == "left" else MANAGED_CONTEXT_REJOINED)
            )
            expected = context.payload() | {"state": state, "revision": revision}
            if (
                event.source != IDENTITY_EVENT_SOURCE
                or event.event_type != event_type
                or event.payload != expected
                or (revision == 1 and event.id != first.id)
                or (revision > 1 and event.sequence <= first.sequence)
            ):
                raise ManagedContextError("Managed context lifecycle history is inconsistent.")
        if recent[0].id != context.source_event_id or recent[0].payload != context.payload():
            raise ManagedContextError("Managed context projection is stale or inconsistent.")

    def _graph(self, context, brane, before):
        events = SQLiteEventStore(self._connection)
        brane_event = events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=MANAGED_CONTEXT_BRANE_TYPE)
        relations = SQLiteRelationStore(self._connection)
        owners = relations.list_relations_for_target_by_types(
            target_type=RelationTargetType.BRANE,
            target_id=context.context_id,
            relation_types=(MANAGED_CONTEXT_OWNER_RELATION,),
            limit=2,
        )
        if len(owners) != 1 or owners[0].id != context.ownership_relation_id:
            raise ManagedContextError("Managed context ownership is ambiguous.")
        relation = owners[0]
        relation_event = None if relation is None else events.get_event(relation.source_event_id)
        require_relation_fact(
            relation,
            relation_event,
            relation_type=MANAGED_CONTEXT_OWNER_RELATION,
            participants=(
                RelationParticipant(
                    "owner", RelationTargetType.BRANE, context.local_principal_id, 1
                ),
                RelationParticipant("context", RelationTargetType.BRANE, context.context_id, 2),
            ),
        )
        if not brane_event.sequence < relation_event.sequence < before:
            raise ManagedContextError("Managed context graph causality is invalid.")
