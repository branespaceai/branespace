"""Event-first pending input projections. All mutations require the writer transaction."""

import json
from uuid import UUID, uuid5

from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType

FIELDS = tuple(PendingInput.__dataclass_fields__)


class SQLitePendingInputStore:
    def __init__(self, connection):
        self.db = connection
        self.events = SQLiteEventStore(connection)

    def _writer(self):
        if not self.db.in_transaction:
            raise PendingInputConflict("A pending-input writer transaction is required.")

    def get(self, input_id):
        row = self.db.execute(
            "SELECT * FROM conversation_pending_inputs WHERE input_id = ?", (input_id,)
        ).fetchone()
        if row is None:
            return None
        record = PendingInput(**{key: row[key] for key in FIELDS})
        event = self.events.get_event(row["latest_event_id"])
        if (
            event is None
            or event.source != INPUT_SOURCE
            or event.event_type != INPUT_EVENT
            or event.actor_id != "local.node.operator"
            or event.payload != record.payload()
        ):
            raise PendingInputConflict("Pending-input projection does not match canonical state.")
        return record

    def list(self, session_id, *, active=True):
        condition = (
            " AND state IN ('pending', 'dispatching', 'running', 'applied', 'held')"
            if active
            else ""
        )
        rows = self.db.execute(
            "SELECT input_id FROM conversation_pending_inputs WHERE session_id = ? "
            + condition
            + " ORDER BY position, input_id",
            (session_id,),
        ).fetchall()
        return tuple(self.get(row[0]) for row in rows)

    def steering_count(self, turn_id):
        return self.db.execute(
            "SELECT COUNT(*) FROM conversation_pending_inputs WHERE mode = 'steer' AND target_turn_id = ?",
            (turn_id,),
        ).fetchone()[0]

    def sessions(self):
        return tuple(
            row[0]
            for row in self.db.execute(
                "SELECT DISTINCT session_id FROM conversation_pending_inputs "
                "WHERE state IN ('pending', 'dispatching', 'running', 'applied')"
            )
        )

    def control(self, session_id):
        row = self.db.execute(
            "SELECT * FROM conversation_input_controls WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            return dict(session_id=session_id, revision=0, paused=False, reviewed_turn_id=None)
        value = {key: row[key] for key in ("session_id", "revision", "paused", "reviewed_turn_id")}
        value["paused"] = bool(value["paused"])
        if self.events.get_event(row["latest_event_id"]).payload != value:
            raise PendingInputConflict("Queue controls do not match canonical state.")
        return value

    def routing_since_control(self, session_id):
        """Latest route, if its canonical update follows the queue control fact.

        A Resume reviews outcomes already observed by Core; it cannot acknowledge
        a future routing failure. Event sequence supplies this fence without a
        second persisted outcome/acknowledgement projection.
        """
        row = self.db.execute(
            """SELECT r.attempt_id, outcome.sequence AS outcome_sequence,
                      reviewed.sequence AS reviewed_sequence
               FROM conversation_routing_attempts r
               JOIN events outcome ON outcome.id = r.latest_event_id
               LEFT JOIN conversation_input_controls c ON c.session_id = r.conversation_id
               LEFT JOIN events reviewed ON reviewed.id = c.latest_event_id
               WHERE r.conversation_id = ? ORDER BY r.rowid DESC LIMIT 1""",
            (session_id,),
        ).fetchone()
        if row is None or row["outcome_sequence"] <= (row["reviewed_sequence"] or 0):
            return None
        return SQLiteRoutingAttemptStore(self.db).get(row["attempt_id"])

    def set_control(self, session_id, *, expected_revision, paused, reviewed_turn_id=None):
        self._writer()
        previous = self.control(session_id)
        if previous["revision"] != expected_revision:
            raise PendingInputConflict("Queue controls changed. Refresh before editing.")
        value = dict(
            session_id=session_id,
            revision=expected_revision + 1,
            paused=paused,
            reviewed_turn_id=reviewed_turn_id,
        )
        event = self.events.append(
            event_type="kernel.conversation_inputs.control.updated",
            actor_id="local.node.operator",
            source=INPUT_SOURCE,
            payload=value,
        )
        self.db.execute(
            "INSERT OR REPLACE INTO conversation_input_controls "
            "(session_id, revision, paused, reviewed_turn_id, latest_event_id) VALUES (?, ?, ?, ?, ?)",
            (session_id, value["revision"], int(paused), reviewed_turn_id, event.id),
        )
        return value

    def put(self, record, *, previous=None):
        self._writer()
        if self.get(record.input_id) != previous:
            raise PendingInputConflict("This input changed. Refresh before editing.")
        if previous is not None and record.revision != previous.revision + 1:
            raise PendingInputConflict("Invalid pending-input revision.")
        event = self.events.append(
            event_type=INPUT_EVENT,
            actor_id="local.node.operator",
            source=INPUT_SOURCE,
            payload=record.payload(),
        )
        if previous is None:
            SQLiteBraneStore(self.db).create_brane(
                brane_id=record.input_id, brane_type=INPUT_BRANE, source_event_id=event.id
            )
            self._relation(record, "conversation", record.session_id, event.id)
        if previous is None or previous.command_object_id != record.command_object_id:
            SQLiteRelationStore(self.db).create_relation(
                relation_id=str(uuid5(UUID(record.input_id), "content:" + str(record.revision))),
                relation_type="core.conversation.pending_input.content",
                source_event_id=event.id,
                participants=(
                    RelationParticipant("input", RelationTargetType.BRANE, record.input_id, 1),
                    RelationParticipant(
                        "content", RelationTargetType.OBJECT, record.command_object_id, 2
                    ),
                ),
            )
        self._project(record, event.id)
        if record.turn_id is not None and (previous is None or previous.turn_id != record.turn_id):
            self._relation(record, "turn", record.turn_id, event.id)
        return record

    def _project(self, record, event_id):
        columns = (*FIELDS, "latest_event_id")
        self.db.execute(
            f"INSERT OR REPLACE INTO conversation_pending_inputs ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            (*record.payload().values(), event_id),
        )

    def _relation(self, record, role, target, event_id):
        SQLiteRelationStore(self.db).create_relation(
            relation_id=str(uuid5(UUID(record.input_id), role)),
            relation_type="core.conversation.pending_input." + role,
            source_event_id=event_id,
            participants=(
                RelationParticipant("input", RelationTargetType.BRANE, record.input_id, 1),
                RelationParticipant(role, RelationTargetType.BRANE, target, 2),
            ),
        )

    def advance(self, record, **changes):
        return self.put(record.advance(**changes), previous=record)

    def link_submission(self, session_id, key, turn_id):
        # Called in the ordinary acceptance transaction, including routed handoffs.
        if not key.startswith("pending-input-"):
            return
        record = self.get(key.removeprefix("pending-input-"))
        if record is None:
            return
        if record.session_id != session_id or record.state != "dispatching":
            raise PendingInputConflict("Pending-input handoff is no longer current.")
        self.advance(record, state="running", turn_id=turn_id)

    def latest_turn(self, session_id):
        session = SQLiteAgentSessionTurnStore(self.db).get_session(session_id)
        if session is None or session.archived:
            raise PendingInputConflict("This conversation is unavailable.")
        return session

    def turn_for_run(self, run_id):
        row = self.db.execute(
            "SELECT turn_id FROM conversation_agent_turns WHERE run_id = ?", (run_id,)
        ).fetchone()
        return None if row is None else SQLiteAgentSessionTurnStore(self.db).get(row[0])

    def rebuild(self):
        self._writer()
        self.db.execute("DELETE FROM conversation_pending_inputs")
        self.db.execute("DELETE FROM conversation_input_controls")
        deleted_sessions = {
            json.loads(row[0])["session_id"]
            for row in self.db.execute(
                "SELECT payload_json FROM events WHERE event_type = ? AND source = ?",
                (AGENT_SESSION_DELETED_EVENT_TYPE, AGENT_SESSION_TURN_EVENT_SOURCE),
            )
        }
        for row in self.db.execute(
            "SELECT id, event_type, payload_json FROM events WHERE source = ? ORDER BY sequence",
            (INPUT_SOURCE,),
        ).fetchall():
            payload = json.loads(row["payload_json"])
            if payload.get("session_id") in deleted_sessions:
                continue
            if row["event_type"] == INPUT_EVENT:
                self._project(PendingInput(**payload), row["id"])
            elif row["event_type"] == "kernel.conversation_inputs.control.updated":
                self.db.execute(
                    "INSERT OR REPLACE INTO conversation_input_controls VALUES (?, ?, ?, ?, ?)",
                    (
                        payload["session_id"],
                        payload["revision"],
                        int(payload["paused"]),
                        payload["reviewed_turn_id"],
                        row["id"],
                    ),
                )
