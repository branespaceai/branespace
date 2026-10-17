"""Local queue facts on one selected SQLite snapshot or caller-owned writer."""

import json
from contextlib import closing, contextmanager
from copy import copy
from functools import wraps
from itertools import chain, groupby
from threading import get_ident
from uuid import UUID, uuid5

from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    RoutingAttemptConflict,
    require_routing_attempt_facts,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CAPTURE_EVENT,
    CONTROL_EVENT,
)
from branespace.kernel.domain.agents.sessions.metadata import require_conversation_metadata
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInput,
    PendingInputConflict,
    require_pending_input_content,
    require_personal_input_change,
    require_personal_input_facts,
)
from branespace.kernel.domain.agents.sessions.personal_turns import require_local_scope
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.values.primitives import require_digest
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.runtime.direct_intake import (
    require_personal_pending_intake_available,
)

_FIELDS = tuple(PendingInput.__dataclass_fields__)
_PROFILES = tuple(
    dict.fromkeys(
        (
            *AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
            *AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
        )
    )
)


def _native_operation(method):
    """Reuse immutable custody only inside one native call; never across calls."""

    @wraps(method)
    def invoke(self, *args, **kwargs):
        outer = self._operation_admission
        if outer is None:
            current = self._require()
            self._operation_admission = (current, set(), {})
        try:
            self._require()
            return method(self, *args, **kwargs)
        finally:
            if outer is None:
                self._operation_admission = None

    return invoke


class SQLitePersonalPendingInputStore:
    def __init__(
        self,
        connection,
        transactions,
        *,
        personal_turns,
        conversations,
        identities,
        ownership,
        history,
        events,
        branes,
        relations,
        intake,
        deletions,
        managed_inputs,
        content,
        models,
        require_readable,
        expected_history=None,
    ):
        self._connection, self._transactions = connection, transactions
        self._personal_turns, self._conversations = personal_turns, conversations
        self._identities, self._ownership, self._history = identities, ownership, history
        self._events, self._branes, self._relations = events, branes, relations
        self._intake, self._deletions, self._managed = intake, deletions, managed_inputs
        from branespace.data_layer.sqlite.agents.pending_inputs.commands import (
            PersonalCommandContentStore,
        )
        from branespace.data_layer.sqlite.agents.pending_inputs.steering import (
            SQLiteSteeringInputContentStore,
        )

        self._commands = PersonalCommandContentStore(
            connection,
            transactions,
            content=content,
            models=models,
            require_readable=require_readable,
        )
        self._content = content
        self._steering = SQLiteSteeringInputContentStore(
            connection, transactions, content=content, require_readable=require_readable
        )
        self._expected_history = expected_history
        self._principal_scope = self._scope = None
        self._operation_admission = None
        self._readonly = self._reader_active = False
        self._reader_thread = None

    @contextmanager
    def reader(self, principal_scope):
        bound = copy(self)
        bound._principal_scope, bound._scope = principal_scope, None
        bound._readonly = bound._reader_active = True
        bound._reader_thread = get_ident()
        try:
            bound._require()
            yield bound
        finally:
            bound._reader_active = False

    def bound(self, principal_scope, scope):
        bound = copy(self)
        bound._principal_scope, bound._scope = principal_scope, scope
        bound._readonly = False
        bound._require()
        return bound

    def _require(self):
        if self._readonly:
            if (
                not self._reader_active
                or self._reader_thread != get_ident()
                or not self._connection.in_transaction
            ):
                raise TransactionScopeError("Personal queue reader requires its active snapshot.")
        else:
            self._transactions.require_active_for_connection(
                self._scope, connection=self._connection
            )
        for participant in (
            self._personal_turns,
            self._conversations,
            self._identities,
            self._ownership,
            self._history,
            self._events,
            self._branes,
            self._relations,
            self._intake,
            self._deletions,
            self._managed,
            self._content,
            self._steering,
            self._commands,
        ):
            if (
                participant._connection is not self._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError(
                    "Personal queue participant belongs to another session."
                )
        if self._operation_admission is not None:
            return self._operation_admission[0]
        require_local_scope(self._identities.read(), self._principal_scope)
        current = self._history.require_current(self._expected_history, scope=self._scope)
        if current.history_id != current.identity.history_id:
            raise PendingInputConflict("Personal queue requires initial Core history.")
        return current

    def _owner(self, session_id):
        self._require()
        validate_uuid("session_id", session_id)
        if self._operation_admission is not None and session_id in self._operation_admission[1]:
            return
        self._ownership.require_private_scope(self._principal_scope)
        if self._ownership.get_owned(session_id, self._principal_scope) is None:
            raise PendingInputConflict("Personal conversation is unavailable.")
        if self._operation_admission is not None:
            self._operation_admission[1].add(session_id)

    def _deleted(self, session_id, principal_scope=None):
        self._require()
        principal_scope = self._principal_scope if principal_scope is None else principal_scope
        key = (session_id, principal_scope)
        cache = {} if self._operation_admission is None else self._operation_admission[2]
        if key in cache:
            return cache[key]
        deletion = self._deletions.get_owned(session_id, principal_scope)
        if deletion is None:
            cache[key] = False
            return False
        event = self._events.get_event(deletion.deletion_event_id)
        _, latest = self._history_pair(INPUT_EVENT, "session_id", session_id)
        row = self._connection.execute(
            "SELECT input_id FROM conversation_pending_inputs WHERE session_id = ? LIMIT 1",
            (session_id,),
        ).fetchone()
        if (
            row is not None
            or self._branes.get_brane(session_id) is not None
            or (latest is not None and latest.sequence >= event.sequence)
        ):
            raise PendingInputConflict("Deleted personal queue graph cannot reappear.")
        cache[key] = True
        return True

    @contextmanager
    def _atomic(self):
        self._require_writer()
        self._connection.execute("SAVEPOINT personal_pending_input")
        try:
            yield
        except BaseException:
            self._connection.execute("ROLLBACK TO personal_pending_input")
            self._connection.execute("RELEASE personal_pending_input")
            raise
        else:
            self._connection.execute("RELEASE personal_pending_input")

    def _require_writer(self):
        if self._readonly:
            raise TransactionScopeError("Personal queue reader grants no write authority.")
        self._transactions.require_active_for_connection(self._scope, connection=self._connection)

    def _history_pair(self, event_type, key, identity):
        if key not in {"input_id", "session_id"}:
            raise PendingInputConflict("Invalid personal queue lookup.")
        query = f"SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.{key}') = ?"
        first = self._connection.execute(
            query + " ORDER BY sequence LIMIT 1", (event_type, identity)
        ).fetchone()
        last = self._connection.execute(
            query + " ORDER BY sequence DESC LIMIT 1", (event_type, identity)
        ).fetchone()
        return tuple(None if row is None else event_from_row(row) for row in (first, last))

    def _no_capture(self, input_id):
        capture = self._connection.execute(
            "SELECT input_id FROM managed_pending_input_origins WHERE input_id = ?", (input_id,)
        ).fetchone()
        first, _ = self._history_pair(CAPTURE_EVENT, "input_id", input_id)
        if capture is not None or first is not None:
            raise PendingInputConflict("Managed intent is outside personal queue authority.")

    def _relation_fields(self, identity, role, target, event_id, *, routing=False):
        object_target = role.startswith("content:")
        actual_role = "content" if object_target else role
        prefix = "routing_attempt" if routing else "pending_input"
        return dict(
            relation_id=str(uuid5(UUID(identity), role)),
            relation_type="core.conversation." + prefix + "." + actual_role,
            source_event_id=event_id,
            participants=(
                RelationParticipant(
                    "routing_attempt" if routing else "input", RelationTargetType.BRANE, identity, 1
                ),
                RelationParticipant(
                    actual_role,
                    RelationTargetType.OBJECT if object_target else RelationTargetType.BRANE,
                    target,
                    2,
                ),
            ),
        )

    def _require_relation(self, *args, **kwargs):
        expected = self._relation_fields(*args, **kwargs)
        relation = self._relations.get_relation(expected.pop("relation_id"))
        if relation is None or any(
            getattr(relation, key) != value for key, value in expected.items()
        ):
            raise PendingInputConflict("Personal input relation is unavailable.")

    def _create_relation(self, *args, **kwargs):
        self._relations.create_relation(**self._relation_fields(*args, **kwargs))

    @_native_operation
    def get(self, input_id):
        self._require()
        validate_uuid("input_id", input_id)
        self._no_capture(input_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_pending_inputs WHERE input_id = ?", (input_id,)
        ).fetchone()
        first, latest = self._history_pair(INPUT_EVENT, "input_id", input_id)
        brane = self._branes.get_brane(input_id)
        if row is None and first is None and latest is None and brane is None:
            return None
        if first is not None and self._deleted(first.payload.get("session_id")):
            return None
        if row is None or first is None or latest is None:
            raise PendingInputConflict("Personal input projection is unavailable.")
        self._owner(first.payload.get("session_id"))
        record = PendingInput(**{field: row[field] for field in _FIELDS})
        first, latest = self._require_input_facts(record)
        if (
            row["latest_event_id"] != latest.id
            or brane is None
            or (brane.brane_type != INPUT_BRANE or brane.source_event_id != first.id)
        ):
            raise PendingInputConflict("Personal input graph differs from canonical facts.")
        self._history.require_fact_history(
            self._require().history_id,
            first.sequence,
            last_sequence=latest.sequence,
            scope=self._scope,
        )
        self._require_relation(input_id, "conversation", record.session_id, first.id)
        for key, value, role in (
            ("command_object_id", record.command_object_id, "content"),
            ("turn_id", record.turn_id, "turn"),
        ):
            if value is None:
                continue
            source_row = self._connection.execute(
                "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.input_id') = ? "
                f"AND json_extract(payload_json, '$.{key}') = ? ORDER BY sequence LIMIT 1",
                (INPUT_EVENT, input_id, value),
            ).fetchone()
            source = None if source_row is None else event_from_row(source_row)
            if (
                source is None
                or source.source != INPUT_SOURCE
                or source.actor_id != "local.node.operator"
                or (
                    source.sequence > latest.sequence
                    or source.payload.get("session_id") != record.session_id
                )
            ):
                raise PendingInputConflict("Personal input content provenance is unavailable.")
            source_record = PendingInput(**dict(source.payload))
            if role == "turn" and source_record.state not in {"running", "applied"}:
                raise PendingInputConflict("Personal input turn provenance is unavailable.")
            relation_role = "content:" + str(source_record.revision) if role == "content" else role
            self._require_relation(input_id, relation_role, value, source.id)
            if role == "turn":
                turn = self.get_turn(value)
                if turn is None or turn.conversation_id != record.session_id:
                    raise PendingInputConflict(
                        "Personal input turn belongs to another conversation."
                    )
        return record

    def _require_input_facts(self, record):
        query = (
            "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.input_id') = ? "
            "ORDER BY sequence"
        )
        with closing(self._connection.execute(query, (INPUT_EVENT, record.input_id))) as cursor:
            return require_personal_input_facts(
                record, (event_from_row(row) for row in _rows(cursor))
            )

    def _input_ids(self, session_id, active):
        yield from _candidate_inputs(self._connection, session_id=session_id, active=active)

    @_native_operation
    def list(self, session_id, *, active=True):
        if self._deleted(session_id):
            return ()
        self._owner(session_id)
        if type(active) is not bool:
            raise PendingInputConflict("Invalid personal input inventory.")
        records = []
        for input_id in self._input_ids(session_id, active):
            record = self.get(input_id)
            if (
                record is None
                or record.session_id != session_id
                or (active and record.state not in ACTIVE_INPUT_STATES)
            ):
                raise PendingInputConflict("Personal input inventory contradicts canonical facts.")
            records.append(record)
            if active and len(records) > MAX_PENDING_INPUTS:
                raise PendingInputConflict("Personal queue exceeds its active input bound.")
        return tuple(sorted(records, key=lambda record: (record.position, record.input_id)))

    @_native_operation
    def sessions(self):
        self._require()
        selected = set()
        for input_id in _candidate_inputs(self._connection):
            validate_uuid("input_id", input_id)
            first, _ = self._history_pair(INPUT_EVENT, "input_id", input_id)
            if first is None:
                raise PendingInputConflict("Personal recovery input provenance is unavailable.")
            session_id = first.payload.get("session_id")
            owner = self._recovery_owner(session_id)
            if self._deleted(session_id, owner):
                continue
            self._ownership.require_private_scope(owner)
            if self._ownership.get_owned(session_id, owner) is None:
                raise PendingInputConflict("Recovery ownership projection is unavailable.")
            if owner != self._principal_scope:
                continue
            capture = self._managed.get_capture(session_id, input_id, scope=self._scope)
            if capture is None:
                record = self.get(input_id)
                if record is None or record.state not in ACTIVE_INPUT_STATES:
                    raise PendingInputConflict("Personal recovery inventory is incomplete.")
                selected.add(session_id)
        return tuple(sorted(selected))

    def _recovery_owner(self, session_id):
        """Classify canonical custody before consulting its mutable owner index."""
        validate_uuid("session_id", session_id)
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, "
            "'$.relation_type') = ? AND EXISTS (SELECT 1 FROM json_each(events.payload_json, "
            "'$.participants') WHERE json_extract(value, '$.role') = 'resource' AND "
            "json_extract(value, '$.target_id') = ?) ORDER BY sequence LIMIT 2",
            (RELATION_CREATED_EVENT_TYPE, RESOURCE_OWNERSHIP_RELATION_TYPE, session_id),
        ).fetchall()
        if len(rows) != 1:
            raise PendingInputConflict("Recovery owner provenance is unavailable.")
        event = event_from_row(rows[0])
        try:
            participants = event.payload["participants"]
            owner = PrincipalScope(participants[1]["target_id"], participants[2]["target_id"])
            expected = dict(
                relation_id=validate_uuid("relation_id", event.payload["relation_id"]),
                relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
                weight=1.0,
                schema_version=1,
                participants=[
                    dict(role=role, target_type="brane", target_id=target, position=index)
                    for index, (role, target) in enumerate(
                        (
                            ("resource", session_id),
                            ("owner", owner.principal_id),
                            ("space", owner.private_space_id),
                        ),
                        1,
                    )
                ],
            )
            if event.source != RELATION_EVENT_SOURCE or event.payload != freeze_json_like(expected):
                raise ValueError
        except KeyError, IndexError, TypeError, ValueError:
            raise PendingInputConflict("Recovery owner facts are invalid.") from None
        return owner

    def _control(self, session_id):
        self._owner(session_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_input_controls WHERE session_id = ?", (session_id,)
        ).fetchone()
        first, latest = self._history_pair(CONTROL_EVENT, "session_id", session_id)
        if row is None and latest is None:
            return dict(session_id=session_id, revision=0, paused=False, reviewed_turn_id=None), 0
        if row is None or latest is None:
            raise PendingInputConflict("Personal control projection is unavailable.")
        value = {key: row[key] for key in ("session_id", "revision", "paused", "reviewed_turn_id")}
        value["paused"] = bool(value["paused"])
        history_id = self._require().history_id
        canonical = dict(latest.payload)
        fact_history = canonical.pop("history_id", history_id)
        self._history.require_fact_history(
            history_id, first.sequence, last_sequence=latest.sequence, scope=self._scope
        )
        if (
            fact_history != history_id
            or first.payload.get("history_id", history_id) != history_id
            or first.source != INPUT_SOURCE
            or first.actor_id != "local.node.operator"
            or latest.source != INPUT_SOURCE
            or latest.actor_id != "local.node.operator"
            or latest.id != row["latest_event_id"]
            or canonical != value
            or type(latest.payload.get("paused")) is not bool
            or type(latest.payload.get("revision")) is not int
            or latest.payload["revision"] < 1
            or first.payload.get("revision") != 1
        ):
            raise PendingInputConflict("Personal controls contradict canonical facts.")
        if value["reviewed_turn_id"] is not None:
            turn = self.get_turn(value["reviewed_turn_id"])
            if (
                turn is None
                or turn.conversation_id != session_id
                or turn.accepted_event_sequence >= latest.sequence
            ):
                raise PendingInputConflict("Personal control turn is unavailable.")
        return value, latest.sequence

    @_native_operation
    def control(self, session_id):
        return self._control(session_id)[0]

    @_native_operation
    def set_control(self, session_id, *, expected_revision, paused, reviewed_turn_id=None):
        previous = self.control(session_id)
        if (
            type(expected_revision) is not int
            or expected_revision != previous["revision"]
            or type(paused) is not bool
        ):
            raise PendingInputConflict("Personal controls changed. Refresh before editing.")
        if reviewed_turn_id is not None:
            turn = self.get_turn(reviewed_turn_id)
            if turn is None or turn.conversation_id != session_id:
                raise PendingInputConflict("Reviewed turn is outside this conversation.")
        value = dict(
            session_id=session_id,
            revision=expected_revision + 1,
            paused=paused,
            reviewed_turn_id=reviewed_turn_id,
        )
        with self._atomic():
            event = self._events.append(
                event_type=CONTROL_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload={**value, "history_id": self._require().history_id},
            )
            self._connection.execute(
                "INSERT INTO conversation_input_controls (session_id,revision,paused,reviewed_turn_id,latest_event_id) "
                "VALUES (?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET revision=excluded.revision, "
                "paused=excluded.paused, reviewed_turn_id=excluded.reviewed_turn_id, "
                "latest_event_id=excluded.latest_event_id",
                (session_id, value["revision"], int(paused), reviewed_turn_id, event.id),
            )
            return self.control(session_id)

    @_native_operation
    def rebuild_commands(self, input_id):
        record = self.get(input_id)
        if record is None or record.mode != "queue":
            raise PendingInputConflict("Captured execution input is unavailable.")
        with self._atomic():
            self._commands.rebuild(brane_id=input_id, scope=self._scope)

    @_native_operation
    def command(self, record):
        from branespace.kernel.domain.substrate.objects import ObjectId

        if record.mode != "queue" or self.get(record.input_id) != record:
            raise PendingInputConflict("Captured execution input is unavailable.")
        return self._commands.read(
            brane_id=record.input_id, object_id=ObjectId(record.command_object_id)
        )

    @_native_operation
    def steering_command(self, record):
        from branespace.kernel.domain.substrate.objects import ObjectId

        if record.mode != "steer" or self.get(record.input_id) != record:
            raise PendingInputConflict("Captured steering input is unavailable.")
        return self._steering.read(
            brane_id=record.input_id, object_id=ObjectId(record.command_object_id)
        )

    @_native_operation
    def put(self, record, *, previous=None, content=None):
        self._owner(record.session_id)
        require_personal_input_change(record, previous)
        require_pending_input_content(record, previous, content)
        if self.get(record.input_id) != previous:
            raise PendingInputConflict("Personal input changed. Refresh before editing.")
        if previous is None and len(self.list(record.session_id)) >= MAX_PENDING_INPUTS:
            raise PendingInputConflict("Personal queue is full.")
        if record.target_turn_id is not None:
            target = self.get_turn(record.target_turn_id)
            if target is None or target.conversation_id != record.session_id:
                raise PendingInputConflict("Steering target belongs to another conversation.")
        with self._atomic():
            event = self._events.append(
                event_type=INPUT_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload=record.payload(),
            )
            if previous is None:
                self._branes.create_brane(
                    brane_id=record.input_id, brane_type=INPUT_BRANE, source_event_id=event.id
                )
                self._create_relation(record.input_id, "conversation", record.session_id, event.id)
            if content is not None:
                if record.mode == "steer":
                    self._steering.publish(brane_id=record.input_id, raw=content, scope=self._scope)
                else:
                    self._commands.publish(brane_id=record.input_id, raw=content, scope=self._scope)
            if previous is None or record.command_object_id != previous.command_object_id:
                self._create_relation(
                    record.input_id,
                    "content:" + str(record.revision),
                    record.command_object_id,
                    event.id,
                )
            if record.turn_id is not None and (
                previous is None or record.turn_id != previous.turn_id
            ):
                self._create_relation(record.input_id, "turn", record.turn_id, event.id)
            if previous is None:
                columns = (*_FIELDS, "latest_event_id")
                self._connection.execute(
                    f"INSERT INTO conversation_pending_inputs ({','.join(columns)}) "
                    f"VALUES ({','.join('?' for _ in columns)})",
                    (*record.payload().values(), event.id),
                )
            else:
                self._connection.execute(
                    "UPDATE conversation_pending_inputs SET "
                    + ",".join(key + " = ?" for key in _FIELDS)
                    + ", latest_event_id = ? WHERE input_id = ?",
                    (*record.payload().values(), event.id, record.input_id),
                )
            return self.get(record.input_id)

    @_native_operation
    def advance(self, record, *, content=None, **changes):
        return self.put(record.advance(**changes), previous=record, content=content)

    def _turn_args(self):
        return dict(
            principal_scope=self._principal_scope, allowed_profiles=_PROFILES, scope=self._scope
        )

    @_native_operation
    def get_turn(self, turn_id):
        self._require()
        return self._personal_turns.get(turn_id, **self._turn_args())

    @_native_operation
    def latest_turn(self, session_id):
        self._owner(session_id)
        session = self._conversations.get_private_session(session_id, self._principal_scope)
        if session is None:
            raise PendingInputConflict("Personal conversation is unavailable.")
        require_conversation_metadata(
            session,
            creation=self._events.get_event(session.source_event_id),
            latest_field_events=self._conversations.latest_metadata_events(session_id),
        )
        if session.archived:
            raise PendingInputConflict("Personal conversation is archived.")
        active = self._personal_turns.active_for_conversation(session_id, **self._turn_args())
        if (None if active is None else active.turn_id) != session.active_turn_id:
            raise PendingInputConflict("Personal conversation activity projection differs.")
        latest_row = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, "
            "'$.conversation_id') = ? ORDER BY sequence DESC LIMIT 1",
            ("kernel.conversation.turn.accepted", session_id),
        ).fetchone()
        latest_id = (
            None if latest_row is None else event_from_row(latest_row).payload.get("turn_id")
        )
        if latest_id != session.latest_turn_id:
            raise PendingInputConflict("Personal conversation lost its canonical latest turn.")
        if session.latest_turn_id is not None:
            latest = self.get_turn(session.latest_turn_id)
            if (
                latest is None
                or latest.conversation_id != session_id
                or latest.state != session.latest_turn_state
            ):
                raise PendingInputConflict("Personal conversation latest turn differs.")
        return session

    @_native_operation
    def require_claim(self, record):
        self._owner(record.session_id)
        current = self.get(record.input_id)
        if current != record or record.state != "dispatching" or record.mode != "queue":
            raise PendingInputConflict("Personal queue claim changed.")
        if self.latest_turn(record.session_id).active_turn_id is not None:
            raise PendingInputConflict("Personal conversation has an active turn.")
        events, rows = self._intake._facts(record.session_id)
        require_personal_pending_intake_available(
            record=record,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
        )
        return current

    @_native_operation
    def turn_for_run(self, run_id):
        self._require()
        validate_uuid("run_id", run_id)
        rows = self._connection.execute(
            "SELECT DISTINCT turn_id FROM conversation_agent_turns WHERE run_id = ? UNION "
            "SELECT json_extract(payload_json, '$.turn_id') FROM events WHERE event_type LIKE "
            "'kernel.conversation.turn.%' "
            "AND json_extract(payload_json, '$.run_id') = ?",
            (run_id, run_id),
        ).fetchall()
        if len(rows) > 1:
            raise PendingInputConflict("Run has conflicting personal turns.")
        turn = None if not rows else self.get_turn(rows[0]["turn_id"])
        if rows and (turn is None or turn.run_id != run_id):
            raise PendingInputConflict("Run turn projection is unavailable.")
        return turn

    @_native_operation
    def steering_count(self, turn_id):
        turn = self.get_turn(turn_id)
        if turn is None:
            raise PendingInputConflict("Steering turn is unavailable.")
        return sum(
            record.mode == "steer" and record.target_turn_id == turn_id
            for record in self.list(turn.conversation_id, active=False)
        )

    @_native_operation
    def record_model_context(self, *, turn_id, run_id, invocation_id, input_ids):
        self._require_writer()
        self._require()
        turn = self.get_turn(turn_id)
        validate_uuid("invocation_id", invocation_id)
        if (
            turn is None
            or turn.run_id != run_id
            or turn.state != "running"
            or not 1 <= len(input_ids) <= MAX_PENDING_INPUTS
            or len(set(input_ids)) != len(input_ids)
        ):
            raise PendingInputConflict("Personal model update provenance is unavailable.")
        for input_id in input_ids:
            record = self.get(input_id)
            if (
                record is None
                or record.mode != "steer"
                or record.target_turn_id != turn_id
                or record.turn_id != turn_id
                or record.state != "applied"
            ):
                raise PendingInputConflict(
                    "Personal model update is not an applied exact-turn input."
                )
        self._events.append(
            event_type="kernel.conversation_inputs.model_context.selected",
            source=INPUT_SOURCE,
            actor_id="local.node.operator",
            payload=dict(
                turn_id=turn_id,
                run_id=run_id,
                invocation_id=invocation_id,
                input_ids=list(input_ids),
            ),
        )

    def _routing(self, attempt_id):
        self._require()
        validate_uuid("attempt_id", attempt_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_routing_attempts WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, "
            "'$.attempt_id') = ? ORDER BY sequence LIMIT 13",
            (ROUTING_ATTEMPT_EVENT, attempt_id),
        ).fetchall()
        if row is None and not rows:
            return None
        if row is None or not 1 <= len(rows) <= 12:
            raise PendingInputConflict("Personal route projection is unavailable.")
        events = tuple(event_from_row(item) for item in rows)
        current = _route_facts(events)
        self._owner(current.session_id)
        brane = self._branes.get_brane(attempt_id)
        self._route_projection(row, current, events[-1].id)
        if (
            brane is None
            or brane.brane_type != ROUTING_ATTEMPT_BRANE
            or brane.source_event_id != events[0].id
            or current.attempt_id != attempt_id
        ):
            raise PendingInputConflict("Personal route contradicts canonical facts.")
        self._require_relation(
            attempt_id, "conversation", current.session_id, events[0].id, routing=True
        )
        if current.turn_id is not None:
            self._require_relation(attempt_id, "turn", current.turn_id, events[-1].id, routing=True)
        return current, events[-1].sequence

    def _route_projection(self, row, current, event_id):
        if row is None or row["attempt_id"] is None:
            raise PendingInputConflict("Personal route projection is unavailable.")
        normalized = dict(row)
        normalized["payload_json"] = json.loads(normalized["payload_json"])
        expected = dict(
            attempt_id=current.attempt_id,
            conversation_id=current.session_id,
            request_key_digest=current.request_key_digest,
            state=current.state,
            revision=current.revision,
            turn_id=current.turn_id,
            latest_event_id=event_id,
            payload_json=current.payload(),
        )
        if normalized != expected:
            raise PendingInputConflict("Personal route contradicts canonical facts.")

    def _active_routes(self, session_id):
        # Fold the existing bounded routing lifecycle before excluding a
        # terminal receipt; native SQL selects facts without duplicating it.
        fields = (
            "attempt_id",
            "conversation_id",
            "request_key_digest",
            "state",
            "revision",
            "turn_id",
            "latest_event_id",
            "payload_json",
        )
        # Materialize each decoded identity once. Re-evaluating JSON identity
        # for every joined receipt made retained-history polling quadratic.
        query = (
            "WITH facts AS MATERIALIZED (SELECT events.*, json_extract(payload_json, "
            "'$.attempt_id') AS candidate_attempt_id "
            "FROM events WHERE event_type = ?), candidates AS ("
            "SELECT candidate_attempt_id AS attempt_id FROM facts WHERE json_extract(payload_json, '$.session_id') = ? "
            "UNION SELECT attempt_id FROM conversation_routing_attempts WHERE conversation_id = ?) "
            "SELECT c.attempt_id AS candidate_id, e.*, "
            + ", ".join("p." + field + " AS projected_" + field for field in fields)
            + " FROM candidates c LEFT JOIN facts e ON e.candidate_attempt_id = c.attempt_id "
            "LEFT JOIN conversation_routing_attempts p ON p.attempt_id = c.attempt_id "
            "ORDER BY c.attempt_id, e.sequence"
        )
        arguments = (ROUTING_ATTEMPT_EVENT, session_id, session_id)
        active = []
        with closing(self._connection.execute(query, arguments)) as cursor:
            for identity, grouped in groupby(_rows(cursor), key=lambda row: row["candidate_id"]):
                facts = []
                projection = None
                for row in grouped:
                    if row["id"] is None or len(facts) >= 12:
                        raise PendingInputConflict("Personal route lineage is unavailable.")
                    facts.append(event_from_row(row))
                    projection = {field: row["projected_" + field] for field in fields}
                current = _route_facts(facts)
                self._route_projection(projection, current, facts[-1].id)
                if current.attempt_id != identity or current.session_id != session_id:
                    raise PendingInputConflict("Personal route inventory is unavailable.")
                if current.state in {"reserved", "classifying", "selected", "dispatching"}:
                    active.append(self._routing(identity))
                    if len(active) > 1:
                        raise PendingInputConflict("Personal conversation has conflicting routes.")
        return active

    def _route_candidates(self, session_id, *, active):
        self._owner(session_id)
        if active:
            return self._active_routes(session_id)
        else:
            query = (
                "WITH canonical AS (SELECT json_extract(payload_json, '$.attempt_id') AS attempt_id FROM events "
                "WHERE event_type = ? AND json_extract(payload_json, '$.session_id') = ? "
                "ORDER BY sequence DESC LIMIT 1), projected AS ("
                "SELECT r.attempt_id FROM conversation_routing_attempts r LEFT JOIN events e "
                "ON e.id = r.latest_event_id WHERE r.conversation_id = ? "
                "ORDER BY COALESCE(e.sequence, 9223372036854775807) DESC LIMIT 1) "
                "SELECT attempt_id FROM canonical UNION SELECT attempt_id FROM projected"
            )
        values = []
        for row in self._connection.execute(
            query, (ROUTING_ATTEMPT_EVENT, session_id, session_id)
        ).fetchall():
            value = self._routing(row["attempt_id"])
            if value is None or value[0].session_id != session_id:
                raise PendingInputConflict("Personal route inventory is unavailable.")
            values.append(value)
        return values

    @_native_operation
    def active_route(self, session_id):
        values = self._route_candidates(session_id, active=True)
        if len(values) > 1 or any(
            record.state not in {"reserved", "classifying", "selected", "dispatching"}
            for record, _ in values
        ):
            raise PendingInputConflict("Personal conversation has conflicting routes.")
        return values[0][0] if values else None

    @_native_operation
    def route_by_request(self, digest):
        self._require()
        require_digest(digest)
        rows = self._connection.execute(
            "SELECT attempt_id FROM conversation_routing_attempts WHERE request_key_digest = ? UNION "
            "SELECT json_extract(payload_json, '$.attempt_id') FROM events WHERE event_type = ? "
            "AND json_extract(payload_json, '$.request_key_digest') = ? LIMIT 2",
            (digest, ROUTING_ATTEMPT_EVENT, digest),
        ).fetchall()
        if len(rows) > 1:
            raise PendingInputConflict("Personal route receipt is ambiguous.")
        result = None if not rows else self._routing(rows[0]["attempt_id"])
        if result is not None and result[0].request_key_digest != digest:
            raise PendingInputConflict("Personal route receipt differs.")
        return None if result is None else result[0]

    @_native_operation
    def routing_since_control(self, session_id):
        _, reviewed = self._control(session_id)
        newest = max(
            self._route_candidates(session_id, active=False),
            key=lambda value: value[1],
            default=None,
        )
        return None if newest is None or newest[1] <= reviewed else newest[0]


def _route_facts(events):
    try:
        return require_routing_attempt_facts(events)
    except TypeError, ValueError, RoutingAttemptConflict:
        raise PendingInputConflict("Personal route lineage is unavailable.") from None


def _rows(cursor):
    while batch := cursor.fetchmany(100):
        yield from batch


def _candidate_inputs(connection, *, session_id=None, active=True):
    # Terminal omission needs the same lifecycle proof as a direct read. Select
    # all canonical session memberships so a moved head cannot hide its origin.
    query = (
        "WITH facts AS MATERIALIZED (SELECT events.*, json_extract(payload_json, '$.input_id') AS candidate_input_id "
        "FROM events WHERE event_type = ?), candidates AS ("
        "SELECT candidate_input_id AS input_id FROM facts WHERE 1 = 1"
    )
    arguments = [INPUT_EVENT]
    if session_id is not None:
        query += " AND json_extract(payload_json, '$.session_id') = ?"
        arguments.append(session_id)
    query += " UNION SELECT input_id FROM conversation_pending_inputs"
    if session_id is not None:
        query += " WHERE session_id = ?"
        arguments.append(session_id)
    query += (
        ") SELECT c.input_id AS candidate_id, p.latest_event_id AS projected_event_id, "
        + ", ".join("p." + field + " AS projected_" + field for field in _FIELDS)
        + ", e.* FROM candidates c LEFT JOIN facts e ON e.candidate_input_id = c.input_id "
        "LEFT JOIN conversation_pending_inputs p ON p.input_id = c.input_id "
        "ORDER BY c.input_id, e.sequence"
    )
    with closing(connection.execute(query, arguments)) as cursor:
        for identity, grouped in groupby(_rows(cursor), key=lambda row: row["candidate_id"]):
            first = next(grouped)
            if (
                active
                and first["projected_state"] in {"completed", "removed"}
                and first["source"] == INPUT_SOURCE
                and first["actor_id"] == "local.node.operator"
            ):
                record = PendingInput(**{field: first["projected_" + field] for field in _FIELDS})

                events = (event_from_row(row) for row in chain((first,), grouped))
                _, latest = require_personal_input_facts(record, events)
                if (
                    first["projected_event_id"] != latest.id
                    or record.input_id != identity
                    or (session_id is not None and record.session_id != session_id)
                ):
                    raise PendingInputConflict("Personal input inventory is unavailable.")
                continue
            yield identity
