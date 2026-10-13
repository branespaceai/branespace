"""Exact origin custody on one native PostgreSQL session; no remote execution mirror."""

import json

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
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class PostgreSQLOriginAttemptStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork):
        self._connection, self._transactions = connection, transactions
        self._contexts = PostgreSQLManagedContextStore(connection, transactions=transactions)

    def get(self, custody_id: str, *, local_principal_id: str) -> OriginAttemptCustody | None:
        self._owner(local_principal_id)
        _custody_uuid(custody_id)
        row = self._connection.execute(
            "SELECT * FROM origin_attempt_custody WHERE custody_id = %s", (custody_id,)
        ).fetchone()
        first = self._events(custody_id, first=True)
        recent = self._events(custody_id, first=False)
        if row is None and not first and not recent:
            return None
        if row is None or len(first) != 1 or not recent:
            raise OriginCustodyError("Origin custody projection needs repair.")
        custody = OriginAttemptCustody.from_payload(
            json.loads(row["payload_json"], object_pairs_hook=json_object_without_duplicate_keys),
            prepared_event_id=row["prepared_event_id"],
            source_event_id=row["source_event_id"],
        )
        values = self._values(custody)
        if custody.local_principal_id != local_principal_id or any(
            row[key] != value for key, value in values.items()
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
        rows = self._connection.execute(
            "SELECT custody_id FROM origin_attempt_custody WHERE operation_id = %s AND attempt_id = %s "
            "UNION SELECT (payload_json::jsonb->>'custody_id') COLLATE \"C\" FROM events "
            "WHERE event_type = %s AND (payload_json::jsonb#>>'{preparation,binding,operation_id}') COLLATE \"C\" = %s "
            "AND (payload_json::jsonb#>>'{preparation,binding,attempt_id}') COLLATE \"C\" = %s",
            (
                binding.operation_id,
                binding.attempt_id,
                ORIGIN_CUSTODY_PREPARED,
                binding.operation_id,
                binding.attempt_id,
            ),
        ).fetchall()
        matches = tuple(
            self.get(row["custody_id"], local_principal_id=local_principal_id) for row in rows
        )
        if len(matches) > 1:
            raise OriginCustodyError("Origin attempt has ambiguous local custody.")
        return matches[0] if matches else None

    def list_unresolved(self, *, local_principal_id: str) -> tuple[OriginAttemptCustody, ...]:
        self._owner(local_principal_id)
        # Canonical identities precede state selection. A malformed later fact
        # cannot hide unresolved custody by claiming settlement or disposal.
        rows = self._connection.execute(
            "SELECT custody_id FROM origin_attempt_custody "
            "UNION SELECT (payload_json::jsonb->>'custody_id') COLLATE \"C\" FROM events "
            "WHERE event_type IN (%s, %s) ORDER BY 1",
            (ORIGIN_CUSTODY_PREPARED, ORIGIN_CUSTODY_CHANGED),
        ).fetchall()
        records = tuple(
            self.get(row["custody_id"], local_principal_id=local_principal_id) for row in rows
        )
        return tuple(record for record in records if record.custody_state == "unresolved")

    def find_operation(
        self, operation_id: str, *, local_principal_id: str
    ) -> OriginAttemptCustody | None:
        """An explicit UI operation is never a new attempt after lost acknowledgement."""
        self._owner(local_principal_id)
        _custody_uuid(operation_id)
        rows = self._connection.execute(
            "SELECT custody_id FROM origin_attempt_custody WHERE operation_id = %s "
            "UNION SELECT (payload_json::jsonb->>'custody_id') COLLATE \"C\" FROM events "
            "WHERE event_type = %s AND (payload_json::jsonb#>>'{preparation,binding,operation_id}') COLLATE \"C\" = %s",
            (operation_id, ORIGIN_CUSTODY_PREPARED, operation_id),
        ).fetchall()
        matches = tuple(
            self.get(row["custody_id"], local_principal_id=local_principal_id) for row in rows
        )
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
            f"INSERT INTO origin_attempt_custody ({', '.join(values)}) VALUES ({', '.join('%s' for _ in values)})",
            tuple(values.values()),
        )
        self.get(custody.custody_id, local_principal_id=custody.local_principal_id)

    def update(
        self, custody: OriginAttemptCustody, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        row = self._connection.execute(
            "SELECT * FROM origin_attempt_custody WHERE custody_id = %s", (custody.custody_id,)
        ).fetchone()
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
        changed = self._connection.execute(
            "UPDATE origin_attempt_custody SET custody_state = %s, revision = %s, "
            "payload_json = %s, source_event_id = %s "
            "WHERE custody_id = %s AND revision = %s",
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
        ).rowcount
        if changed != 1:
            raise OriginCustodyError("Origin custody revision changed.")
        self.get(custody.custody_id, local_principal_id=custody.local_principal_id)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _owner(self, local_principal_id):
        if self._transactions._connection is not self._connection:
            raise OriginCustodyError("Origin custody belongs to another storage session.")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise OriginCustodyError("Origin custody requires a coherent caller snapshot.")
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
                raise OriginCustodyError("Origin custody requires a coherent caller snapshot.")
        identity = PostgreSQLLocalIdentityStore(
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
                context.configuration.store_id,
                context.configuration.history_id,
                context.configuration.context_id,
            )
            != (authority.store_id, authority.history_id, authority.context_id)
        ):
            raise OriginCustodyError("Origin custody target differs from the immutable context.")
        return context

    def _events(self, custody_id, *, first):
        types = (
            (ORIGIN_CUSTODY_PREPARED,)
            if first
            else (ORIGIN_CUSTODY_PREPARED, ORIGIN_CUSTODY_CHANGED)
        )
        order = "ASC" if first else "DESC"
        return tuple(
            _event(row)
            for row in self._connection.execute(
                f"SELECT * FROM events WHERE event_type IN ({','.join('%s' for _ in types)}) "
                f"AND (payload_json::jsonb->>'custody_id') COLLATE \"C\" = %s ORDER BY sequence {order} LIMIT 2",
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
            or initial.assignment is not None
            or initial.dispatch is not None
            or initial.engine_entered
            or initial.model_effect_entered
            or initial.model_start_child_id is not None
            or initial.unknown_phases
            or initial.custody_state != "unresolved"
            or initial.preparation != custody.preparation
            or initial.context_relation_id != custody.context_relation_id
            or initial.local_principal_id != custody.local_principal_id
        ):
            raise OriginCustodyError("Origin custody contradicts its preparation fact.")
        latest = recent[0]
        if (
            latest.source != ORIGIN_CUSTODY_SOURCE
            or latest.id != custody.source_event_id
            or latest.payload != custody.payload()
            or len(recent) != min(2, custody.revision)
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
        events = PostgreSQLEventStore(self._connection, self._transactions)
        brane = PostgreSQLBraneStore(self._connection, self._transactions).get_brane(
            custody.custody_id
        )
        brane_event = None if brane is None else events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=ORIGIN_CUSTODY_BRANE_TYPE)
        relations = PostgreSQLRelationStore(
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
