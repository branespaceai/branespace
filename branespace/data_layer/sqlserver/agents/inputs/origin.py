"""Exact origin custody on one native SQLServer session; no remote execution mirror."""

import json

from pyodbc import Connection

from branespace.data_layer.sqlserver.database.event_queries import (
    identity_facts,
    identity_key,
    identity_match,
)
from branespace.data_layer.sqlserver.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.sqlserver.database.statements import (
    row as native_row,
)
from branespace.data_layer.sqlserver.database.statements import (
    rows as native_rows,
)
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
from branespace.kernel.domain.agents.runs.managed_execution import (
    ORIGIN_CUSTODY_BRANE_TYPE,
    ORIGIN_CUSTODY_CHANGED,
    ORIGIN_CUSTODY_CONTEXT_RELATION,
    ORIGIN_CUSTODY_PREPARED,
    ORIGIN_CUSTODY_SOURCE,
    OriginAttemptCustody,
    OriginAttemptPreparation,
    OriginCustodyError,
    _custody_uuid,
    require_origin_custody_transition,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class SQLServerOriginAttemptStore:
    def __init__(self, connection: Connection, *, transactions: SQLServerUnitOfWork):
        self._connection, self._transactions = (connection, transactions)
        self._contexts = SQLServerManagedContextStore(connection, transactions=transactions)

    def get(self, custody_id: str, *, local_principal_id: str) -> OriginAttemptCustody | None:
        self._owner(local_principal_id)
        _custody_uuid(custody_id)
        row = native_row(
            self._connection,
            "SELECT * FROM origin_attempt_custody WHERE custody_id = %(1)s",
            (custody_id,),
        )
        first = self._events(custody_id, first=True)
        recent = self._events(custody_id, first=False)
        if row is None and (not first) and (not recent):
            return None
        if row is None or len(first) != 1 or (not recent):
            raise OriginCustodyError("Origin custody projection needs repair.")
        custody = OriginAttemptCustody.from_payload(
            json.loads(row["payload_json"], object_pairs_hook=json_object_without_duplicate_keys),
            prepared_event_id=row["prepared_event_id"],
            source_event_id=row["source_event_id"],
        )
        values = self._values(custody)
        if custody.local_principal_id != local_principal_id or any(
            (row[key] != value for key, value in values.items())
        ):
            raise OriginCustodyError("Origin custody projection differs from retained metadata.")
        self._context(custody.preparation, local_principal_id)
        self._history(custody, first[0], recent)
        self._graph(custody, first[0].sequence)
        return custody

    def find_attempt(
        self, preparation: OriginAttemptPreparation, *, local_principal_id: str
    ) -> OriginAttemptCustody | None:
        self._owner(local_principal_id)
        binding = preparation.binding
        candidates = native_rows(
            self._connection,
            (
                f"SELECT custody_id FROM origin_attempt_custody WHERE "
                f"operation_id=%(operation_id)s AND attempt_id=%(attempt_id)s UNION SELECT "
                f"{identity_key('custody_id')}"
                f" FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('preparation.binding.operation_id', 'operation_id')}"
                f" AND "
                f"{identity_match('preparation.binding.attempt_id', 'attempt_id')}"
            ),
            {
                "operation_id": binding.operation_id,
                "attempt_id": binding.attempt_id,
                "kind": ORIGIN_CUSTODY_PREPARED,
            },
        )
        matches = tuple(
            self.get(item["custody_id"], local_principal_id=local_principal_id)
            for item in candidates
        )
        if len(matches) > 1 or any(
            value is None
            or (value.preparation.binding.operation_id, value.preparation.binding.attempt_id)
            != (binding.operation_id, binding.attempt_id)
            for value in matches
        ):
            raise OriginCustodyError("Origin attempt has ambiguous local custody.")
        return matches[0] if matches else None

    def list_unresolved(self, *, local_principal_id: str) -> tuple[OriginAttemptCustody, ...]:
        self._owner(local_principal_id)
        candidates = native_rows(
            self._connection,
            (
                f"SELECT custody_id FROM origin_attempt_custody UNION SELECT "
                f"{identity_key('custody_id')}"
                f" FROM events WHERE event_type IN (%(prepared)s,%(changed)s) ORDER BY 1"
            ),
            {"prepared": ORIGIN_CUSTODY_PREPARED, "changed": ORIGIN_CUSTODY_CHANGED},
        )
        records = tuple(
            self.get(item["custody_id"], local_principal_id=local_principal_id)
            for item in candidates
        )
        return tuple(record for record in records if record.custody_state == "unresolved")

    def find_operation(
        self, operation_id: str, *, local_principal_id: str
    ) -> OriginAttemptCustody | None:
        self._owner(local_principal_id)
        _custody_uuid(operation_id)
        candidates = native_rows(
            self._connection,
            (
                f"SELECT custody_id FROM origin_attempt_custody WHERE "
                f"operation_id=%(operation_id)s UNION SELECT "
                f"{identity_key('custody_id')}"
                f" FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('preparation.binding.operation_id', 'operation_id')}"
            ),
            {"operation_id": operation_id, "kind": ORIGIN_CUSTODY_PREPARED},
        )
        matches = tuple(
            self.get(item["custody_id"], local_principal_id=local_principal_id)
            for item in candidates
        )
        if len(matches) > 1 or any(
            value is None or value.preparation.binding.operation_id != operation_id
            for value in matches
        ):
            raise OriginCustodyError("Origin operation has ambiguous local custody.")
        return matches[0] if matches else None

    def require_new_work(
        self, preparation: OriginAttemptPreparation, *, local_principal_id: str
    ) -> None:
        context = self._context(preparation, local_principal_id)
        if context.state != "active" or context.revision != preparation.context_revision:
            raise OriginCustodyError("Origin attempt context was left or changed.")

    def create(self, custody: OriginAttemptCustody, *, scope: TransactionScope) -> None:
        self._active(scope)
        self.require_new_work(custody.preparation, local_principal_id=custody.local_principal_id)
        values = self._values(custody)
        native_execute(
            self._connection,
            "INSERT INTO origin_attempt_custody ("
            + ", ".join(values)
            + ") VALUES ("
            + ", ".join(f"%({key})s" for key in values)
            + ")",
            values,
        )
        self.get(custody.custody_id, local_principal_id=custody.local_principal_id)

    def update(
        self, custody: OriginAttemptCustody, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        row = native_row(
            self._connection,
            "SELECT * FROM origin_attempt_custody WHERE custody_id = %(1)s",
            (custody.custody_id,),
        )
        if (
            row is None
            or type(expected_revision) is not int
            or row["revision"] != expected_revision
        ):
            raise OriginCustodyError("Origin custody revision changed.")
        previous = OriginAttemptCustody.from_payload(
            json.loads(row["payload_json"], object_pairs_hook=json_object_without_duplicate_keys),
            prepared_event_id=row["prepared_event_id"],
            source_event_id=row["source_event_id"],
        )
        require_origin_custody_transition(previous, custody)
        changed = native_execute(
            self._connection,
            (
                "UPDATE origin_attempt_custody SET custody_state = %(1)s, revision = %(2)s, "
                "payload_json = %(3)s, source_event_id = %(4)s WHERE custody_id = %(5)s AND "
                "revision = %(6)s"
            ),
            (
                custody.custody_state,
                custody.revision,
                json.dumps(
                    custody.payload(),
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ),
                custody.source_event_id,
                custody.custody_id,
                expected_revision,
            ),
        )
        if changed != 1:
            raise OriginCustodyError("Origin custody revision changed.")
        self.get(custody.custody_id, local_principal_id=custody.local_principal_id)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _owner(self, local_principal_id):
        try:
            self._transactions.require_readable(self._connection)
        except TransactionScopeError:
            raise OriginCustodyError(
                "Origin custody requires this session's caller snapshot."
            ) from None
        identity = SQLServerLocalIdentityStore(
            self._connection, transactions=self._transactions
        ).read()
        if identity is None or identity.principal_id != local_principal_id:
            raise OriginCustodyError("Origin custody requires this home's canonical principal.")

    def _context(self, preparation, local_principal_id):
        if not isinstance(preparation, OriginAttemptPreparation):
            raise OriginCustodyError("Origin preparation is invalid.")
        context = self._contexts.get(preparation.context_id, local_principal_id=local_principal_id)
        authority = preparation.binding.authority_scope
        if (
            context is None
            or context.configuration.service_origin != preparation.service_origin
            or context.remote_scope != authority.principal_scope
            or (
                (
                    context.configuration.store_id,
                    context.configuration.history_id,
                    context.configuration.context_id,
                )
                != (authority.store_id, authority.history_id, authority.context_id)
            )
        ):
            raise OriginCustodyError("Origin custody target differs from the immutable context.")
        return context

    def _events(self, custody_id, *, first):
        return identity_facts(
            self._connection,
            (ORIGIN_CUSTODY_PREPARED,)
            if first
            else (ORIGIN_CUSTODY_PREPARED, ORIGIN_CUSTODY_CHANGED),
            "custody_id",
            custody_id,
            first=first,
        )

    @staticmethod
    def _values(custody):
        binding = custody.preparation.binding
        return {
            "custody_id": custody.custody_id,
            "context_id": custody.preparation.context_id,
            "local_principal_id": custody.local_principal_id,
            "store_id": binding.authority_scope.store_id,
            "history_id": binding.authority_scope.history_id,
            "node_id": binding.node_id,
            "operation_id": binding.operation_id,
            "attempt_id": binding.attempt_id,
            "custody_state": custody.custody_state,
            "revision": custody.revision,
            "payload_json": json.dumps(
                custody.payload(),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ),
            "prepared_event_id": custody.prepared_event_id,
            "source_event_id": custody.source_event_id,
        }

    @staticmethod
    def _history(custody, first, recent):
        initial = OriginAttemptCustody.from_payload(
            first.payload, prepared_event_id=first.id, source_event_id=first.id
        )
        if (
            first.source != ORIGIN_CUSTODY_SOURCE
            or first.id != custody.prepared_event_id
            or initial.revision != 1
            or (initial.assignment is not None)
            or (initial.dispatch is not None)
            or initial.engine_entered
            or initial.model_effect_entered
            or (initial.model_start_child_id is not None)
            or initial.unknown_phases
            or (initial.custody_state != "unresolved")
            or (initial.preparation != custody.preparation)
            or (initial.context_relation_id != custody.context_relation_id)
            or (initial.local_principal_id != custody.local_principal_id)
        ):
            raise OriginCustodyError("Origin custody contradicts its preparation fact.")
        latest = recent[0]
        if (
            latest.source != ORIGIN_CUSTODY_SOURCE
            or latest.id != custody.source_event_id
            or latest.payload != custody.payload()
            or (len(recent) != min(2, custody.revision))
        ):
            raise OriginCustodyError("Origin custody projection is stale or inconsistent.")
        if custody.revision == 1:
            if latest != first:
                raise OriginCustodyError("Origin preparation is ambiguous.")
            return
        previous = OriginAttemptCustody.from_payload(
            recent[1].payload, prepared_event_id=first.id, source_event_id=recent[1].id
        )
        if (
            latest.event_type != ORIGIN_CUSTODY_CHANGED
            or recent[1].source != ORIGIN_CUSTODY_SOURCE
            or first.sequence > recent[1].sequence
        ):
            raise OriginCustodyError("Origin custody transition provenance is inconsistent.")
        require_origin_custody_transition(previous, custody)

    def _graph(self, custody, before):
        events = SQLServerEventStore(self._connection, self._transactions)
        brane = SQLServerBraneStore(self._connection, self._transactions).get_brane(
            custody.custody_id
        )
        brane_event = None if brane is None else events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=ORIGIN_CUSTODY_BRANE_TYPE)
        relations = SQLServerRelationStore(
            self._connection, self._transactions
        ).list_relations_for_target_by_types(
            target_type=RelationTargetType.BRANE,
            target_id=custody.custody_id,
            relation_types=(ORIGIN_CUSTODY_CONTEXT_RELATION,),
            limit=2,
        )
        if len(relations) != 1 or relations[0].id != custody.context_relation_id:
            raise OriginCustodyError("Origin custody context ownership is ambiguous.")
        relation = relations[0]
        relation_event = events.get_event(relation.source_event_id)
        require_relation_fact(
            relation,
            relation_event,
            relation_type=ORIGIN_CUSTODY_CONTEXT_RELATION,
            participants=(
                RelationParticipant(
                    "context", RelationTargetType.BRANE, custody.preparation.context_id, 1
                ),
                RelationParticipant("custody", RelationTargetType.BRANE, custody.custody_id, 2),
            ),
        )
        if not brane_event.sequence < relation_event.sequence < before:
            raise OriginCustodyError("Origin custody graph causality is inconsistent.")
