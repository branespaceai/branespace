"""Canonical routing receipts and coherent native lookup projections."""

from uuid import UUID, uuid5

from branespace.data_layer.common.agent_custody.inputs.routing_reads import RoutingReadAdapter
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
    ROUTING_ACTIVE_STATES,
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttempt,
    RoutingAttemptConflict,
    require_routing_attempt_facts,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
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
            if row is None and (not events) and (brane is None):
                return None
            if row is None or not events or brane is None:
                raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
            try:
                current = require_routing_attempt_facts(events)
                projected = decode(row["payload_json"])
            except (TypeError, ValueError) as error:
                raise RoutingAttemptConflict("routing_attempt_lineage_invalid") from error
            if (
                current.attempt_id != attempt_id
                or brane.brane_type != ROUTING_ATTEMPT_BRANE
                or brane.source_event_id != events[0].id
                or (row["latest_event_id"] != events[-1].id)
                or (row["conversation_id"] != current.session_id)
                or (row["request_key_digest"] != current.request_key_digest)
                or (row["state"] != current.state)
                or (row["revision"] != current.revision)
                or (row["turn_id"] != current.turn_id)
                or (projected != current.payload())
            ):
                raise RoutingAttemptConflict("routing_attempt_projection_invalid")
            self._require_relation(current, "conversation", current.session_id, events[0].id)
            if current.turn_id is not None:
                self._require_relation(current, "turn", current.turn_id, events[-1].id)
            return current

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
            records = tuple(self.get(item["attempt_id"]) for item in candidates)
            if any(record is None for record in records):
                raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
            return records

    @staticmethod
    def _one(records):
        if len(records) > 1:
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return records[0] if records else None

    def by_request(self, digest):
        require_digest(digest)
        if _ROUTING_READS.eligible(self):
            with self._snapshot():
                return _ROUTING_READS.by_requests(self, (digest,))[0]
        record = self._one(
            self._records(
                "request_key_digest = %(value)s", "request_key_digest = %(value)s", (digest,)
            )
        )
        if record is not None and record.request_key_digest != digest:
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return record

    def for_turn(self, turn_id):
        require_correlation_id(turn_id)
        record = self._one(self._records("turn_id = %(value)s", "turn_id = %(value)s", (turn_id,)))
        if record is not None and record.turn_id != turn_id:
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return record

    def active_for_conversation(self, session_id):
        require_correlation_id(session_id)
        from branespace.data_layer.common.agent_custody.inputs.routing_reads import (
            observed_active_route,
        )

        if _ROUTING_READS.eligible(self):
            record = observed_active_route(
                self, session_id, lambda: self._active_for_conversation(session_id)
            )
        else:
            record = self._active_for_conversation(session_id)
        if record is not None and (
            record.session_id != session_id or record.state not in ROUTING_ACTIVE_STATES
        ):
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return record

    def _active_for_conversation(self, session_id):
        active = "state IN ('reserved', 'classifying', 'selected', 'dispatching')"
        return self._one(
            self._records(
                f"conversation_id = %(value)s AND {active}",
                f"session_id = %(value)s AND {active}",
                (session_id,),
            )
        )

    def pending(self):
        active = "state IN ('reserved', 'classifying', 'selected', 'dispatching')"
        records = self._records(active, active, limit=64)
        if any(record.state not in ROUTING_ACTIVE_STATES for record in records):
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return records

    def previous_submission(self, session_id):
        require_correlation_id(session_id)
        record = self._one(
            self._records(
                "conversation_id = %(value)s AND state = 'submitted'",
                "session_id = %(value)s AND state = 'submitted'",
                (session_id,),
                limit=1,
                descending=True,
            )
        )
        if record is not None and (record.session_id != session_id or record.state != "submitted"):
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return record

    def reserve(self, record, *, scope=None):
        self._writer(scope)
        if type(record) is not RoutingAttempt or record.revision != 1 or record.state != "reserved":
            raise RoutingAttemptConflict("routing_attempt_reservation_invalid")
        previous = self.by_request(record.request_key_digest)
        if previous is not None:
            if previous.request_digest != record.request_digest:
                raise RoutingAttemptConflict("routing_attempt_request_changed")
            return (previous, False)
        if self.active_for_conversation(record.session_id) is not None:
            raise RoutingAttemptConflict("routing_conversation_busy")
        written = publish_route(self, _ROUTING_READS, None, record, scope)
        if written is not NotImplemented:
            return written, True
        with repository_write(self, scope):
            event = self._append(record)
            self._branes.create_brane(
                brane_id=record.attempt_id,
                brane_type=ROUTING_ATTEMPT_BRANE,
                source_event_id=event.id,
            )
            native_execute(
                self._connection,
                (
                    "INSERT INTO conversation_routing_attempts             (attempt_id, "
                    "conversation_id, request_key_digest, state, revision, turn_id,              "
                    "latest_event_id, payload_json) VALUES (%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, "
                    "%(6)s, %(7)s, %(8)s)"
                ),
                (
                    record.attempt_id,
                    record.session_id,
                    record.request_key_digest,
                    record.state,
                    record.revision,
                    record.turn_id,
                    event.id,
                    canonical_json_bytes(record.payload()).decode(),
                ),
            )
            self._create_relation(record, "conversation", record.session_id, event.id)
            return (self.get(record.attempt_id), True)

    def advance(self, expected, *, scope=None, **changes):
        self._writer(scope)
        # Read the caller's expected revision in the original writer cut before
        # entering the mutation. A concurrent change still has to satisfy the
        # projection CAS and the canonical post-write receipt.
        if self.get(expected.attempt_id) != expected:
            raise RoutingAttemptConflict("routing_attempt_revision_changed")
        current = expected.advance(**changes)
        written = publish_route(self, _ROUTING_READS, expected, current, scope)
        if written is not NotImplemented:
            return written
        with repository_write(self, scope):
            event = self._append(current)
            native_execute(
                self._connection,
                (
                    "UPDATE conversation_routing_attempts SET state = %(1)s, revision = %(2)s, "
                    "turn_id = %(3)s,             latest_event_id = %(4)s, payload_json = %(5)s "
                    "WHERE attempt_id = %(6)s AND revision = %(7)s"
                ),
                (
                    current.state,
                    current.revision,
                    current.turn_id,
                    event.id,
                    canonical_json_bytes(current.payload()).decode(),
                    current.attempt_id,
                    expected.revision,
                ),
            )
            if current.turn_id is not None:
                self._create_relation(current, "turn", current.turn_id, event.id)
            return self.get(current.attempt_id)

    def require_target(
        self,
        *,
        attempt_id,
        session_id,
        family,
        preset_id,
        preset_revision,
        submitted_content_object_id,
        idempotency_key,
        scope=None,
    ):
        self._writer(scope)
        active = self.active_for_conversation(session_id)
        if attempt_id is None:
            if active is not None:
                raise RoutingAttemptConflict("routing_conversation_busy")
            return None
        record = self.get(attempt_id)
        if (
            record is None
            or record != active
            or record.state != "dispatching"
            or record.cancellation_requested
            or (record.session_id != session_id)
            or (record.selected_target.family != family)
            or (record.selected_target.preset_id != preset_id)
            or (record.selected_target.preset_revision != preset_revision)
            or (record.submitted_content_object_id != submitted_content_object_id)
            or (record.target_idempotency_key != idempotency_key)
        ):
            raise RoutingAttemptConflict("routing_target_admission_invalid")
        return record

    def _append(self, record):
        return self._events.append(
            event_type=ROUTING_ATTEMPT_EVENT,
            actor_id="local.node.operator",
            source=ROUTING_ATTEMPT_SOURCE,
            payload=record.payload(),
        )

    def _relation_fields(self, record, role, target_id, event_id):
        return dict(
            relation_id=str(uuid5(UUID(record.attempt_id), role)),
            relation_type="core.conversation.routing_attempt." + role,
            source_event_id=event_id,
            participants=(
                RelationParticipant(
                    "routing_attempt", RelationTargetType.BRANE, record.attempt_id, 1
                ),
                RelationParticipant(role, RelationTargetType.BRANE, target_id, 2),
            ),
        )

    def _create_relation(self, record, role, target_id, event_id):
        self._relations.create_relation(**self._relation_fields(record, role, target_id, event_id))

    def _require_relation(self, record, role, target_id, event_id):
        fields = self._relation_fields(record, role, target_id, event_id)
        relation = self._relations.get_relation(fields.pop("relation_id"))
        if relation is None or any(
            (getattr(relation, key) != value for key, value in fields.items())
        ):
            raise RoutingAttemptConflict("routing_attempt_relation_invalid")


_ROUTING_READS = RoutingReadAdapter(
    MySQLRoutingAttemptStore,
    "mysql",
    write_stores=(MySQLEventStore, MySQLBraneStore, MySQLRelationStore),
)
