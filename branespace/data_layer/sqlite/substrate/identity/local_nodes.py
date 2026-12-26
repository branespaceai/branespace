"""Canonical personal-node enrollment custody on the caller's SQLite transaction."""

import sqlite3

from branespace.data_layer.common.agent_custody.managed.origin_records import (
    read_node_binding_projection,
    require_node_binding_history,
)
from branespace.data_layer.sqlite.serialization.json_codec import decode_json, encode_canonical_json
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.identity.contexts import SQLiteManagedContextStore
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.managed_identity import (
    LOCAL_NODE_BRANE_TYPE,
    LOCAL_NODE_CONTEXT_RELATION,
    LOCAL_NODE_EVENTS,
    LOCAL_NODE_PREPARED,
    LocalManagedNodeBinding,
    LocalNodeBindingError,
    _node_uuid,
    require_local_node_transition,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class SQLiteLocalNodeBindingStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork):
        self._connection, self._transactions = connection, transactions
        self._contexts = SQLiteManagedContextStore(connection, transactions=transactions)

    def get(self, binding_id: str, *, local_principal_id: str) -> LocalManagedNodeBinding | None:
        self._owner(local_principal_id)
        _node_uuid(binding_id)
        row = self._connection.execute(
            "SELECT * FROM local_node_bindings WHERE binding_id = ?", (binding_id,)
        ).fetchone()
        first = self._events(binding_id, first=True)
        recent = self._events(binding_id, first=False)
        brane = SQLiteBraneStore(self._connection).get_brane(binding_id)
        return read_node_binding_projection(self, row, first, recent, brane, local_principal_id)

    def for_context(self, context_id: str, *, local_principal_id: str):
        self._owner(local_principal_id)
        _node_uuid(context_id)
        rows = self._connection.execute(
            "SELECT binding_id FROM local_node_bindings WHERE context_id = ? "
            "UNION SELECT json_extract(payload_json, '$.binding_id') FROM events "
            "WHERE event_type = ? AND json_extract(payload_json, '$.context_id') = ?",
            (context_id, LOCAL_NODE_PREPARED, context_id),
        ).fetchall()
        matches = tuple(self.get(row[0], local_principal_id=local_principal_id) for row in rows)
        if len(matches) > 1 or any(value.context_id != context_id for value in matches):
            raise LocalNodeBindingError("Local context has conflicting node custody.")
        return matches[0] if matches else None

    def create(self, binding: LocalManagedNodeBinding, *, scope: TransactionScope):
        self._active(scope)
        values = self._values(binding)
        self._connection.execute(
            f"INSERT INTO local_node_bindings ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
            tuple(values.values()),
        )
        self.get(binding.binding_id, local_principal_id=binding.local_principal_id)

    def update(self, binding, *, expected_revision: int, event_type: str, scope: TransactionScope):
        self._active(scope)
        row = self._connection.execute(
            "SELECT * FROM local_node_bindings WHERE binding_id = ?", (binding.binding_id,)
        ).fetchone()
        if (
            row is None
            or type(expected_revision) is not int
            or row["revision"] != expected_revision
        ):
            raise LocalNodeBindingError("Local node custody revision changed.")
        require_local_node_transition(self._record(row), binding, event_type)
        changed = self._connection.execute(
            "UPDATE local_node_bindings SET revision = ?, payload_json = ?, source_event_id = ? "
            "WHERE binding_id = ? AND revision = ?",
            (
                binding.revision,
                encode_canonical_json(binding.payload()),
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
        if not self._connection.in_transaction:
            raise LocalNodeBindingError("Local node reads require a coherent caller snapshot.")
        identity = SQLiteLocalIdentityStore(
            self._connection, transactions=self._transactions
        ).read()
        if identity is None or identity.principal_id != local_principal_id:
            raise LocalNodeBindingError("Local node requires the canonical personal principal.")

    def _events(self, binding_id, *, first):
        types = (LOCAL_NODE_PREPARED,) if first else LOCAL_NODE_EVENTS
        order = "ASC" if first else "DESC"
        return tuple(
            event_from_row(row)
            for row in self._connection.execute(
                f"SELECT * FROM events WHERE event_type IN ({','.join('?' for _ in types)}) "
                f"AND json_extract(payload_json, '$.binding_id') = ? ORDER BY sequence {order} LIMIT 2",
                (*types, binding_id),
            ).fetchall()
        )

    @staticmethod
    def _record(row):
        return LocalManagedNodeBinding.from_payload(
            decode_json(row["payload_json"]),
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
            "payload_json": encode_canonical_json(binding.payload()),
            "prepared_event_id": binding.prepared_event_id,
            "source_event_id": binding.source_event_id,
        }

    @staticmethod
    def _history(binding, first, recent):
        return require_node_binding_history(binding, first, recent)

    def _graph(self, binding, brane, before):
        events = SQLiteEventStore(self._connection)
        brane_event = events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=LOCAL_NODE_BRANE_TYPE)
        relations = SQLiteRelationStore(self._connection).list_relations_for_target_by_types(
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
