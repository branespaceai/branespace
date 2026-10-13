"""Canonical origin enrollment custody on the caller's PostgreSQL transaction."""

import json
from dataclasses import replace

from psycopg import Connection
from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.governance.identity.contexts import (
    PostgreSQLManagedContextStore,
)
from branespace.data_layer.postgresql.governance.identity.local_identity import (
    PostgreSQLLocalIdentityStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE
from branespace.kernel.domain.governance.managed_identity import (
    LOCAL_NODE_BRANE_TYPE,
    LOCAL_NODE_CONTEXT_RELATION,
    LOCAL_NODE_EVENTS,
    LOCAL_NODE_PREPARED,
    LocalManagedNodeBinding,
    LocalNodeBindingError,
    _node_uuid,
    require_local_node_context,
    require_local_node_transition,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class PostgreSQLLocalNodeBindingStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork):
        self._connection, self._transactions = connection, transactions
        self._contexts = PostgreSQLManagedContextStore(connection, transactions=transactions)

    def get(self, binding_id: str, *, local_principal_id: str) -> LocalManagedNodeBinding | None:
        self._owner(local_principal_id)
        _node_uuid(binding_id)
        row = self._connection.execute(
            "SELECT * FROM local_node_bindings WHERE binding_id = %s", (binding_id,)
        ).fetchone()
        first, recent = self._events(binding_id, first=True), self._events(binding_id, first=False)
        brane = PostgreSQLBraneStore(self._connection, self._transactions).get_brane(binding_id)
        if row is None and not first and not recent and brane is None:
            return None
        if row is None or len(first) != 1 or not recent or brane is None:
            raise LocalNodeBindingError("Local node projection needs repair.")
        binding = self._record(row)
        if binding.local_principal_id != local_principal_id or any(
            row[key] != value for key, value in self._values(binding).items()
        ):
            raise LocalNodeBindingError("Local node projection differs from canonical custody.")
        context = self._contexts.get(binding.context_id, local_principal_id=local_principal_id)
        require_local_node_context(binding, context)
        if binding.context_revision > context.revision:
            raise LocalNodeBindingError("Local node context revision is inconsistent.")
        self._history(binding, first[0], recent)
        self._graph(binding, brane, first[0].sequence)
        return binding

    def for_context(self, context_id: str, *, local_principal_id: str):
        self._owner(local_principal_id)
        _node_uuid(context_id)
        rows = self._connection.execute(
            "SELECT binding_id FROM local_node_bindings WHERE context_id = %s "
            "UNION SELECT (payload_json::jsonb->>'binding_id') COLLATE \"C\" FROM events "
            "WHERE event_type = %s AND (payload_json::jsonb->>'context_id') COLLATE \"C\" = %s",
            (context_id, LOCAL_NODE_PREPARED, context_id),
        ).fetchall()
        matches = tuple(
            self.get(row["binding_id"], local_principal_id=local_principal_id) for row in rows
        )
        if len(matches) > 1 or any(value.context_id != context_id for value in matches):
            raise LocalNodeBindingError("Local context has conflicting node custody.")
        return matches[0] if matches else None

    def create(self, binding: LocalManagedNodeBinding, *, scope: TransactionScope):
        self._active(scope)
        values = self._values(binding)
        self._connection.execute(
            f"INSERT INTO local_node_bindings ({', '.join(values)}) "
            f"VALUES ({', '.join('%s' for _ in values)})",
            tuple(values.values()),
        )
        self.get(binding.binding_id, local_principal_id=binding.local_principal_id)

    def update(self, binding, *, expected_revision: int, event_type: str, scope: TransactionScope):
        self._active(scope)
        row = self._connection.execute(
            "SELECT * FROM local_node_bindings WHERE binding_id = %s", (binding.binding_id,)
        ).fetchone()
        if (
            row is None
            or type(expected_revision) is not int
            or row["revision"] != expected_revision
        ):
            raise LocalNodeBindingError("Local node custody revision changed.")
        require_local_node_transition(self._record(row), binding, event_type)
        changed = self._connection.execute(
            "UPDATE local_node_bindings SET revision = %s, payload_json = %s, source_event_id = %s "
            "WHERE binding_id = %s AND revision = %s",
            (
                binding.revision,
                self._values(binding)["payload_json"],
                binding.source_event_id,
                binding.binding_id,
                expected_revision,
            ),
        ).rowcount
        if changed != 1:
            raise LocalNodeBindingError("Local node custody revision changed.")
        self.get(binding.binding_id, local_principal_id=binding.local_principal_id)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _owner(self, local_principal_id):
        if self._transactions._connection is not self._connection:
            raise LocalNodeBindingError("Local node belongs to another storage session.")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise LocalNodeBindingError("Local node reads require a coherent caller snapshot.")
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
                raise LocalNodeBindingError("Local node reads require a coherent caller snapshot.")
        identity = PostgreSQLLocalIdentityStore(
            self._connection, transactions=self._transactions
        ).read()
        if identity is None or identity.principal_id != local_principal_id:
            raise LocalNodeBindingError("Local node requires the canonical personal principal.")

    def _events(self, binding_id, *, first):
        types = (LOCAL_NODE_PREPARED,) if first else LOCAL_NODE_EVENTS
        order = "ASC" if first else "DESC"
        return tuple(
            _event(row)
            for row in self._connection.execute(
                f"SELECT * FROM events WHERE event_type IN ({','.join('%s' for _ in types)}) "
                f"AND (payload_json::jsonb->>'binding_id') COLLATE \"C\" = %s ORDER BY sequence {order} LIMIT 2",
                (*types, binding_id),
            ).fetchall()
        )

    @staticmethod
    def _record(row):
        return LocalManagedNodeBinding.from_payload(
            json.loads(row["payload_json"], object_pairs_hook=json_object_without_duplicate_keys),
            prepared_event_id=row["prepared_event_id"],
            source_event_id=row["source_event_id"],
        )

    @staticmethod
    def _values(binding):
        return {
            "binding_id": binding.binding_id,
            "context_id": binding.context_id,
            "local_principal_id": binding.local_principal_id,
            "credential_id": binding.manifest.credential_id,
            "revision": binding.revision,
            "payload_json": json.dumps(
                binding.payload(),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ),
            "prepared_event_id": binding.prepared_event_id,
            "source_event_id": binding.source_event_id,
        }

    @staticmethod
    def _history(binding, first, recent):
        initial = LocalManagedNodeBinding.from_payload(
            first.payload, prepared_event_id=first.id, source_event_id=first.id
        )
        expected = replace(
            binding,
            context_revision=initial.context_revision,
            vault_confirmed=False,
            state="prepared",
            node_id=None,
            node_revision=None,
            revision=1,
            prepared_event_id=first.id,
            source_event_id=first.id,
        )
        if (
            initial != expected
            or initial.context_revision > binding.context_revision
            or first.id != binding.prepared_event_id
            or first.source != IDENTITY_EVENT_SOURCE
            or recent[0].source != IDENTITY_EVENT_SOURCE
            or recent[0].id != binding.source_event_id
            or recent[0].payload != binding.payload()
            or len(recent) != min(binding.revision, 2)
        ):
            raise LocalNodeBindingError("Local node canonical history is inconsistent.")
        if binding.revision == 1:
            if recent[0] != first:
                raise LocalNodeBindingError("Local node preparation is ambiguous.")
            return
        previous = LocalManagedNodeBinding.from_payload(
            recent[1].payload, prepared_event_id=first.id, source_event_id=recent[1].id
        )
        if recent[1].source != IDENTITY_EVENT_SOURCE or first.sequence > recent[1].sequence:
            raise LocalNodeBindingError("Local node transition provenance is inconsistent.")
        require_local_node_transition(previous, binding, recent[0].event_type)

    def _graph(self, binding, brane, before):
        events = PostgreSQLEventStore(self._connection, self._transactions)
        brane_event = events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=LOCAL_NODE_BRANE_TYPE)
        relations = PostgreSQLRelationStore(
            self._connection, self._transactions
        ).list_relations_for_target_by_types(
            target_type=RelationTargetType.BRANE,
            target_id=binding.binding_id,
            relation_types=(LOCAL_NODE_CONTEXT_RELATION,),
            limit=2,
        )
        if len(relations) != 1 or relations[0].id != binding.context_relation_id:
            raise LocalNodeBindingError("Local node context ownership is ambiguous.")
        relation = relations[0]
        relation_event = events.get_event(relation.source_event_id)
        require_relation_fact(
            relation,
            relation_event,
            relation_type=LOCAL_NODE_CONTEXT_RELATION,
            participants=(
                RelationParticipant("context", RelationTargetType.BRANE, binding.context_id, 1),
                RelationParticipant(
                    "node_binding", RelationTargetType.BRANE, binding.binding_id, 2
                ),
            ),
        )
        if not brane_event.sequence < relation_event.sequence < before:
            raise LocalNodeBindingError("Local node graph causality is inconsistent.")
