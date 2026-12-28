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
from branespace.data_layer.oracle.database.event_queries import identity_facts, identity_key
from branespace.data_layer.oracle.database.snapshots import authority_snapshot, decode
from branespace.data_layer.oracle.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.oracle.database.statements import (
    row as native_row,
)
from branespace.data_layer.oracle.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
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


class OracleRoutingAttemptStore:
    def __init__(self, connection, transactions):
        self._connection = self._db = connection
        self._transactions = transactions
        self._events = OracleEventStore(connection, transactions)
        self._branes = OracleBraneStore(connection, transactions)
        self._relations = OracleRelationStore(connection, transactions)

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
            row = native_row(
                self._connection,
                "SELECT * FROM conversation_routing_attempts WHERE attempt_id = :1",
                (attempt_id,),
            )
            events = identity_facts(
                self._connection,
                (ROUTING_ATTEMPT_EVENT,),
                "attempt_id",
                attempt_id,
                first=True,
                limit=13,
            )
            brane = self._branes.get_brane(attempt_id)
            return scalar_attempt(self, attempt_id, row, events, brane, decode=decode)

    def _records(self, projected, canonical, values=(), *, limit=2, descending=False):
        order = "DESC" if descending else "ASC"
        attempt_key = identity_key("attempt_id")
        with self._snapshot():
            candidates = native_rows(
                self._connection,
                "WITH facts AS (SELECT "
                + attempt_key
                + " AS attempt_id, "
                + identity_key("session_id")
                + " AS session_id, "
                + identity_key("turn_id")
                + " AS turn_id, JSON_VALUE(payload_json,'$.request_key_digest' RETURNING VARCHAR2(71) NULL ON "
                "ERROR) AS request_key_digest, JSON_VALUE(payload_json,'$.state' RETURNING VARCHAR2(32) NULL ON"
                " ERROR) AS state, MIN(sequence) OVER (PARTITION BY "
                + attempt_key
                + ") AS born, ROW_NUMBER() OVER (PARTITION BY "
                + attempt_key
                + " ORDER BY sequence DESC) AS current_rank FROM events WHERE event_type=:kind), candidates AS "
                "(SELECT attempt_id,born FROM facts WHERE current_rank=1 AND ("
                + canonical
                + " OR attempt_id IS NULL) UNION SELECT attempt_id,COALESCE((SELECT MIN(born) FROM facts WHERE "
                "facts.attempt_id=p.attempt_id),0) AS born FROM conversation_routing_attempts p WHERE "
                + projected
                + ") SELECT attempt_id,MIN(born) AS born FROM candidates GROUP BY attempt_id ORDER BY born "
                + order
                + ",attempt_id "
                + order
                + " NULLS FIRST FETCH FIRST :limit ROWS ONLY",
                {"kind": ROUTING_ATTEMPT_EVENT, "limit": limit}
                | ({"value": values[0]} if values else {}),
            )
            return inventory(self, candidates)

    _one = staticmethod(one_attempt)

    def by_request(self, digest):
        require_digest(digest)
        if _ROUTING_READS.eligible(self):
            with self._snapshot():
                return _ROUTING_READS.by_requests(self, (digest,))[0]
        return request_record(self, digest, ":value")

    def for_turn(self, turn_id):
        require_correlation_id(turn_id)
        return turn_record(self, turn_id, ":value")

    def active_for_conversation(self, session_id):
        require_correlation_id(session_id)
        return _ROUTING_READS.active_for_conversation(self, session_id)

    def _active_for_conversation(self, session_id):
        return active_record(self, session_id, ":value")

    pending = routing_store.pending

    def previous_submission(self, session_id):
        require_correlation_id(session_id)
        return submitted_record(self, session_id, ":value")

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
        native_execute(
            self._connection,
            "INSERT INTO conversation_routing_attempts             (attempt_id, conversation_id, "
            "request_key_digest, state, revision, turn_id,              latest_event_id, payload_json) "
            "VALUES (:1, :2, :3, :4, :5, :6, :7, :8)",
            values,
        )

    def _update(self, values):
        native_execute(
            self._connection,
            "UPDATE conversation_routing_attempts SET state = :1, revision = :2, turn_id = :3,             "
            "latest_event_id = :4, payload_json = :5 WHERE attempt_id = :6 AND revision = :7",
            values,
        )

    require_target = require_routing_target
    _append = routing_store._append
    _relation_fields = relation_fields
    _create_relation = routing_store._create_relation
    _require_relation = routing_store._require_relation


_ROUTING_READS = RoutingReadAdapter(
    OracleRoutingAttemptStore,
    "oracle",
    write_stores=(OracleEventStore, OracleBraneStore, OracleRelationStore),
)
