"""SQLite managed queue facts on the caller's exact writer transaction."""

from contextlib import contextmanager
from dataclasses import replace

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.identity.nodes import SQLiteEnrolledNodeStore
from branespace.data_layer.sqlite.substrate.identity.ownership import SQLiteResourceOwnershipStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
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

FIELDS = tuple(PendingInput.__dataclass_fields__)
_ACTIVE = "('pending','dispatching','running','applied','held')"


class SQLiteManagedPendingInputStore:
    def __init__(self, connection, transactions, *, turns=None, content=None):
        self._connection, self._transactions = connection, transactions
        self._turns = turns
        self._content = content
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)
        self._ownership = SQLiteResourceOwnershipStore(connection, transactions=transactions)
        self._nodes = SQLiteEnrolledNodeStore(connection, transactions=transactions)

    def _require(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if self._turns is not None:
            self._transactions.require_active_for_connection(
                scope, connection=self._turns._connection
            )

    @contextmanager
    def _atomic(self):
        self._connection.execute("SAVEPOINT managed_pending_input")
        try:
            yield
        except BaseException:
            self._connection.execute("ROLLBACK TO managed_pending_input")
            self._connection.execute("RELEASE managed_pending_input")
            raise
        else:
            self._connection.execute("RELEASE managed_pending_input")

    def _history(self, event_type, key, identity):
        # These keys are adapter-owned constants, never caller SQL identifiers.
        if key not in {"input_id", "session_id"}:
            raise PendingInputConflict("Managed queue lookup is invalid.")
        query = f"SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.{key}') = ?"
        first = self._connection.execute(
            query + " ORDER BY sequence LIMIT 1", (event_type, identity)
        ).fetchone()
        latest = self._connection.execute(
            query + " ORDER BY sequence DESC LIMIT 1", (event_type, identity)
        ).fetchone()
        return tuple(None if row is None else event_from_row(row) for row in (first, latest))

    def _owner(self, session_id):
        require_uuid(session_id)
        row = self._connection.execute(
            "SELECT principal_id, private_space_id FROM resource_ownerships WHERE resource_id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            raise PendingInputConflict("Managed queue ownership is unavailable.")
        owner = PrincipalScope(row["principal_id"], row["private_space_id"])
        if self._ownership.get_owned(session_id, owner) is None:
            raise PendingInputConflict("Managed queue ownership is unavailable.")
        return owner

    def _relation(self, input_id, role, target, event_id, *, object_target=False):
        relation_type = (
            CAPTURE_RELATION
            if role == "origin"
            else "core.conversation.pending_input." + role.split(":")[0]
        )
        target_role = "node" if role == "origin" else role.split(":")[0]
        participants = (
            RelationParticipant("input", RelationTargetType.BRANE, input_id, 1),
            RelationParticipant(
                target_role,
                RelationTargetType.OBJECT if object_target else RelationTargetType.BRANE,
                target,
                2,
            ),
        )
        return input_relation_id(input_id, role), relation_type, participants, event_id

    def _require_relation(self, *arguments, **kwargs):
        identity, relation_type, participants, event_id = self._relation(*arguments, **kwargs)
        relation = self._relations.get_relation(identity)
        if (
            relation is None
            or relation.schema_version != 1
            or relation.weight != 1.0
            or (
                relation.relation_type,
                relation.participants,
                relation.source_event_id,
            )
            != (relation_type, participants, event_id)
        ):
            raise PendingInputConflict("Managed queue canonical relation is unavailable.")

    def _create_relation(self, *arguments, **kwargs):
        identity, relation_type, participants, event_id = self._relation(*arguments, **kwargs)
        self._relations.create_relation(
            relation_id=identity,
            relation_type=relation_type,
            participants=participants,
            source_event_id=event_id,
        )

    def get_capture(self, session_id, input_id, *, scope):
        self._require(scope)
        require_uuid(session_id)
        require_uuid(input_id)
        row = self._connection.execute(
            "SELECT * FROM managed_pending_input_origins WHERE input_id = ?", (input_id,)
        ).fetchone()
        first, last = self._history(CAPTURE_EVENT, "input_id", input_id)
        if row is None and first is None:
            return None
        if row is None or first is None or first.id != last.id:
            raise PendingInputConflict("Managed queue origin projection needs repair.")
        capture = ManagedPendingInputCapture.from_payload(
            first.payload, event_id=first.id, event_sequence=first.sequence
        )
        expected = {**capture.payload(), "source_event_id": first.id}
        if (
            dict(row) != expected
            or capture.session_id != session_id
            or first.source != INPUT_SOURCE
            or first.actor_id != capture.authority_scope.principal_scope.principal_id
            or self._owner(session_id) != capture.authority_scope.principal_scope
        ):
            raise PendingInputConflict("Managed queue origin differs from canonical ownership.")
        node = self._nodes.get_node(capture.node_id, scope=scope)
        if (
            node is None
            or node.authority_scope != capture.authority_scope
            or (node.enrollment_event_id != capture.enrollment_event_id)
        ):
            raise PendingInputConflict("Managed queue enrolled origin is unavailable.")
        enrolled = self._events.get_event(capture.enrollment_event_id)
        created, _latest = self._history(INPUT_EVENT, "input_id", input_id)
        if (
            created is None
            or enrolled is None
            or not enrolled.sequence < created.sequence < first.sequence
        ):
            raise PendingInputConflict("Managed queue origin provenance is out of order.")
        self._require_relation(input_id, "origin", capture.node_id, first.id)
        return capture

    def get(self, session_id, input_id, *, scope):
        return self._read_input(session_id, input_id, scope=scope)[0]

    def inspect(self, session_id, input_id, *, scope):
        fact, capture = self._read_input(session_id, input_id, scope=scope)
        return None if fact is None else PendingInputInspection(fact, capture)

    def _read_input(self, session_id, input_id, *, scope):
        self._require(scope)
        require_uuid(session_id)
        require_uuid(input_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_pending_inputs WHERE input_id = ?", (input_id,)
        ).fetchone()
        first, latest = self._history(INPUT_EVENT, "input_id", input_id)
        if row is None and first is None:
            if self.get_capture(session_id, input_id, scope=scope) is not None:
                raise PendingInputConflict("Managed queue input is missing.")
            return None, None
        if row is None or latest is None:
            raise PendingInputConflict("Managed queue input projection needs repair.")
        try:
            record = PendingInput(**{key: row[key] for key in FIELDS})
            initial = PendingInput(**dict(first.payload))
            canonical = PendingInput(**dict(latest.payload))
        except TypeError, ValueError:
            raise PendingInputConflict("Managed queue input is invalid.") from None
        capture = self.get_capture(session_id, input_id, scope=scope)
        if capture is None:
            raise PendingInputConflict("Managed queue origin is missing.")
        require_initial_input(
            initial, replace(capture, source_event_id=None, source_event_sequence=None)
        )
        require_managed_input_record(record)
        require_managed_input_record(canonical)
        actor = capture.authority_scope.principal_scope.principal_id
        if (
            (record.revision == 1) != (first.id == latest.id)
            or record.session_id != session_id
            or record.mode != "queue"
            or latest.source != INPUT_SOURCE
            or latest.actor_id != actor
            or row["latest_event_id"] != latest.id
            or dict(latest.payload) != record.payload()
            or record != canonical
            or first.source != INPUT_SOURCE
            or first.actor_id != actor
            or initial.revision != 1
            or initial.state != "pending"
            or initial.turn_id is not None
            or any(
                getattr(initial, key) != getattr(record, key)
                for key in ("input_id", "session_id", "mode", "request_digest", "target_turn_id")
            )
        ):
            raise PendingInputConflict("Managed queue input contradicts canonical history.")
        brane = self._branes.get_brane(input_id)
        if brane is None or brane.brane_type != INPUT_BRANE or brane.source_event_id != first.id:
            raise PendingInputConflict("Managed queue input brane is unavailable.")
        self._require_relation(input_id, "conversation", session_id, first.id)
        # The exact retained revision that introduced the current object owns its relation.
        content = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.input_id') = ? "
            "AND json_extract(payload_json, '$.command_object_id') = ? ORDER BY sequence LIMIT 1",
            (INPUT_EVENT, input_id, record.command_object_id),
        ).fetchone()
        content_event = event_from_row(content)
        if (
            content_event.source != INPUT_SOURCE
            or content_event.actor_id != actor
            or content_event.sequence > latest.sequence
            or content_event.payload.get("session_id") != session_id
        ):
            raise PendingInputConflict("Managed queue content provenance is invalid.")
        content_record = PendingInput(**dict(content_event.payload))
        self._require_relation(
            input_id,
            "content:" + str(content_record.revision),
            record.command_object_id,
            content_event.id,
            object_target=True,
        )
        if record.turn_id is not None:
            linked = self._connection.execute(
                "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.input_id') = ? "
                "AND json_extract(payload_json, '$.turn_id') = ? ORDER BY sequence LIMIT 1",
                (INPUT_EVENT, input_id, record.turn_id),
            ).fetchone()
            linked_event = None if linked is None else event_from_row(linked)
            if linked_event is None or (
                linked_event.source != INPUT_SOURCE
                or linked_event.actor_id != actor
                or linked_event.sequence > latest.sequence
                or linked_event.payload.get("session_id") != session_id
                or linked_event.payload.get("state") != "running"
            ):
                raise PendingInputConflict("Managed queue turn provenance is invalid.")
            self._require_relation(input_id, "turn", record.turn_id, linked["id"])
        return PendingInputFact(record, latest.id, latest.sequence), capture

    def list_active(self, session_id, *, scope):
        return tuple(item.input for item in self.list_active_inspections(session_id, scope=scope))

    def list_active_inspections(self, session_id, *, scope):
        self._require(scope)
        require_uuid(session_id)
        rows = self._connection.execute(
            "WITH ranked AS (SELECT payload_json, ROW_NUMBER() OVER (PARTITION BY "
            "json_extract(payload_json, '$.input_id') ORDER BY sequence DESC) AS n FROM events "
            "WHERE event_type = ?), current AS (SELECT payload_json FROM ranked WHERE n = 1), "
            "candidates AS (SELECT json_extract(payload_json, '$.input_id') AS input_id FROM current "
            "WHERE json_extract(payload_json, '$.session_id') = ? "
            f"AND json_extract(payload_json, '$.state') IN {_ACTIVE} "
            "UNION SELECT input_id FROM conversation_pending_inputs WHERE session_id = ? "
            f"AND state IN {_ACTIVE}) SELECT input_id FROM candidates LIMIT ?",
            (INPUT_EVENT, session_id, session_id, MAX_PENDING_INPUTS + 1),
        ).fetchall()
        if len(rows) > MAX_PENDING_INPUTS:
            raise PendingInputConflict("Managed queue exceeds its bounded capacity.")
        facts = tuple(self.inspect(session_id, row["input_id"], scope=scope) for row in rows)
        if any(
            fact is None or fact.input.record.state not in ACTIVE_INPUT_STATES for fact in facts
        ):
            raise PendingInputConflict("Managed queue active projection is inconsistent.")
        return tuple(
            sorted(facts, key=lambda fact: (fact.input.record.position, fact.input.record.input_id))
        )

    def control(self, session_id, *, scope):
        self._require(scope)
        owner = self._owner(session_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_input_controls WHERE session_id = ?", (session_id,)
        ).fetchone()
        _first, event = self._history(CONTROL_EVENT, "session_id", session_id)
        if row is None and event is None:
            return PendingInputControl(session_id)
        if row is None or event is None:
            raise PendingInputConflict("Managed queue control projection needs repair.")
        value = PendingInputControl(
            session_id,
            row["revision"],
            bool(row["paused"]),
            row["reviewed_turn_id"],
            event.id,
            event.sequence,
        )
        if (
            event.source != INPUT_SOURCE
            or event.actor_id != owner.principal_id
            or type(event.payload.get("paused")) is not bool
            or type(event.payload.get("revision")) is not int
            or (event.id != row["latest_event_id"] or dict(event.payload) != value.payload())
        ):
            raise PendingInputConflict("Managed queue controls contradict canonical history.")
        if value.reviewed_turn_id is not None:
            self._require_reviewed_turn(
                session_id, value.reviewed_turn_id, owner, before_sequence=event.sequence
            )
        return value

    def _project(self, record, event_id, *, create=False):
        if create:
            columns = (*FIELDS, "latest_event_id")
            self._connection.execute(
                f"INSERT INTO conversation_pending_inputs ({', '.join(columns)}) "
                f"VALUES ({', '.join('?' for _ in columns)})",
                (*record.payload().values(), event_id),
            )
        else:
            self._connection.execute(
                "UPDATE conversation_pending_inputs SET "
                + ", ".join(f"{key} = ?" for key in FIELDS)
                + ", latest_event_id = ? WHERE input_id = ?",
                (*record.payload().values(), event_id, record.input_id),
            )

    def create(self, record, capture, *, command, scope):
        self._require(scope)
        require_initial_input(record, capture)
        require_managed_input_content(record, command)
        if self._content is None:
            raise PendingInputConflict("Managed input content custody is unavailable.")
        current = self.get(record.session_id, record.input_id, scope=scope)
        if current is not None:
            previous_capture = self.get_capture(record.session_id, record.input_id, scope=scope)
            if (
                current.record.request_digest != record.request_digest
                or previous_capture.payload() != capture.payload()
            ):
                raise PendingInputConflict("Managed queue enqueue identity conflicts.")
            return current
        if len(self.list_active(record.session_id, scope=scope)) >= MAX_PENDING_INPUTS:
            raise PendingInputConflict("Managed queue is full.")
        if self._owner(record.session_id) != capture.authority_scope.principal_scope:
            raise PendingInputConflict("Managed queue origin does not own the conversation.")
        node = self._nodes.get_node(capture.node_id, scope=scope)
        if (
            node is None
            or node.state != "active"
            or node.authority_scope != capture.authority_scope
            or (node.enrollment_event_id != capture.enrollment_event_id)
        ):
            raise PendingInputConflict("Managed queue enrolled origin is unavailable.")
        actor = capture.authority_scope.principal_scope.principal_id
        with self._atomic():
            event = self._events.append(
                event_type=INPUT_EVENT,
                actor_id=actor,
                source=INPUT_SOURCE,
                payload=record.payload(),
            )
            self._branes.create_brane(
                brane_id=record.input_id, brane_type=INPUT_BRANE, source_event_id=event.id
            )
            self._content.publish(brane_id=record.input_id, command=command, scope=scope)
            self._create_relation(record.input_id, "conversation", record.session_id, event.id)
            self._create_relation(
                record.input_id, "content:1", record.command_object_id, event.id, object_target=True
            )
            self._project(record, event.id, create=True)
            origin_event = self._events.append(
                event_type=CAPTURE_EVENT,
                actor_id=actor,
                source=INPUT_SOURCE,
                payload=capture.payload(),
            )
            columns = (*capture.payload(), "source_event_id")
            self._connection.execute(
                f"INSERT INTO managed_pending_input_origins ({', '.join(columns)}) "
                f"VALUES ({', '.join('?' for _ in columns)})",
                (*capture.payload().values(), origin_event.id),
            )
            self._create_relation(record.input_id, "origin", capture.node_id, origin_event.id)
            return self.get(record.session_id, record.input_id, scope=scope)

    def update(self, record, *, previous, scope):
        self._require(scope)
        if (
            type(previous) is not PendingInputFact
            or self.get(record.session_id, record.input_id, scope=scope) != previous
        ):
            raise PendingInputConflict("Managed queue input changed. Refresh before editing.")
        require_input_change(record, previous.record)
        capture = self.get_capture(record.session_id, record.input_id, scope=scope)
        with self._atomic():
            event = self._events.append(
                event_type=INPUT_EVENT,
                actor_id=capture.authority_scope.principal_scope.principal_id,
                source=INPUT_SOURCE,
                payload=record.payload(),
            )
            if record.command_object_id != previous.record.command_object_id:
                self._create_relation(
                    record.input_id,
                    "content:" + str(record.revision),
                    record.command_object_id,
                    event.id,
                    object_target=True,
                )
            if record.turn_id != previous.record.turn_id:
                self._create_relation(record.input_id, "turn", record.turn_id, event.id)
            self._project(record, event.id)
            return self.get(record.session_id, record.input_id, scope=scope)

    def _require_reviewed_turn(self, session_id, turn_id, owner, *, before_sequence=None):
        suffix = "AND sequence < ? " if before_sequence is not None else ""
        cutoff = (before_sequence,) if before_sequence is not None else ()
        accepted = self._connection.execute(
            "SELECT * FROM events WHERE event_type = 'kernel.conversation.turn.accepted' "
            "AND json_extract(payload_json, '$.conversation_id') = ? "
            + suffix
            + "ORDER BY sequence DESC LIMIT 1",
            (session_id, *cutoff),
        ).fetchone()
        last = self._connection.execute(
            "SELECT * FROM events WHERE event_type LIKE 'kernel.conversation.turn.%' "
            "AND json_extract(payload_json, '$.turn_id') = ? "
            + suffix
            + "ORDER BY sequence DESC LIMIT 1",
            (turn_id, *cutoff),
        ).fetchone()
        row = self._connection.execute(
            "SELECT * FROM conversation_agent_turns WHERE turn_id = ?",
            (turn_id,),
        ).fetchone()
        if row is None or accepted is None or last is None:
            raise PendingInputConflict("Queue reviewed turn is unavailable.")
        first, latest = event_from_row(accepted), event_from_row(last)
        provider = first.payload.get("agent_provider_plugin_id")
        terminal_actor = (
            provider if row["state"] in {"failed", "outcome_unknown"} else owner.principal_id
        )
        if (
            row["conversation_id"] != session_id
            or row["state"] not in {"failed", "cancelled", "outcome_unknown"}
            or first.source != "kernel.conversation.runtime"
            or latest.source != "kernel.conversation.runtime"
            or first.actor_id != owner.principal_id
            or type(provider) is not str
            or not provider
            or row["agent_provider_plugin_id"] != provider
            or latest.actor_id != terminal_actor
            or first.payload.get("turn_id") != turn_id
            or latest.payload.get("turn_id") != turn_id
            or latest.payload.get("conversation_id") != session_id
            or first.id != row["accepted_event_id"]
            or first.sequence != row["accepted_event_sequence"]
            or latest.id != row["latest_event_id"]
            or latest.sequence != row["latest_event_sequence"]
            or latest.event_type != "kernel.conversation.turn." + row["state"]
            or latest.payload.get("previous_revision") != row["revision"] - 1
        ):
            raise PendingInputConflict("Queue reviewed turn contradicts canonical history.")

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
        self._require(scope)
        previous = self.control(session_id, scope=scope)
        if (
            type(expected_revision) is not int
            or previous.revision != expected_revision
            or type(paused) is not bool
        ):
            raise PendingInputConflict("Managed queue controls changed. Refresh before editing.")
        owner = self._owner(session_id)
        if owner != principal_scope:
            raise PendingInputConflict("Managed queue control ownership differs.")
        if reviewed_turn_id is not None:
            self._require_reviewed_turn(session_id, reviewed_turn_id, owner)
        payload = dict(
            session_id=session_id,
            revision=expected_revision + 1,
            paused=paused,
            reviewed_turn_id=reviewed_turn_id,
        )
        with self._atomic():
            event = self._events.append(
                event_type=CONTROL_EVENT,
                actor_id=owner.principal_id,
                source=INPUT_SOURCE,
                payload=payload,
            )
            self._connection.execute(
                "INSERT INTO conversation_input_controls "
                "(session_id, revision, paused, reviewed_turn_id, latest_event_id) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET revision=excluded.revision, "
                "paused=excluded.paused, reviewed_turn_id=excluded.reviewed_turn_id, "
                "latest_event_id=excluded.latest_event_id",
                (session_id, payload["revision"], int(paused), reviewed_turn_id, event.id),
            )
            return self.control(session_id, scope=scope)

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
        self._require(scope)
        if type(expected_revision) is not int or type(expected_control_revision) is not int:
            raise PendingInputConflict("Managed queue head revision is invalid.")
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
        active = self.list_active(session_id, scope=scope)
        if (
            control.paused
            or control.revision != expected_control_revision
            or not active
            or any(fact.record.state != "pending" for fact in active)
        ):
            raise PendingInputConflict("Managed queue cannot promote a new input.")
        first = active[0]
        if first.record.input_id != input_id or first.record.revision != expected_revision:
            raise PendingInputConflict("Managed queue head changed.")
        capture = self.get_capture(session_id, input_id, scope=scope)
        if capture.node_id != node_id or capture.enrollment_event_id != enrollment_event_id:
            raise PendingInputConflict("Managed queue head belongs to another enrolled origin.")
        return PendingInputHead(first, control, capture, scope)
