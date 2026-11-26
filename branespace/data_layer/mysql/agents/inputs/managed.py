"""Native, exact-transaction projections for private managed queued intent."""

from dataclasses import replace

from branespace.data_layer.mysql.database.event_queries import (
    identity_facts,
    identity_key,
    identity_match,
)
from branespace.data_layer.mysql.database.records import insert, project
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.governance.identity.enrolled_nodes import MySQLEnrolledNodeStore
from branespace.data_layer.mysql.governance.identity.ownership import MySQLResourceOwnershipStore
from branespace.data_layer.mysql.runtime.history import MySQLHistoryReader
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
from branespace.kernel.domain.agents.sessions.managed_input_content import (
    require_managed_input_content,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CAPTURE_EVENT,
    CAPTURE_RELATION,
    CONTROL_EVENT,
    ManagedPendingInputCapture,
    PendingInputControl,
    PendingInputFact,
    input_relation_id,
    require_initial_input,
    require_input_change,
    require_managed_input_record,
    require_uuid,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.agents.pending_inputs import PendingInputHead, PendingInputInspection

_FIELDS = tuple(PendingInput.__dataclass_fields__)
_ACTIVE = "('pending', 'dispatching', 'running', 'applied', 'held')"
_TURN_SOURCE = "kernel.conversation.runtime"
_ACCEPTED = "kernel.conversation.turn.accepted"


class MySQLPendingInputStore:
    def __init__(
        self,
        connection,
        transactions,
        *,
        turns=None,
        history=None,
        expected_history=None,
        content=None,
    ):
        self._connection, self._transactions = (connection, transactions)
        self._turns = turns
        self._content = content
        self._history = MySQLHistoryReader(connection, transactions) if history is None else history
        self._expected_history = expected_history
        self._events = MySQLEventStore(connection, transactions)
        self._branes = MySQLBraneStore(connection, transactions)
        self._relations = MySQLRelationStore(connection, transactions)
        self._ownership = MySQLResourceOwnershipStore(connection, transactions)
        self._nodes = MySQLEnrolledNodeStore(connection, transactions=transactions)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._transactions.require_active_for_connection(
            scope, connection=self._history._connection
        )
        if self._turns is not None:
            self._transactions.require_active_for_connection(
                scope, connection=self._turns._connection
            )

    def _current(self, scope):
        self._active(scope)
        return self._history.require_current(self._expected_history, scope=scope)

    def _require_current_capture(self, capture, scope):
        current = self._current(scope)
        if (capture.authority_scope.store_id, capture.authority_scope.history_id) != (
            current.identity.store_id,
            current.history_id,
        ):
            raise PendingInputConflict("Historical queue intent cannot become current work.")
        return current

    def get(self, session_id, input_id, *, scope):
        return self._read_input(session_id, input_id, scope=scope)[0]

    def inspect(self, session_id, input_id, *, scope):
        fact, capture = self._read_input(session_id, input_id, scope=scope)
        return None if fact is None else PendingInputInspection(fact, capture)

    def _read_input(self, session_id, input_id, *, scope, capture=None):
        self._active(scope)
        require_uuid(session_id)
        require_uuid(input_id)
        row = native_row(
            self._connection,
            "SELECT * FROM conversation_pending_inputs WHERE input_id = %(1)s",
            (input_id,),
        )
        first, latest = self._input_history(input_id)
        if row is None and first is None and (latest is None):
            if self.get_capture(session_id, input_id, scope=scope) is not None:
                raise PendingInputConflict("Managed queue input projection needs repair.")
            return (None, None)
        if row is None or first is None or latest is None:
            raise PendingInputConflict("Managed queue input projection needs repair.")
        capture = (
            self.get_capture(session_id, input_id, scope=scope) if capture is None else capture
        )
        if capture is None:
            raise PendingInputConflict("Managed queue input origin is unavailable.")
        record = PendingInput(**{field: row[field] for field in _FIELDS})
        require_managed_input_record(record)
        self._input_fact(first, capture)
        self._input_fact(latest, capture)
        self._history.require_fact_history(
            capture.authority_scope.history_id,
            first.sequence,
            scope=scope,
            last_sequence=max(latest.sequence, capture.source_event_sequence),
        )
        initial = PendingInput(**dict(first.payload))
        canonical = PendingInput(**dict(latest.payload))
        require_managed_input_record(canonical)
        require_initial_input(
            initial, replace(capture, source_event_id=None, source_event_sequence=None)
        )
        if (
            record.session_id != session_id
            or row["latest_event_id"] != latest.id
            or record != canonical
            or (record.payload() != latest.payload)
            or (first.sequence >= capture.source_event_sequence)
            or any(
                getattr(record, key) != getattr(initial, key)
                for key in (
                    "input_id",
                    "session_id",
                    "mode",
                    "request_digest",
                    "target_turn_id",
                )
            )
            or ((record.revision == 1) != (first.id == latest.id))
        ):
            raise PendingInputConflict("Managed queue input contradicts canonical history.")
        self._input_graph(record, first, latest)
        return (PendingInputFact(record, latest.id, latest.sequence), capture)

    def list_active(self, session_id, *, scope):
        return tuple(item.input for item in self.list_active_inspections(session_id, scope=scope))

    def list_active_inspections(self, session_id, *, scope):
        current = self._current(scope)
        require_uuid(session_id)
        candidates = native_rows(
            self._connection,
            (
                f"WITH facts AS (SELECT "
                f"{identity_key('input_id')}"
                f" AS input_id, (CASE WHEN CHAR_LENGTH(CASE WHEN "
                f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.state')) COLLATE "
                f"utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
                f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.state')) COLLATE "
                f"utf8mb4_0900_bin) END)<=16 THEN CASE WHEN "
                f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.state')) COLLATE "
                f"utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
                f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.state')) COLLATE "
                f"utf8mb4_0900_bin) END END) AS state, ROW_NUMBER() OVER (PARTITION BY "
                f"{identity_key('input_id')}"
                f" ORDER BY sequence DESC) AS current_rank FROM events WHERE "
                f"event_type=%(kind)s AND "
                f"{identity_match('session_id')}"
                f"), identities AS (SELECT input_id FROM facts WHERE current_rank=1 AND "
                f"state IN "
                f"{_ACTIVE}"
                f" UNION SELECT input_id FROM conversation_pending_inputs WHERE "
                f"session_id=%(session_id)s AND state IN "
                f"{_ACTIVE}"
                f") SELECT input_id FROM identities ORDER BY input_id"
            ),
            {"kind": INPUT_EVENT, "session_id": session_id},
        )
        facts = tuple(
            self._read_input(session_id, item["input_id"], scope=scope) for item in candidates
        )
        if any((item is None or item.record.state not in ACTIVE_INPUT_STATES for item, _ in facts)):
            raise PendingInputConflict("Managed queue active projections need repair.")
        records = tuple(
            (
                PendingInputInspection(item, capture)
                for item, capture in facts
                if capture.authority_scope.history_id == current.history_id
            )
        )
        if len(records) > MAX_PENDING_INPUTS:
            raise PendingInputConflict("Managed queue exceeds its active input bound.")
        return tuple(
            sorted(
                records, key=lambda item: (item.input.record.position, item.input.record.input_id)
            )
        )

    def get_capture(self, session_id, input_id, *, scope):
        self._active(scope)
        require_uuid(session_id)
        require_uuid(input_id)
        row = native_row(
            self._connection,
            "SELECT * FROM managed_pending_input_origins WHERE input_id = %(1)s",
            (input_id,),
        )
        events = native_rows(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('input_id')}"
                f" ORDER BY sequence LIMIT 2"
            ),
            {"kind": CAPTURE_EVENT, "input_id": input_id},
        )
        if row is None and (not events):
            return None
        if row is None or len(events) != 1:
            raise PendingInputConflict("Managed queue origin projection needs repair.")
        event = _event(events[0])
        capture = ManagedPendingInputCapture.from_payload(
            event.payload, event_id=event.id, event_sequence=event.sequence
        )
        history = self._history.current(scope=scope)
        self._history.require_fact_history(
            capture.authority_scope.history_id, event.sequence, scope=scope
        )
        if (
            capture.session_id != session_id
            or capture.authority_scope.store_id != history.identity.store_id
            or dict(row) != {**capture.payload(), "source_event_id": event.id}
            or (event.source != INPUT_SOURCE)
            or (event.actor_id != capture.authority_scope.principal_scope.principal_id)
            or (self._owner(session_id) != capture.authority_scope.principal_scope)
        ):
            raise PendingInputConflict("Managed queue origin contradicts canonical authority.")
        node = self._nodes.get_node(capture.node_id, scope=scope)
        if node is None or (
            node.authority_scope != capture.authority_scope
            or node.enrollment_event_id != capture.enrollment_event_id
        ):
            raise PendingInputConflict("Managed queue origin enrollment differs.")
        enrollment = self._events.get_event(capture.enrollment_event_id)
        initial, _latest = self._input_history(input_id)
        if (
            enrollment is None
            or initial is None
            or (not enrollment.sequence < initial.sequence < event.sequence)
        ):
            raise PendingInputConflict("Managed queue origin precedes its enrollment.")
        self._require_relation(
            input_id,
            "origin",
            "node",
            capture.node_id,
            RelationTargetType.BRANE,
            event.id,
            relation_type=CAPTURE_RELATION,
        )
        return capture

    def control(self, session_id, *, scope):
        history = self._current(scope)
        require_uuid(session_id)
        owner = self._owner(session_id)
        row = native_row(
            self._connection,
            "SELECT * FROM conversation_input_controls WHERE session_id = %(1)s AND history_id = %(2)s",
            (session_id, history.history_id),
        )
        latest = native_row(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('session_id')}"
                f" AND ("
                f"{identity_match('history_id')}"
                f" OR ((NOT (JSON_CONTAINS_PATH(payload_json,'one','$.history_id')=1) OR "
                f"((JSON_TYPE(JSON_EXTRACT(payload_json, '$.history_id')) COLLATE "
                f"utf8mb4_0900_bin)='NULL')) AND %(history_id)s=%(initial_history_id)s)) "
                f"ORDER BY sequence DESC LIMIT 1"
            ),
            {
                "kind": CONTROL_EVENT,
                "session_id": session_id,
                "history_id": history.history_id,
                "initial_history_id": history.identity.history_id,
            },
        )
        if row is None and latest is None:
            return PendingInputControl(session_id, history_id=history.history_id)
        if row is None or latest is None:
            raise PendingInputConflict("Managed queue controls need canonical repair.")
        event = _event(latest)
        control = PendingInputControl(
            row["session_id"],
            row["revision"],
            bool(row["paused"]),
            row["reviewed_turn_id"],
            row["latest_event_id"],
            event.sequence,
            event.payload.get("history_id"),
        )
        self._history.require_fact_history(history.history_id, event.sequence, scope=scope)
        if (
            control.source_event_id != event.id
            or control.payload() != event.payload
            or type(event.payload.get("paused")) is not bool
            or (type(event.payload.get("revision")) is not int)
            or (event.source != INPUT_SOURCE)
            or (event.actor_id != owner.principal_id)
            or (control.history_id is None and history.history_id != history.identity.history_id)
        ):
            raise PendingInputConflict("Managed queue controls contradict canonical authority.")
        if control.reviewed_turn_id is not None:
            self._reviewed_turn(
                session_id,
                control.reviewed_turn_id,
                owner,
                history_id=history.history_id,
                before_sequence=event.sequence,
            )
        return replace(control, history_id=history.history_id)

    def create(self, record, capture, *, command, scope):
        self._active(scope)
        require_initial_input(record, capture)
        require_managed_input_content(record, command)
        if self._content is None:
            raise PendingInputConflict("Managed input content custody is unavailable.")
        self._require_current_capture(capture, scope)
        current = self.get(record.session_id, record.input_id, scope=scope)
        if current is not None:
            previous_capture = self.get_capture(record.session_id, record.input_id, scope=scope)
            if (
                current.record.request_digest != record.request_digest
                or previous_capture.payload() != capture.payload()
            ):
                raise PendingInputConflict("Managed queue request identity was already used.")
            return current
        if len(self.list_active(record.session_id, scope=scope)) >= MAX_PENDING_INPUTS:
            raise PendingInputConflict("The queue is full (16 inputs).")
        if self._owner(record.session_id) != capture.authority_scope.principal_scope:
            raise PendingInputConflict("Managed queue private ownership differs.")
        node = self._nodes.get_node(capture.node_id, scope=scope)
        if node is None or (
            node.state != "active"
            or node.authority_scope != capture.authority_scope
            or node.enrollment_event_id != capture.enrollment_event_id
        ):
            raise PendingInputConflict("Managed queue origin enrollment differs.")
        with self._transactions.savepoint():
            event = self._append(record, capture)
            self._branes.create_brane(
                brane_id=record.input_id, brane_type=INPUT_BRANE, source_event_id=event.id
            )
            self._content.publish(brane_id=record.input_id, command=command, scope=scope)
            self._create_relation(
                record, "conversation", "conversation", record.session_id, event.id
            )
            self._content_relation(record, event.id)
            self._project(record, event.id)
            origin = self._events.append(
                event_type=CAPTURE_EVENT,
                source=INPUT_SOURCE,
                actor_id=capture.authority_scope.principal_scope.principal_id,
                payload=capture.payload(),
            )
            values = {**capture.payload(), "source_event_id": origin.id}
            insert(self._connection, "managed_pending_input_origins", values)
            self._create_relation(
                record, "origin", "node", capture.node_id, origin.id, relation_type=CAPTURE_RELATION
            )
            result = self.get(record.session_id, record.input_id, scope=scope)
        return result

    def update(self, record, *, previous, scope):
        self._active(scope)
        if type(previous) is not PendingInputFact:
            raise PendingInputConflict("Managed queue prior fact is invalid.")
        require_input_change(record, previous.record)
        current = self.get(record.session_id, record.input_id, scope=scope)
        if current != previous:
            raise PendingInputConflict("Managed queue input changed. Refresh before editing.")
        capture = self.get_capture(record.session_id, record.input_id, scope=scope)
        self._require_current_capture(capture, scope)
        with self._transactions.savepoint():
            event = self._append(record, capture)
            if record.command_object_id != previous.record.command_object_id:
                self._content_relation(record, event.id)
            if record.turn_id != previous.record.turn_id:
                self._create_relation(record, "turn", "turn", record.turn_id, event.id)
            self._project(record, event.id)
            result = self.get(record.session_id, record.input_id, scope=scope)
        return result

    def set_control(
        self,
        session_id,
        *,
        expected_revision,
        paused,
        reviewed_turn_id=None,
        principal_scope,
        scope,
    ):
        self._active(scope)
        if self._owner(session_id) != principal_scope:
            raise PendingInputConflict("Managed queue private ownership differs.")
        current = self.control(session_id, scope=scope)
        if type(expected_revision) is not int or current.revision != expected_revision:
            raise PendingInputConflict("Managed queue controls changed. Refresh before editing.")
        if type(paused) is not bool:
            raise PendingInputConflict("Managed queue pause state is invalid.")
        if reviewed_turn_id is not None:
            require_uuid(reviewed_turn_id)
            self._reviewed_turn(
                session_id, reviewed_turn_id, principal_scope, history_id=current.history_id
            )
        payload = dict(
            session_id=session_id,
            revision=current.revision + 1,
            paused=paused,
            reviewed_turn_id=reviewed_turn_id,
            history_id=current.history_id,
        )
        with self._transactions.savepoint():
            event = self._events.append(
                event_type=CONTROL_EVENT,
                source=INPUT_SOURCE,
                actor_id=principal_scope.principal_id,
                payload=payload,
            )
            project(
                self._connection,
                self._transactions,
                "conversation_input_controls",
                {
                    "session_id": session_id,
                    "revision": payload["revision"],
                    "paused": int(paused),
                    "reviewed_turn_id": reviewed_turn_id,
                    "latest_event_id": event.id,
                    "history_id": current.history_id,
                },
                keys=("history_id", "session_id"),
            )
            result = self.control(session_id, scope=scope)
        return result

    def require_head(
        self,
        session_id,
        input_id,
        *,
        expected_revision,
        expected_control_revision,
        node_id,
        enrollment_event_id,
        scope,
    ):
        self._active(scope)
        require_uuid(input_id)
        require_uuid(node_id)
        require_uuid(enrollment_event_id)
        control = self.control(session_id, scope=scope)
        if self._turns is None:
            raise PendingInputConflict("Managed queue current-turn reader is unavailable.")
        latest_turn = self._turns.latest_for_conversation(session_id)
        if (
            latest_turn is not None
            and latest_turn.state.value in {"failed", "cancelled", "outcome_unknown"}
            and (
                control.reviewed_turn_id != latest_turn.turn_id
                or control.source_event_sequence is None
                or control.source_event_sequence <= latest_turn.latest_event_sequence
            )
        ):
            raise PendingInputConflict("Managed queue requires review of the latest failed turn.")
        items = self.list_active(session_id, scope=scope)
        if (
            type(expected_revision) is not int
            or type(expected_control_revision) is not int
            or control.paused
            or (control.revision != expected_control_revision)
            or (not items)
            or any(item.record.state != "pending" for item in items)
            or (items[0].record.input_id != input_id)
            or (items[0].record.revision != expected_revision)
        ):
            raise PendingInputConflict("Managed queue head is unavailable or changed.")
        capture = self.get_capture(session_id, input_id, scope=scope)
        if capture is None or (
            capture.node_id != node_id or capture.enrollment_event_id != enrollment_event_id
        ):
            raise PendingInputConflict("Managed queue head belongs to another enrolled node.")
        return PendingInputHead(items[0], control, capture, scope)

    def _owner(self, session_id):
        require_uuid(session_id)
        row = native_row(
            self._connection,
            "SELECT principal_id, private_space_id FROM resource_ownerships WHERE resource_id = %(1)s",
            (session_id,),
        )
        if row is None:
            raise PendingInputConflict("Managed queue private ownership is unavailable.")
        owner = PrincipalScope(row["principal_id"], row["private_space_id"])
        if self._ownership.get_owned(session_id, owner) is None:
            raise PendingInputConflict("Managed queue private ownership is unavailable.")
        return owner

    def _input_history(self, input_id):
        first = identity_facts(
            self._connection, (INPUT_EVENT,), "input_id", input_id, first=True, limit=1
        )
        latest = identity_facts(
            self._connection, (INPUT_EVENT,), "input_id", input_id, first=False, limit=1
        )
        return (first[0] if first else None, latest[0] if latest else None)

    def _input_fact(self, event, capture):
        if (
            event.source != INPUT_SOURCE
            or event.actor_id != capture.authority_scope.principal_scope.principal_id
            or event.payload.get("input_id") != capture.input_id
            or (event.payload.get("session_id") != capture.session_id)
        ):
            raise PendingInputConflict("Managed queue input authority is invalid.")

    def _input_graph(self, record, first, latest):
        brane = self._branes.get_brane(record.input_id)
        if brane is None or brane.brane_type != INPUT_BRANE or brane.source_event_id != first.id:
            raise PendingInputConflict("Managed queue brane provenance is invalid.")
        self._require_relation(
            record.input_id,
            "conversation",
            "conversation",
            record.session_id,
            RelationTargetType.BRANE,
            first.id,
        )
        content = native_row(
            self._connection,
            (
                "SELECT e.* FROM relations r JOIN events e ON e.id = r.source_event_id JOIN "
                "relation_participants i ON i.relation_id = r.id AND i.role = 'input' AND "
                "i.target_type = 'brane' AND i.position = 1 JOIN relation_participants c ON "
                "c.relation_id = r.id AND c.role = 'content' AND c.target_type = 'object' AND "
                "c.position = 2 WHERE r.relation_type = 'core.conversation.pending_input.conten"
                "t' AND i.target_id = %(1)s AND c.target_id = %(2)s ORDER BY e.sequence DESC "
                "LIMIT 1"
            ),
            (record.input_id, record.command_object_id),
        )
        if content is None:
            raise PendingInputConflict("Managed queue content relation is unavailable.")
        content = _event(content)
        if (
            content.event_type != INPUT_EVENT
            or content.source != INPUT_SOURCE
            or content.actor_id != first.actor_id
            or (content.sequence > latest.sequence)
            or (content.payload.get("input_id") != record.input_id)
            or (content.payload.get("session_id") != record.session_id)
            or (content.payload.get("command_object_id") != record.command_object_id)
        ):
            raise PendingInputConflict("Managed queue content provenance is invalid.")
        content_record = PendingInput(**dict(content.payload))
        self._require_relation(
            record.input_id,
            "content:" + str(content_record.revision),
            "content",
            record.command_object_id,
            RelationTargetType.OBJECT,
            content.id,
            relation_type="core.conversation.pending_input.content",
        )
        if record.turn_id is not None:
            relation = self._relations.get_relation(input_relation_id(record.input_id, "turn"))
            event = None if relation is None else self._events.get_event(relation.source_event_id)
            if (
                event is None
                or event.event_type != INPUT_EVENT
                or event.source != INPUT_SOURCE
                or (event.actor_id != first.actor_id)
                or (event.sequence > latest.sequence)
                or (event.payload.get("input_id") != record.input_id)
                or (event.payload.get("session_id") != record.session_id)
                or (event.payload.get("turn_id") != record.turn_id)
                or (event.payload.get("state") != "running")
            ):
                raise PendingInputConflict("Managed queue turn provenance is invalid.")
            self._require_relation(
                record.input_id, "turn", "turn", record.turn_id, RelationTargetType.BRANE, event.id
            )

    def _require_relation(
        self,
        input_id,
        identity_role,
        target_role,
        target_id,
        target_type,
        event_id,
        *,
        relation_type=None,
    ):
        relation = self._relations.get_relation(input_relation_id(input_id, identity_role))
        if (
            relation is None
            or relation.source_event_id != event_id
            or relation.relation_type
            != (relation_type or "core.conversation.pending_input." + identity_role)
            or (relation.schema_version != 1)
            or (relation.weight != 1.0)
            or (
                relation.participants
                != (
                    RelationParticipant("input", RelationTargetType.BRANE, input_id, 1),
                    RelationParticipant(target_role, target_type, target_id, 2),
                )
            )
        ):
            raise PendingInputConflict("Managed queue relation provenance is invalid.")

    def _create_relation(
        self,
        record,
        identity_role,
        target_role,
        target_id,
        event_id,
        *,
        relation_type=None,
        target_type=RelationTargetType.BRANE,
    ):
        self._relations.create_relation(
            relation_id=input_relation_id(record.input_id, identity_role),
            relation_type=relation_type or "core.conversation.pending_input." + identity_role,
            source_event_id=event_id,
            participants=(
                RelationParticipant("input", RelationTargetType.BRANE, record.input_id, 1),
                RelationParticipant(target_role, target_type, target_id, 2),
            ),
        )

    def _content_relation(self, record, event_id):
        self._create_relation(
            record,
            "content:" + str(record.revision),
            "content",
            record.command_object_id,
            event_id,
            relation_type="core.conversation.pending_input.content",
            target_type=RelationTargetType.OBJECT,
        )

    def _append(self, record, capture):
        return self._events.append(
            event_type=INPUT_EVENT,
            source=INPUT_SOURCE,
            actor_id=capture.authority_scope.principal_scope.principal_id,
            payload=record.payload(),
        )

    def _project(self, record, event_id):
        project(
            self._connection,
            self._transactions,
            "conversation_pending_inputs",
            {field: getattr(record, field) for field in _FIELDS} | {"latest_event_id": event_id},
            keys=("input_id",),
        )

    def _reviewed_turn(self, session_id, turn_id, owner, *, history_id, before_sequence=None):
        accepted = native_row(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('conversation_id')}"
                f" AND "
                f"{identity_match('managed.history_id', 'history_id')}"
                f" AND (%(before_sequence)s IS NULL OR sequence<%(before_sequence)s) ORDER BY "
                f"sequence DESC LIMIT 1"
            ),
            {
                "kind": _ACCEPTED,
                "conversation_id": session_id,
                "history_id": history_id,
                "before_sequence": before_sequence,
            },
        )
        row = native_row(
            self._connection,
            "SELECT * FROM conversation_agent_turns WHERE turn_id = %(1)s",
            (turn_id,),
        )
        last = native_row(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type LIKE %(event_pattern)s AND "
                f"{identity_match('turn_id')}"
                f" AND (%(before_sequence)s IS NULL OR sequence<%(before_sequence)s) ORDER BY "
                f"sequence DESC LIMIT 1"
            ),
            {
                "turn_id": turn_id,
                "before_sequence": before_sequence,
                "event_pattern": "kernel.conversation.turn.%",
            },
        )
        if row is None or accepted is None or last is None:
            raise PendingInputConflict("Managed queue reviewed turn is unavailable.")
        first, latest = (_event(accepted), _event(last))
        provider = first.payload.get("agent_provider_plugin_id")
        terminal_actor = (
            provider if row["state"] in {"failed", "outcome_unknown"} else owner.principal_id
        )
        if (
            row["conversation_id"] != session_id
            or row["state"] not in {"failed", "cancelled", "outcome_unknown"}
            or first.source != _TURN_SOURCE
            or (latest.source != _TURN_SOURCE)
            or (first.actor_id != owner.principal_id)
            or (type(provider) is not str)
            or (not provider)
            or (row["agent_provider_plugin_id"] != provider)
            or (latest.actor_id != terminal_actor)
            or (first.payload.get("turn_id") != turn_id)
            or (latest.payload.get("turn_id") != turn_id)
            or (latest.payload.get("conversation_id") != session_id)
            or (first.id != row["accepted_event_id"])
            or (first.sequence != row["accepted_event_sequence"])
            or (latest.id != row["latest_event_id"])
            or (latest.sequence != row["latest_event_sequence"])
            or (latest.event_type != "kernel.conversation.turn." + row["state"])
            or (latest.payload.get("previous_revision") != row["revision"] - 1)
        ):
            raise PendingInputConflict("Managed queue reviewed turn contradicts canonical history.")
