"""Canonical origin-local managed contexts on one PostgreSQL session."""

import json
from dataclasses import fields, replace

from psycopg import Connection
from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.governance.identity.local_identity import (
    PostgreSQLLocalIdentityStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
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


class PostgreSQLManagedContextStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection, self._transactions = connection, transactions

    def get(self, context_id: str, *, local_principal_id: str) -> LocalManagedContext | None:
        self._local_owner(local_principal_id)
        _node_uuid(context_id)
        row = self._connection.execute(
            "SELECT * FROM local_managed_contexts WHERE context_id = %s", (context_id,)
        ).fetchone()
        first = tuple(
            _event(item)
            for item in self._connection.execute(
                "SELECT * FROM events WHERE event_type = %s "
                "AND (payload_json::jsonb->>'context_id') COLLATE \"C\" = %s "
                "ORDER BY sequence LIMIT 2",
                (MANAGED_CONTEXT_JOINED, context_id),
            ).fetchall()
        )
        recent = tuple(
            _event(item)
            for item in self._connection.execute(
                "SELECT * FROM events WHERE event_type IN (%s, %s, %s) "
                "AND (payload_json::jsonb->>'context_id') COLLATE \"C\" = %s "
                "ORDER BY sequence DESC LIMIT 2",
                (*MANAGED_CONTEXT_EVENTS, context_id),
            ).fetchall()
        )
        brane = PostgreSQLBraneStore(self._connection, self._transactions).get_brane(context_id)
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
        rows = self._connection.execute(
            "SELECT context_id FROM local_managed_contexts "
            "UNION SELECT (payload_json::jsonb->>'context_id') COLLATE \"C\" FROM events "
            "WHERE event_type IN (%s, %s, %s) "
            "UNION SELECT id FROM branes WHERE brane_type = %s ORDER BY 1",
            (*MANAGED_CONTEXT_EVENTS, MANAGED_CONTEXT_BRANE_TYPE),
        ).fetchall()
        return tuple(
            self.get(row["context_id"], local_principal_id=local_principal_id) for row in rows
        )

    def find_exact(self, local_principal_id, configuration, remote_scope):
        if not isinstance(configuration, ManagedContextConfiguration) or not isinstance(
            remote_scope, PrincipalScope
        ):
            raise ManagedContextError("Managed context selection is invalid.")
        self._local_owner(local_principal_id)
        rows = self._connection.execute(
            "SELECT context_id FROM local_managed_contexts WHERE local_principal_id = %s "
            "AND configuration_digest = %s AND remote_principal_id = %s AND remote_private_space_id = %s "
            "UNION SELECT (payload_json::jsonb->>'context_id') COLLATE \"C\" FROM events "
            "WHERE event_type = %s AND (payload_json::jsonb->>'local_principal_id') COLLATE \"C\" = %s "
            "AND (payload_json::jsonb->>'remote_principal_id') COLLATE \"C\" = %s "
            "AND (payload_json::jsonb->>'remote_private_space_id') COLLATE \"C\" = %s "
            "AND payload_json::jsonb->'configuration' = %s::jsonb",
            (
                local_principal_id,
                configuration.digest,
                remote_scope.principal_id,
                remote_scope.private_space_id,
                MANAGED_CONTEXT_JOINED,
                local_principal_id,
                remote_scope.principal_id,
                remote_scope.private_space_id,
                json.dumps(configuration.payload(), ensure_ascii=False, allow_nan=False),
            ),
        ).fetchall()
        matches = tuple(
            self.get(row["context_id"], local_principal_id=local_principal_id) for row in rows
        )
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
        self._connection.execute(
            f"INSERT INTO local_managed_contexts ({', '.join(values)}) "
            f"VALUES ({', '.join('%s' for _ in values)})",
            tuple(values.values()),
        )
        if self.get(context.context_id, local_principal_id=context.local_principal_id) != context:
            raise ManagedContextError("Managed context write differs from canonical facts.")

    def update(self, context, *, expected_revision: int, scope: TransactionScope) -> None:
        self._active(scope)
        self._local_owner(context.local_principal_id)
        row = self._connection.execute(
            "SELECT * FROM local_managed_contexts WHERE context_id = %s", (context.context_id,)
        ).fetchone()
        if row is None or type(expected_revision) is not int:
            raise ManagedContextError("Managed context revision changed.")
        previous = self._record(row)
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
            "UPDATE local_managed_contexts SET state = %s, revision = %s, source_event_id = %s "
            "WHERE context_id = %s AND revision = %s",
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
        if self._transactions._connection is not self._connection:
            raise ManagedContextError("Managed context belongs to another storage session.")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise ManagedContextError("Managed context reads require a coherent caller snapshot.")
        active = self._transactions._scope
        if active is not None:
            self._transactions.require_active_for_connection(active, connection=self._connection)
        else:
            isolation = self._connection.execute("SHOW transaction_isolation").fetchone()
            readonly = self._connection.execute("SHOW transaction_read_only").fetchone()
            if (
                isolation["transaction_isolation"] != "repeatable read"
                or readonly["transaction_read_only"] != "on"
            ):
                raise ManagedContextError(
                    "Managed context reads require a coherent caller snapshot."
                )
        identity = PostgreSQLLocalIdentityStore(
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
        if (
            first.id != context.joined_event_id
            or first.event_type != MANAGED_CONTEXT_JOINED
            or first.source != IDENTITY_EVENT_SOURCE
            or first.payload != context.payload() | {"state": "active", "revision": 1}
        ):
            raise ManagedContextError("Managed context contradicts its initial join.")
        if len(recent) != min(context.revision, 2):
            raise ManagedContextError("Managed context lifecycle history is incomplete.")
        for offset, event in enumerate(recent):
            revision = context.revision - offset
            state = "left" if revision % 2 == 0 else "active"
            event_type = (
                MANAGED_CONTEXT_JOINED
                if revision == 1
                else MANAGED_CONTEXT_LEFT
                if state == "left"
                else MANAGED_CONTEXT_REJOINED
            )
            if (
                event.source != IDENTITY_EVENT_SOURCE
                or event.event_type != event_type
                or event.payload != context.payload() | {"state": state, "revision": revision}
                or (revision == 1 and event.id != first.id)
                or (revision > 1 and event.sequence <= first.sequence)
            ):
                raise ManagedContextError("Managed context lifecycle history is inconsistent.")
        if recent[0].id != context.source_event_id or recent[0].payload != context.payload():
            raise ManagedContextError("Managed context projection is stale or inconsistent.")

    def _graph(self, context, brane, before):
        events = PostgreSQLEventStore(self._connection, self._transactions)
        brane_event = events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=MANAGED_CONTEXT_BRANE_TYPE)
        owners = PostgreSQLRelationStore(
            self._connection, self._transactions
        ).list_relations_for_target_by_types(
            target_type=RelationTargetType.BRANE,
            target_id=context.context_id,
            relation_types=(MANAGED_CONTEXT_OWNER_RELATION,),
            limit=2,
        )
        if len(owners) != 1 or owners[0].id != context.ownership_relation_id:
            raise ManagedContextError("Managed context ownership is ambiguous.")
        relation = owners[0]
        relation_event = events.get_event(relation.source_event_id)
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
