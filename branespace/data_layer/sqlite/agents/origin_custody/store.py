"""Exact local context and event-backed origin custody on the caller's connection."""

import sqlite3

from branespace.data_layer.common.agent_custody.inputs.origin_facts import (
    origin_context,
    read_origin_projection,
    verified_origin_brane_event,
    verify_origin_history,
    verify_origin_relation,
)
from branespace.data_layer.sqlite.serialization.json_codec import decode_json, encode_canonical_json
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.identity.contexts import SQLiteManagedContextStore
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.managed_execution import (
    ORIGIN_CUSTODY_CHANGED,
    ORIGIN_CUSTODY_CONTEXT_RELATION,
    ORIGIN_CUSTODY_PREPARED,
    OriginAttemptCustody,
    OriginAttemptPreparation,
    OriginCustodyError,
    _custody_uuid,
    require_origin_custody_transition,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SQLiteOriginAttemptStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork):
        self._connection, self._transactions = connection, transactions
        self._contexts = SQLiteManagedContextStore(connection, transactions=transactions)

    def get(self, custody_id: str, *, local_principal_id: str) -> OriginAttemptCustody | None:
        self._owner(local_principal_id)
        _custody_uuid(custody_id)
        row = self._connection.execute(
            "SELECT * FROM origin_attempt_custody WHERE custody_id = ?", (custody_id,)
        ).fetchone()
        return read_origin_projection(self, row, custody_id, local_principal_id, decode=decode_json)

    def find_attempt(
        self, preparation: OriginAttemptPreparation, *, local_principal_id: str
    ) -> OriginAttemptCustody | None:
        self._owner(local_principal_id)
        binding = preparation.binding
        rows = self._connection.execute(
            "SELECT custody_id FROM origin_attempt_custody WHERE operation_id = ? AND attempt_id = ? "
            "UNION SELECT json_extract(payload_json, '$.custody_id') FROM events "
            "WHERE event_type = ? AND json_extract(payload_json, '$.preparation.binding.operation_id') = ? "
            "AND json_extract(payload_json, '$.preparation.binding.attempt_id') = ?",
            (
                binding.operation_id,
                binding.attempt_id,
                ORIGIN_CUSTODY_PREPARED,
                binding.operation_id,
                binding.attempt_id,
            ),
        ).fetchall()
        matches = tuple(self.get(row[0], local_principal_id=local_principal_id) for row in rows)
        if len(matches) > 1:
            raise OriginCustodyError("Origin attempt has ambiguous local custody.")
        return matches[0] if matches else None

    def list_unresolved(self, *, local_principal_id: str) -> tuple[OriginAttemptCustody, ...]:
        self._owner(local_principal_id)
        # Validate canonical identities before filtering state: a malformed
        # later settlement-shaped fact cannot erase unresolved custody.
        rows = self._connection.execute(
            "SELECT custody_id FROM origin_attempt_custody "
            "UNION SELECT json_extract(payload_json, '$.custody_id') FROM events "
            "WHERE event_type IN (?, ?) ORDER BY 1",
            (ORIGIN_CUSTODY_PREPARED, ORIGIN_CUSTODY_CHANGED),
        ).fetchall()
        records = tuple(self.get(row[0], local_principal_id=local_principal_id) for row in rows)
        return tuple(record for record in records if record.custody_state == "unresolved")

    def find_operation(
        self, operation_id: str, *, local_principal_id: str
    ) -> OriginAttemptCustody | None:
        """An explicit UI operation is never a new attempt after lost acknowledgement."""
        self._owner(local_principal_id)
        _custody_uuid(operation_id)
        rows = self._connection.execute(
            "SELECT custody_id FROM origin_attempt_custody WHERE operation_id = ? "
            "UNION SELECT json_extract(payload_json, '$.custody_id') FROM events "
            "WHERE event_type = ? AND json_extract(payload_json, '$.preparation.binding.operation_id') = ?",
            (operation_id, ORIGIN_CUSTODY_PREPARED, operation_id),
        ).fetchall()
        matches = tuple(self.get(row[0], local_principal_id=local_principal_id) for row in rows)
        if len(matches) > 1 or any(
            record.preparation.binding.operation_id != operation_id for record in matches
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
        self._connection.execute(
            f"INSERT INTO origin_attempt_custody ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
            tuple(values.values()),
        )
        self.get(custody.custody_id, local_principal_id=custody.local_principal_id)

    def update(
        self, custody: OriginAttemptCustody, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        row = self._connection.execute(
            "SELECT * FROM origin_attempt_custody WHERE custody_id = ?", (custody.custody_id,)
        ).fetchone()
        if (
            row is None
            or type(expected_revision) is not int
            or row["revision"] != expected_revision
        ):
            raise OriginCustodyError("Origin custody revision changed.")
        previous = OriginAttemptCustody.from_payload(
            decode_json(row["payload_json"]),
            prepared_event_id=row["prepared_event_id"],
            source_event_id=row["source_event_id"],
        )
        require_origin_custody_transition(previous, custody)
        changed = self._connection.execute(
            "UPDATE origin_attempt_custody SET custody_state = ?, revision = ?, payload_json = ?, source_event_id = ? "
            "WHERE custody_id = ? AND revision = ?",
            (
                custody.custody_state,
                custody.revision,
                encode_canonical_json(custody.payload()),
                custody.source_event_id,
                custody.custody_id,
                expected_revision,
            ),
        ).rowcount
        if changed != 1:
            raise OriginCustodyError("Origin custody revision changed.")
        self.get(custody.custody_id, local_principal_id=custody.local_principal_id)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _owner(self, local_principal_id):
        if not self._connection.in_transaction:
            raise OriginCustodyError("Origin custody requires a coherent caller snapshot.")
        identity = SQLiteLocalIdentityStore(
            self._connection, transactions=self._transactions
        ).read()
        if identity is None or identity.principal_id != local_principal_id:
            raise OriginCustodyError("Origin custody requires this home's canonical principal.")

    def _context(self, preparation, local_principal_id):
        return origin_context(self, preparation, local_principal_id)

    def _events(self, custody_id, *, first):
        types = (
            (ORIGIN_CUSTODY_PREPARED,)
            if first
            else (ORIGIN_CUSTODY_PREPARED, ORIGIN_CUSTODY_CHANGED)
        )
        order = "ASC" if first else "DESC"
        return tuple(
            event_from_row(row)
            for row in self._connection.execute(
                f"SELECT * FROM events WHERE event_type IN ({','.join('?' for _ in types)}) "
                f"AND json_extract(payload_json, '$.custody_id') = ? ORDER BY sequence {order} LIMIT 2",
                (*types, custody_id),
            ).fetchall()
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
            "payload_json": encode_canonical_json(custody.payload()),
            "prepared_event_id": custody.prepared_event_id,
            "source_event_id": custody.source_event_id,
        }

    @staticmethod
    def _history(custody, first, recent):
        return verify_origin_history(custody, first, recent)

    def _graph(self, custody, before):
        events = SQLiteEventStore(self._connection)
        brane = SQLiteBraneStore(self._connection).get_brane(custody.custody_id)
        brane_event = verified_origin_brane_event(events, brane)
        relations = SQLiteRelationStore(self._connection).list_relations_for_target_by_types(
            target_type=RelationTargetType.BRANE,
            target_id=custody.custody_id,
            relation_types=(ORIGIN_CUSTODY_CONTEXT_RELATION,),
            limit=2,
        )
        verify_origin_relation(
            events, relations, custody=custody, brane_event=brane_event, before=before
        )
