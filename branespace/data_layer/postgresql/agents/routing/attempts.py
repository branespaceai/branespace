"""Canonical routing receipts and coherent native lookup projections."""

from branespace.data_layer.common.agent_custody.inputs import routing_store
from branespace.data_layer.common.agent_custody.inputs.routing_reads import (
    RoutingReadAdapter,
    one_attempt,
    relation_fields,
    require_routing_target,
    scalar_attempt,
)
from branespace.data_layer.common.agent_custody.inputs.routing_store import (
    active_record,
    inventory,
    publish_scalar,
    request_record,
    reserve_route,
    submitted_record,
    turn_record,
)
from branespace.data_layer.common.agent_custody.inputs.routing_writes import publish_route
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot, decode
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_EVENT,
    RoutingAttempt,
    RoutingAttemptConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)


class PostgreSQLRoutingAttemptStore:
    def __init__(self, connection, transactions):
        self._connection = self._db = connection
        self._transactions = transactions
        self._events = PostgreSQLEventStore(connection, transactions)
        self._branes = PostgreSQLBraneStore(connection, transactions)
        self._relations = PostgreSQLRelationStore(connection, transactions)

    def _snapshot(self):
        return authority_snapshot(self._connection, self._transactions)

    def _writer(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def get(self, attempt_id):
        require_correlation_id(attempt_id)
        if not _ROUTING_READS.eligible(self):
            return self._get_scalar(attempt_id)
        with self._snapshot():
            return _ROUTING_READS.get(self, attempt_id)

    def _get_scalar(self, attempt_id):
        require_correlation_id(attempt_id)
        with self._snapshot():
            row = self._db.execute(
                "SELECT * FROM conversation_routing_attempts WHERE attempt_id = %s", (attempt_id,)
            ).fetchone()
            events = tuple(
                _event(row)
                for row in self._db.execute(
                    """SELECT * FROM events WHERE event_type = %s
                AND (payload_json::jsonb->>'attempt_id') COLLATE "C" = %s ORDER BY sequence LIMIT 13""",
                    (ROUTING_ATTEMPT_EVENT, attempt_id),
                ).fetchall()
            )
            brane = self._branes.get_brane(attempt_id)
            return scalar_attempt(self, attempt_id, row, events, brane, decode=decode)

    def _records(self, projected, canonical, values=(), *, limit=2, descending=False):
        # Only caller-owned constants enter predicates. Values remain bound.
        # Canonical and projected inventories are joined before LIMIT, so a
        # missing projection cannot make a reserved conversation appear idle.
        order = "DESC" if descending else "ASC"
        with self._snapshot():
            rows = self._db.execute(
                f"""WITH facts AS (
                    SELECT (payload_json::jsonb->>'attempt_id') COLLATE "C" AS attempt_id,
                        (payload_json::jsonb->>'session_id') COLLATE "C" AS session_id,
                        (payload_json::jsonb->>'request_key_digest') COLLATE "C" AS request_key_digest,
                        (payload_json::jsonb->>'turn_id') COLLATE "C" AS turn_id,
                        (payload_json::jsonb->>'state') COLLATE "C" AS state,
                        MIN(sequence) OVER (PARTITION BY (payload_json::jsonb->>'attempt_id') COLLATE "C") AS born,
                        ROW_NUMBER() OVER (
                            PARTITION BY (payload_json::jsonb->>'attempt_id') COLLATE "C" ORDER BY sequence DESC
                        ) AS current_rank
                    FROM events WHERE event_type = %s
                ), candidates AS (
                    SELECT attempt_id, born FROM facts WHERE current_rank = 1 AND {canonical}
                    UNION
                    SELECT attempt_id, COALESCE((SELECT MIN(born) FROM facts
                        WHERE facts.attempt_id = p.attempt_id), 0) AS born
                    FROM conversation_routing_attempts p WHERE {projected}
                ) SELECT attempt_id, MIN(born) AS born FROM candidates GROUP BY attempt_id
                    ORDER BY born {order}, attempt_id {order} LIMIT %s""",
                (ROUTING_ATTEMPT_EVENT, *values, *values, limit),
            ).fetchall()
            return inventory(self, rows)

    _one = staticmethod(one_attempt)

    def by_request(self, digest):
        require_digest(digest)
        if _ROUTING_READS.eligible(self):
            with self._snapshot():
                return _ROUTING_READS.by_requests(self, (digest,))[0]
        return request_record(self, digest, "%s")

    def for_turn(self, turn_id):
        require_correlation_id(turn_id)
        return turn_record(self, turn_id, "%s")

    def active_for_conversation(self, session_id):
        require_correlation_id(session_id)
        return _ROUTING_READS.active_for_conversation(self, session_id)

    def _active_for_conversation(self, session_id):
        return active_record(self, session_id, "%s")

    pending = routing_store.pending

    def previous_submission(self, session_id):
        require_correlation_id(session_id)
        return submitted_record(self, session_id, "%s")

    def reserve(self, record, *, scope=None):
        self._writer(scope)
        if type(record) is not RoutingAttempt or record.revision != 1 or record.state != "reserved":
            raise RoutingAttemptConflict("routing_attempt_reservation_invalid")
        return reserve_route(self, record, scope)

    advance = routing_store.advance

    def _publish(self, previous, record, scope):
        written = publish_route(self, _ROUTING_READS, previous, record, scope)
        if written is not NotImplemented:
            return written
        with repository_write(self, scope):
            return publish_scalar(self, previous, record, canonical_json_bytes)

    def _insert(self, values):
        self._db.execute(
            """INSERT INTO conversation_routing_attempts
                (attempt_id, conversation_id, request_key_digest, state, revision, turn_id,
                 latest_event_id, payload_json) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            values,
        )

    def _update(self, values):
        self._db.execute(
            """UPDATE conversation_routing_attempts SET state = %s, revision = %s, turn_id = %s,
                latest_event_id = %s, payload_json = %s WHERE attempt_id = %s AND revision = %s""",
            values,
        )

    require_target = require_routing_target
    _append = routing_store._append
    _relation_fields = relation_fields
    _create_relation = routing_store._create_relation
    _require_relation = routing_store._require_relation


_ROUTING_READS = RoutingReadAdapter(
    PostgreSQLRoutingAttemptStore,
    "postgresql",
    write_stores=(PostgreSQLEventStore, PostgreSQLBraneStore, PostgreSQLRelationStore),
)
