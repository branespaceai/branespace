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
from branespace.data_layer.mysql.database.event_queries import identity_facts, identity_key
from branespace.data_layer.mysql.database.snapshots import authority_snapshot, decode
from branespace.data_layer.mysql.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.mysql.database.statements import (
    row as native_row,
)
from branespace.data_layer.mysql.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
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


class MySQLRoutingAttemptStore:
    def __init__(self, connection, transactions):
        self._connection = self._db = connection
        self._transactions = transactions
        self._events = MySQLEventStore(connection, transactions)
        self._branes = MySQLBraneStore(connection, transactions)
        self._relations = MySQLRelationStore(connection, transactions)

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
                "SELECT * FROM conversation_routing_attempts WHERE attempt_id = %(1)s",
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
                (
                    f"WITH facts AS (SELECT "
                    f"{attempt_key}"
                    f" AS attempt_id, "
                    f"{identity_key('session_id')}"
                    f" AS session_id, "
                    f"{identity_key('turn_id')}"
                    f" AS turn_id, (CASE WHEN CHAR_LENGTH(CASE WHEN "
                    f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.request_key_digest')) "
                    f"COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
                    f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.request_key_digest')) "
                    f"COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN "
                    f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.request_key_digest')) "
                    f"COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
                    f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.request_key_digest')) "
                    f"COLLATE utf8mb4_0900_bin) END END) AS request_key_digest, (CASE WHEN "
                    f"CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                    f"'$.state')) COLLATE utf8mb4_0900_bin) NOT IN "
                    f"('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json"
                    f", '$.state')) COLLATE utf8mb4_0900_bin) END)<=32 THEN CASE WHEN "
                    f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.state')) COLLATE "
                    f"utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
                    f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.state')) COLLATE "
                    f"utf8mb4_0900_bin) END END) AS state, MIN(sequence) OVER (PARTITION BY "
                    f"{attempt_key}"
                    f") AS born, ROW_NUMBER() OVER (PARTITION BY "
                    f"{attempt_key}"
                    f" ORDER BY sequence DESC) AS current_rank FROM events WHERE "
                    f"event_type=%(kind)s), candidates AS (SELECT attempt_id,born FROM "
                    f"facts WHERE current_rank=1 AND ("
                    f"{canonical}"
                    f" OR attempt_id IS NULL) UNION SELECT attempt_id,COALESCE((SELECT "
                    f"MIN(born) FROM facts WHERE facts.attempt_id=p.attempt_id),0) AS born "
                    f"FROM conversation_routing_attempts p WHERE "
                    f"{projected}"
                    f") SELECT attempt_id,MIN(born) AS born FROM candidates GROUP BY "
                    f"attempt_id ORDER BY born "
                    f"{order}"
                    f",attempt_id IS NOT NULL,attempt_id "
                    f"{order}"
                    f" LIMIT %(limit)s"
                ),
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
        return request_record(self, digest, "%(value)s")

    def for_turn(self, turn_id):
        require_correlation_id(turn_id)
        return turn_record(self, turn_id, "%(value)s")

    def active_for_conversation(self, session_id):
        require_correlation_id(session_id)
        return _ROUTING_READS.active_for_conversation(self, session_id)

    def _active_for_conversation(self, session_id):
        return active_record(self, session_id, "%(value)s")

    pending = routing_store.pending

    def previous_submission(self, session_id):
        require_correlation_id(session_id)
        return submitted_record(self, session_id, "%(value)s")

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
            (
                "INSERT INTO conversation_routing_attempts             (attempt_id, "
                "conversation_id, request_key_digest, state, revision, turn_id,              "
                "latest_event_id, payload_json) VALUES (%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, "
                "%(6)s, %(7)s, %(8)s)"
            ),
            values,
        )

    def _update(self, values):
        native_execute(
            self._connection,
            (
                "UPDATE conversation_routing_attempts SET state = %(1)s, revision = %(2)s, "
                "turn_id = %(3)s,             latest_event_id = %(4)s, payload_json = %(5)s "
                "WHERE attempt_id = %(6)s AND revision = %(7)s"
            ),
            values,
        )

    require_target = require_routing_target
    _append = routing_store._append
    _relation_fields = relation_fields
    _create_relation = routing_store._create_relation
    _require_relation = routing_store._require_relation


_ROUTING_READS = RoutingReadAdapter(
    MySQLRoutingAttemptStore,
    "mysql",
    write_stores=(MySQLEventStore, MySQLBraneStore, MySQLRelationStore),
)
