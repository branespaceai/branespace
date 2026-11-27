"""Canonical routing receipts and coherent native lookup projections."""

import json
from contextlib import closing, nullcontext
from uuid import UUID, uuid5

from branespace.data_layer.common.agent_custody.inputs.routing_reads import RoutingReadAdapter
from branespace.data_layer.common.agent_custody.inputs.routing_writes import publish_route
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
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

_CURRENT_TRANSITION = """(SELECT id FROM events
WHERE event_type = 'kernel.storage.history_transitioned.v1' ORDER BY sequence DESC LIMIT 1)"""


class SQLiteRoutingAttemptStore:
    def __init__(self, connection, transactions=None):
        self._connection = self._db = connection
        self._transactions = transactions
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def _snapshot(self):
        return (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        )

    def _writer(self, scope):
        if self._transactions is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        elif scope is not None or not self._connection.in_transaction:
            raise RoutingAttemptConflict("routing_attempt_transaction_required")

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
                "SELECT * FROM conversation_routing_attempts WHERE attempt_id = ?", (attempt_id,)
            ).fetchone()
            events = tuple(
                event_from_row(row)
                for row in self._db.execute(
                    """SELECT * FROM events WHERE event_type = ?
                AND json_extract(payload_json, '$.attempt_id') = ? ORDER BY sequence LIMIT 13""",
                    (ROUTING_ATTEMPT_EVENT, attempt_id),
                ).fetchall()
            )
            brane = self._branes.get_brane(attempt_id)
            if row is None and not events and brane is None:
                return None
            if row is None or not events or brane is None:
                raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
            try:
                current = require_routing_attempt_facts(events)
                projected = json.loads(row["payload_json"])
            except (TypeError, ValueError) as error:
                raise RoutingAttemptConflict("routing_attempt_lineage_invalid") from error
            if (
                current.attempt_id != attempt_id
                or brane.brane_type != ROUTING_ATTEMPT_BRANE
                or brane.source_event_id != events[0].id
                or row["latest_event_id"] != events[-1].id
                or row["conversation_id"] != current.session_id
                or row["request_key_digest"] != current.request_key_digest
                or row["state"] != current.state
                or row["revision"] != current.revision
                or row["turn_id"] != current.turn_id
                or projected != current.payload()
            ):
                raise RoutingAttemptConflict("routing_attempt_projection_invalid")
            history = SQLiteHistoryReader(self._connection, self._transactions).fact_history(
                events[0].sequence, last_sequence=events[-1].sequence
            )
            if row["history_transition_id"] != history.transition_event_id:
                raise RoutingAttemptConflict("routing_attempt_history_invalid")
            self._require_relation(current, "conversation", current.session_id, events[0].id)
            if current.turn_id is not None:
                self._require_relation(current, "turn", current.turn_id, events[-1].id)
            return current

    def _is_current(self, record):
        # Call only after get() has proved the projection against canonical facts.
        from branespace.data_layer.common.transactions.admission_rows import read_observed_record

        def read():
            return bool(
                self._db.execute(
                    "SELECT history_transition_id IS "
                    + _CURRENT_TRANSITION
                    + " FROM conversation_routing_attempts WHERE attempt_id = ?",
                    (record.attempt_id,),
                ).fetchone()[0]
            )

        if not _ROUTING_READS.eligible(self):
            return read()
        return read_observed_record(
            self,
            participant="routing_attempts",
            key=("current_history", record.attempt_id),
            read=read,
        )

    def _records(
        self, projected, canonical, values=(), *, limit=2, descending=False, current_only=False
    ):
        # Only caller-owned constants enter predicates. Values remain bound.
        # Validate canonical and projected candidates before excluding history
        # or applying capacity; old receipts cannot starve current work or hide damage.
        order = "DESC" if descending else "ASC"
        with self._snapshot():
            query = f"""WITH facts AS (
                    SELECT json_extract(payload_json, '$.attempt_id') AS attempt_id,
                        json_extract(payload_json, '$.session_id') AS session_id,
                        json_extract(payload_json, '$.request_key_digest') AS request_key_digest,
                        json_extract(payload_json, '$.turn_id') AS turn_id,
                        json_extract(payload_json, '$.state') AS state,
                        MIN(sequence) OVER (PARTITION BY json_extract(payload_json, '$.attempt_id')) AS born,
                        ROW_NUMBER() OVER (
                            PARTITION BY json_extract(payload_json, '$.attempt_id') ORDER BY sequence DESC
                        ) AS current_rank
                    FROM events WHERE event_type = ?
                ), candidates AS (
                    SELECT attempt_id, born FROM facts WHERE current_rank = 1 AND {canonical}
                    UNION
                    SELECT attempt_id, COALESCE((SELECT MIN(born) FROM facts
                        WHERE facts.attempt_id = p.attempt_id), 0) AS born
                    FROM conversation_routing_attempts p WHERE {projected}
                ) SELECT attempt_id, MIN(born) AS born FROM candidates GROUP BY attempt_id
                    ORDER BY born {order}, attempt_id {order}"""
            records = []
            with closing(
                self._db.execute(query, (ROUTING_ATTEMPT_EVENT, *values, *values))
            ) as cursor:
                for row in cursor:
                    record = self.get(row["attempt_id"])
                    if record is None:
                        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
                    if not current_only or self._is_current(record):
                        records.append(record)
                        if len(records) == limit:
                            break
            return tuple(records)

    def _current_intake(self, events, rows):
        """Prove route lineage before excluding old native intake projections."""
        identities = dict.fromkeys(
            [
                event.payload.get("attempt_id")
                for event in events
                if event.event_type == ROUTING_ATTEMPT_EVENT
            ]
            + [row["attempt_id"] for row in rows]
        )
        historical = set()
        for identity in identities:
            record = self.get(identity)
            if record is None:
                raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
            if not self._is_current(record):
                historical.add(identity)
        return (
            [
                event
                for event in events
                if not (
                    event.event_type == ROUTING_ATTEMPT_EVENT
                    and event.payload.get("attempt_id") in historical
                )
            ],
            [
                {key: value for key, value in row.items() if key != "history_transition_id"}
                for row in rows
                if row["attempt_id"] not in historical
            ],
        )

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
            self._records("request_key_digest = ?", "request_key_digest = ?", (digest,))
        )
        if record is not None and record.request_key_digest != digest:
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return record

    def for_turn(self, turn_id):
        require_correlation_id(turn_id)
        record = self._one(self._records("turn_id = ?", "turn_id = ?", (turn_id,)))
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
                "conversation_id = ? AND " + active,
                "session_id = ? AND " + active,
                (session_id,),
                current_only=True,
            )
        )

    def pending(self):
        active = "state IN ('reserved', 'classifying', 'selected', 'dispatching')"
        records = self._records(active, active, limit=64, current_only=True)
        if any(record.state not in ROUTING_ACTIVE_STATES for record in records):
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return records

    def previous_submission(self, session_id):
        require_correlation_id(session_id)
        record = self._one(
            self._records(
                "conversation_id = ? AND state = 'submitted'",
                "session_id = ? AND state = 'submitted'",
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
            return previous, False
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
            self._db.execute(
                """INSERT INTO conversation_routing_attempts
                (attempt_id, conversation_id, request_key_digest, state, revision, turn_id,
                 latest_event_id, payload_json, history_transition_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, """
                + _CURRENT_TRANSITION
                + ")",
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
            return self.get(record.attempt_id), True

    def advance(self, expected, *, scope=None, **changes):
        self._writer(scope)
        # Read the caller's expected revision in the original writer cut before
        # entering the mutation. A concurrent change still has to satisfy the
        # projection CAS and the canonical post-write receipt.
        if self.get(expected.attempt_id) != expected:
            raise RoutingAttemptConflict("routing_attempt_revision_changed")
        if not self._is_current(expected):
            raise RoutingAttemptConflict("routing_attempt_history_changed")
        current = expected.advance(**changes)
        written = publish_route(self, _ROUTING_READS, expected, current, scope)
        if written is not NotImplemented:
            return written
        with repository_write(self, scope):
            event = self._append(current)
            self._db.execute(
                """UPDATE conversation_routing_attempts SET state = ?, revision = ?, turn_id = ?,
                latest_event_id = ?, payload_json = ? WHERE attempt_id = ? AND revision = ?""",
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
            or record.session_id != session_id
            or record.selected_target.family != family
            or record.selected_target.preset_id != preset_id
            or record.selected_target.preset_revision != preset_revision
            or record.submitted_content_object_id != submitted_content_object_id
            or record.target_idempotency_key != idempotency_key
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
            getattr(relation, key) != value for key, value in fields.items()
        ):
            raise RoutingAttemptConflict("routing_attempt_relation_invalid")


_ROUTING_READS = RoutingReadAdapter(
    SQLiteRoutingAttemptStore,
    "sqlite",
    write_stores=(SQLiteEventStore, SQLiteBraneStore, SQLiteRelationStore),
)
