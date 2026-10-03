"""Canonical routing receipts with a rebuildable lookup projection."""

import json
from contextlib import nullcontext
from uuid import UUID, uuid5

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttempt,
    RoutingAttemptConflict,
    routing_attempt_from_payload,
    validate_routing_transition,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)


class SQLiteRoutingAttemptStore:
    def __init__(self, connection):
        self._db = connection
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def _writer(self):
        if not self._db.in_transaction:
            raise RoutingAttemptConflict("routing_attempt_transaction_required")

    def get(self, attempt_id):
        require_correlation_id(attempt_id)
        with nullcontext() if self._db.in_transaction else sqlite_read_snapshot(self._db):
            row = self._db.execute(
                "SELECT * FROM conversation_routing_attempts WHERE attempt_id = ?", (attempt_id,)
            ).fetchone()
            rows = self._db.execute(
                """SELECT id, actor_id, payload_json FROM events
                WHERE source = 'kernel.profile_routing'
                  AND event_type = 'kernel.profile_routing.attempt.updated'
                  AND json_extract(payload_json, '$.attempt_id') = ?
                ORDER BY sequence LIMIT 13""",
                (attempt_id,),
            ).fetchall()
            brane = self._branes.get_brane(attempt_id)
            if row is None and not rows and brane is None:
                return None
            if row is None or not 1 <= len(rows) <= 12 or brane is None:
                raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
            previous = None
            for event in rows:
                if event["actor_id"] != "local.node.operator":
                    raise RoutingAttemptConflict("routing_attempt_actor_invalid")
                try:
                    current = routing_attempt_from_payload(json.loads(event["payload_json"]))
                    if previous is None:
                        if current.state != "reserved" or current.revision != 1:
                            raise ValueError
                    else:
                        validate_routing_transition(previous, current)
                except (TypeError, ValueError) as error:
                    raise RoutingAttemptConflict("routing_attempt_lineage_invalid") from error
                previous = current
            if (
                previous.attempt_id != attempt_id
                or brane.brane_type != ROUTING_ATTEMPT_BRANE
                or brane.source_event_id != rows[0]["id"]
                or row["latest_event_id"] != rows[-1]["id"]
                or row["conversation_id"] != previous.session_id
                or row["request_key_digest"] != previous.request_key_digest
                or row["state"] != previous.state
                or row["revision"] != previous.revision
                or row["turn_id"] != previous.turn_id
                or json.loads(row["payload_json"]) != previous.payload()
            ):
                raise RoutingAttemptConflict("routing_attempt_projection_invalid")
            self._require_relation(previous, "conversation", previous.session_id, rows[0]["id"])
            if previous.turn_id is not None:
                self._require_relation(previous, "turn", previous.turn_id, rows[-1]["id"])
            return previous

    def by_request(self, digest):
        require_digest(digest)
        row = self._db.execute(
            "SELECT attempt_id FROM conversation_routing_attempts WHERE request_key_digest = ?",
            (digest,),
        ).fetchone()
        return None if row is None else self.get(row["attempt_id"])

    def for_turn(self, turn_id):
        require_correlation_id(turn_id)
        row = self._db.execute(
            "SELECT attempt_id FROM conversation_routing_attempts WHERE turn_id = ?", (turn_id,)
        ).fetchone()
        return None if row is None else self.get(row["attempt_id"])

    def active_for_conversation(self, session_id):
        require_correlation_id(session_id)
        row = self._db.execute(
            """SELECT attempt_id FROM conversation_routing_attempts WHERE conversation_id = ?
            AND state IN ('reserved', 'classifying', 'selected', 'dispatching')""",
            (session_id,),
        ).fetchone()
        return None if row is None else self.get(row["attempt_id"])

    def pending(self):
        rows = self._db.execute(
            """SELECT attempt_id FROM conversation_routing_attempts
            WHERE state IN ('reserved', 'classifying', 'selected', 'dispatching')
            ORDER BY rowid LIMIT 64"""
        ).fetchall()
        return tuple(self.get(row["attempt_id"]) for row in rows)

    def previous_submission(self, session_id):
        require_correlation_id(session_id)
        row = self._db.execute(
            """SELECT attempt_id FROM conversation_routing_attempts WHERE conversation_id = ?
            AND state = 'submitted' ORDER BY rowid DESC LIMIT 1""",
            (session_id,),
        ).fetchone()
        return None if row is None else self.get(row["attempt_id"])

    def reserve(self, record):
        self._writer()
        if type(record) is not RoutingAttempt or record.revision != 1 or record.state != "reserved":
            raise RoutingAttemptConflict("routing_attempt_reservation_invalid")
        previous = self.by_request(record.request_key_digest)
        if previous is not None:
            if previous.request_digest != record.request_digest:
                raise RoutingAttemptConflict("routing_attempt_request_changed")
            return previous, False
        if self.active_for_conversation(record.session_id) is not None:
            raise RoutingAttemptConflict("routing_conversation_busy")
        event = self._append(record)
        self._branes.create_brane(
            brane_id=record.attempt_id, brane_type=ROUTING_ATTEMPT_BRANE, source_event_id=event.id
        )
        self._db.execute(
            """INSERT INTO conversation_routing_attempts
            (attempt_id, conversation_id, request_key_digest, state, revision, turn_id,
             latest_event_id, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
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

    def advance(self, expected, **changes):
        self._writer()
        if self.get(expected.attempt_id) != expected:
            raise RoutingAttemptConflict("routing_attempt_revision_changed")
        current = expected.advance(**changes)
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
    ):
        self._writer()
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
