"""Canonical origin enrollment custody on the caller's SQLServer transaction."""

import json
from dataclasses import replace

from pyodbc import Connection

from branespace.data_layer.sqlserver.database.event_queries import (
    identity_facts,
    identity_key,
    identity_match,
)
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.governance.identity.contexts import (
    SQLServerManagedContextStore,
)
from branespace.data_layer.sqlserver.governance.identity.local_identity import (
    SQLServerLocalIdentityStore,
)
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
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
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class SQLServerLocalNodeBindingStore:
    def __init__(self, connection: Connection, *, transactions: SQLServerUnitOfWork):
        self._connection, self._transactions = (connection, transactions)
        self._contexts = SQLServerManagedContextStore(connection, transactions=transactions)

    def get(self, binding_id: str, *, local_principal_id: str) -> LocalManagedNodeBinding | None:
        self._owner(local_principal_id)
        _node_uuid(binding_id)
        record = row(
            self._connection,
            "SELECT * FROM local_node_bindings WHERE binding_id=%(binding_id)s",
            {"binding_id": binding_id},
        )
        first, recent = (
            self._events(binding_id, first=True),
            self._events(binding_id, first=False),
        )
        brane = SQLServerBraneStore(self._connection, self._transactions).get_brane(binding_id)
        if record is None and (not first) and (not recent) and (brane is None):
            return None
        if record is None or len(first) != 1 or (not recent) or (brane is None):
            raise LocalNodeBindingError("Local node projection needs repair.")
        binding = self._record(record)
        if binding.local_principal_id != local_principal_id or any(
            (record[key] != value for key, value in self._values(binding).items())
        ):
            raise LocalNodeBindingError("Local node projection differs from canonical custody.")
        context = self._contexts.get(binding.context_id, local_principal_id=local_principal_id)
        require_local_node_context(binding, context)
        if binding.context_revision > context.revision:
            raise LocalNodeBindingError("Local node context revision is inconsistent.")
        self._history(binding, first[0], recent)
        self._graph(binding, brane, first[0].sequence)
        return binding

    def for_context(
        self, context_id: str, *, local_principal_id: str
    ) -> LocalManagedNodeBinding | None:
        self._owner(local_principal_id)
        _node_uuid(context_id)
        candidates = rows(
            self._connection,
            (
                f"SELECT binding_id FROM local_node_bindings WHERE context_id=%(context_id)s "
                f"UNION SELECT "
                f"{identity_key('binding_id')}"
                f" FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('context_id')}"
            ),
            {"context_id": context_id, "kind": LOCAL_NODE_PREPARED},
        )
        matches = tuple(
            self.get(record["binding_id"], local_principal_id=local_principal_id)
            for record in candidates
        )
        if len(matches) > 1 or any(
            value is None or value.context_id != context_id for value in matches
        ):
            raise LocalNodeBindingError("Local context has conflicting node custody.")
        return matches[0] if matches else None

    def create(self, binding: LocalManagedNodeBinding, *, scope: TransactionScope) -> None:
        self._active(scope)
        values = self._values(binding)
        execute(
            self._connection,
            "INSERT INTO local_node_bindings ("
            + ", ".join(values)
            + ") VALUES ("
            + ", ".join(f"%({key})s" for key in values)
            + ")",
            values,
        )
        self.get(binding.binding_id, local_principal_id=binding.local_principal_id)

    def update(
        self,
        binding: LocalManagedNodeBinding,
        *,
        expected_revision: int,
        event_type: str,
        scope: TransactionScope,
    ) -> None:
        self._active(scope)
        record = row(
            self._connection,
            "SELECT * FROM local_node_bindings WHERE binding_id=%(binding_id)s",
            {"binding_id": binding.binding_id},
        )
        if (
            record is None
            or type(expected_revision) is not int
            or record["revision"] != expected_revision
        ):
            raise LocalNodeBindingError("Local node custody revision changed.")
        require_local_node_transition(self._record(record), binding, event_type)
        changed = execute(
            self._connection,
            (
                "UPDATE local_node_bindings SET revision=%(revision)s,payload_json=%(payload_js"
                "on)s,source_event_id=%(source_event_id)s WHERE binding_id=%(binding_id)s AND "
                "revision=%(expected_revision)s"
            ),
            {
                "revision": binding.revision,
                "payload_json": self._values(binding)["payload_json"],
                "source_event_id": binding.source_event_id,
                "binding_id": binding.binding_id,
                "expected_revision": expected_revision,
            },
        )
        if changed != 1:
            raise LocalNodeBindingError("Local node custody revision changed.")
        self.get(binding.binding_id, local_principal_id=binding.local_principal_id)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _owner(self, local_principal_id):
        try:
            self._transactions.require_readable(self._connection)
        except TransactionScopeError:
            raise LocalNodeBindingError(
                "Local node reads require this session's caller snapshot."
            ) from None
        identity = SQLServerLocalIdentityStore(
            self._connection, transactions=self._transactions
        ).read()
        if identity is None or identity.principal_id != local_principal_id:
            raise LocalNodeBindingError("Local node requires this home's canonical principal.")

    def _events(self, binding_id, *, first):
        return identity_facts(
            self._connection,
            (LOCAL_NODE_PREPARED,) if first else LOCAL_NODE_EVENTS,
            "binding_id",
            binding_id,
            first=first,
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
            or (first.source != IDENTITY_EVENT_SOURCE)
            or (recent[0].source != IDENTITY_EVENT_SOURCE)
            or (recent[0].id != binding.source_event_id)
            or (recent[0].payload != binding.payload())
            or (len(recent) != min(binding.revision, 2))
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
        events = SQLServerEventStore(self._connection, self._transactions)
        brane_event = events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=LOCAL_NODE_BRANE_TYPE)
        relations = SQLServerRelationStore(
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
