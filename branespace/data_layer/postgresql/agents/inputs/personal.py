"""Local queue facts on one selected PostgreSQL snapshot or caller-owned writer."""

import json
from contextlib import closing, contextmanager
from copy import copy
from functools import partial
from itertools import groupby
from threading import get_ident
from uuid import uuid4

from psycopg.pq import TransactionStatus

from branespace.data_layer.common.agent_custody.inputs import (
    handoff,
    personal_facts,
    personal_queue,
)
from branespace.data_layer.common.agent_custody.inputs.intake_candidates import (
    candidate_inputs as worker_candidates,
)
from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
    PersonalInputReadAdapter,
    PersonalInputReceiptReads,
    checked_route,
    next_control,
    read_scalar_input,
    route_receipt,
    validated_control,
)
from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
    native_operation as _native_operation,
)
from branespace.data_layer.common.agent_custody.inputs.recovery_lookup import (
    locator as recovery_locator,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.agents.conversations.metadata import (
    PostgreSQLConversationMetadataStore,
)
from branespace.data_layer.postgresql.agents.inputs.commands import capture_preserved_domains
from branespace.data_layer.postgresql.agents.inputs.personal_queries import _candidate_inputs, _rows
from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.events import _event as event_from_row
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLRelationStore
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_EVENT,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CAPTURE_EVENT,
    CONTROL_EVENT,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
    require_personal_input_facts,
)
from branespace.kernel.domain.agents.sessions.personal_turns import require_local_scope
from branespace.kernel.domain.agents.sessions.session_turns import (
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import RESOURCE_OWNERSHIP_RELATION_TYPE
from branespace.kernel.domain.substrate.branes import RELATION_CREATED_EVENT_TYPE
from branespace.kernel.domain.tools.agent.values.primitives import require_digest
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_FIELDS = tuple(PendingInput.__dataclass_fields__)


class PostgreSQLPersonalPendingInputStore(PersonalInputReceiptReads):
    # Register these shared operations in the concrete native reader inventory.
    _turn_args = PersonalInputReceiptReads._turn_args
    get_turn = PersonalInputReceiptReads.get_turn
    latest_turn = PersonalInputReceiptReads.latest_turn
    active_route = PersonalInputReceiptReads.active_route
    routing_since_control = PersonalInputReceiptReads.routing_since_control
    advance = PersonalInputReceiptReads.advance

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
        input_prefix=None,
    ):
        self._connection, self._transactions = connection, transactions
        self._personal_turns, self._conversations = personal_turns, conversations
        self._identities, self._ownership, self._history = identities, ownership, history
        self._events, self._branes, self._relations = events, branes, relations
        self._intake, self._deletions, self._managed = intake, deletions, managed_inputs
        from branespace.data_layer.postgresql.agents.inputs.commands import (
            PersonalCommandContentStore,
        )
        from branespace.data_layer.postgresql.agents.inputs.steering import (
            PostgreSQLSteeringInputContentStore,
        )

        self._commands = PersonalCommandContentStore(
            connection,
            transactions,
            content=content,
            models=models,
            require_readable=require_readable,
        )
        self._content = content
        self._steering = PostgreSQLSteeringInputContentStore(
            connection, transactions, content=content, require_readable=require_readable
        )
        self._input_prefix = input_prefix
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
            if self._connection.info.transaction_status != TransactionStatus.INTRANS:
                raise TransactionScopeError("Personal queue reader requires its active snapshot.")
            with authority_snapshot(self._connection, self._transactions):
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
                or self._connection.info.transaction_status != TransactionStatus.INTRANS
            ):
                raise TransactionScopeError("Personal queue reader requires its active snapshot.")
        else:
            self._transactions.require_active_for_connection(
                self._scope, connection=self._connection
            )
            self._transactions.require_writable(self._connection)
        handoff.require_participants(self)
        if self._operation_admission is not None:
            return self._operation_admission[0]
        require_local_scope(self._identities.read(), self._principal_scope)
        current = self._history.require_current(self._expected_history, scope=self._scope)
        if current.history_id != current.identity.history_id:
            raise PendingInputConflict("Personal queue requires initial Core history.")
        return current

    _owner = handoff._owner

    def _deleted(self, session_id, principal_scope=None):
        def pending_input():
            return self._connection.execute(
                "SELECT input_id FROM conversation_pending_inputs WHERE session_id = %s LIMIT 1",
                (session_id,),
            ).fetchone()

        return personal_queue.deleted(self, session_id, principal_scope, pending_input)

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

    _require_writer = handoff._require_writer

    def _history_pair(self, event_type, key, identity):
        from branespace.data_layer.common.agent_custody.inputs.snapshot import read_history_pair

        return read_history_pair(
            self._connection, event_type, key, identity, dialect="postgresql", decode=event_from_row
        )

    def _no_capture(self, input_id):
        capture = self._connection.execute(
            "SELECT input_id FROM managed_pending_input_origins WHERE input_id = %s", (input_id,)
        ).fetchone()
        first, _ = self._history_pair(CAPTURE_EVENT, "input_id", input_id)
        if capture is not None or first is not None:
            raise PendingInputConflict("Managed intent is outside personal queue authority.")

    _relation_fields = staticmethod(personal_facts.relation_fields)
    _input_relation_role = staticmethod(personal_facts.input_relation_role)
    _owner_from_event = staticmethod(personal_facts.recovery_owner)

    _require_relation = handoff._require_relation
    _create_relation = handoff._create_relation

    @_native_operation
    def get(self, input_id):
        if _INPUT_READS.eligible(self):
            return _INPUT_READS.read(self, (input_id,))[0][0]
        return self._get_scalar(input_id)

    @_native_operation
    def _get_scalar(self, input_id):
        self._require()
        validate_uuid("input_id", input_id)
        self._no_capture(input_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_pending_inputs WHERE input_id = %s", (input_id,)
        ).fetchone()
        checked = read_scalar_input(self, input_id, row)

        def relation_source(key, value):
            source_row = self._connection.execute(
                "SELECT * FROM events WHERE event_type = %s AND payload_json::jsonb->>'input_id' COLLATE \"C\" = %s "
                f"AND payload_json::jsonb->>'{key}' COLLATE \"C\" = %s ORDER BY sequence LIMIT 1",
                (INPUT_EVENT, input_id, value),
            ).fetchone()
            return None if source_row is None else event_from_row(source_row)

        return personal_queue.scalar_input(self, input_id, checked, relation_source)

    def _require_input_facts(self, record):
        query = (
            "SELECT * FROM events WHERE event_type = %s AND payload_json::jsonb->>'input_id' COLLATE \"C\" = %s "
            "ORDER BY sequence"
        )
        with self._connection.cursor(name="personal_input_facts_" + uuid4().hex) as cursor:
            cursor.execute(query, (INPUT_EVENT, record.input_id))
            return require_personal_input_facts(
                record, (event_from_row(row) for row in _rows(cursor))
            )

    def _input_ids(self, session_id, active):
        yield from _candidate_inputs(self._connection, session_id=session_id, active=active)

    @_native_operation
    def list(self, session_id, *, active=True):
        from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
            read_personal_list,
        )

        return read_personal_list(self, session_id, active=active, adapter=_INPUT_READS)

    @_native_operation
    def snapshot_facts(self, session_id):
        from branespace.data_layer.common.agent_custody.inputs.snapshot import read_snapshot_facts

        return read_snapshot_facts(self, session_id)

    @_native_operation
    def ledger_is_empty(self):
        record = self._connection.execute(
            "SELECT NOT EXISTS(SELECT 1 FROM events WHERE event_type = %s) "
            "AND NOT EXISTS(SELECT 1 FROM conversation_pending_inputs) AS ledger_empty",
            (INPUT_EVENT,),
        ).fetchone()
        return record["ledger_empty"] is True

    @_native_operation
    def has_work_candidates(self):
        return personal_queue.has_work(_work_candidates(self))

    @_native_operation
    def sessions(self):
        # Held intent has no automatic transition. Validate its entire lineage
        # before omission; ordinary queue reads keep it visible for review.
        self._require()
        candidates = tuple(_work_candidates(self))
        return personal_queue.recovery_sessions(self, candidates, _INPUT_READS)

    def _recovery_owner(self, session_id):
        """Classify canonical custody before consulting its mutable owner index."""
        validate_uuid("session_id", session_id)
        rows = self._connection.execute(
            "SELECT * FROM events WHERE " + recovery_locator("postgresql") + " IN (%s, '?') AND "
            "event_type = %s AND payload_json::jsonb->>'relation_type' "
            "= %s AND payload_json::jsonb->'participants' @> %s::jsonb ORDER BY sequence LIMIT 2",
            (
                session_id,
                RELATION_CREATED_EVENT_TYPE,
                RESOURCE_OWNERSHIP_RELATION_TYPE,
                json.dumps([dict(role="resource", target_id=session_id)]),
            ),
        ).fetchall()
        if len(rows) != 1:
            raise PendingInputConflict("Recovery owner provenance is unavailable.")
        event = event_from_row(rows[0])
        return self._owner_from_event(event, session_id)

    def _control(self, session_id):
        self._owner(session_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_input_controls WHERE session_id = %s AND history_id = %s",
            (session_id, self._require().history_id),
        ).fetchone()
        first, latest = self._history_pair(CONTROL_EVENT, "session_id", session_id)
        return validated_control(self, session_id, row, first, latest)

    @_native_operation
    def control(self, session_id):
        return self._control(session_id)[0]

    @_native_operation
    def set_control(self, session_id, *, expected_revision, paused, reviewed_turn_id=None):
        value = next_control(
            self,
            session_id,
            expected_revision=expected_revision,
            paused=paused,
            reviewed_turn_id=reviewed_turn_id,
        )
        with self._atomic():
            with repository_write(self, self._scope, prompt_unchanged=("catalog", "authorization")):
                event = self._events.append(
                    event_type=CONTROL_EVENT,
                    source=INPUT_SOURCE,
                    actor_id="local.node.operator",
                    payload={**value, "history_id": self._require().history_id},
                )
                self._connection.execute(
                    "INSERT INTO conversation_input_controls "
                    "(session_id,revision,paused,reviewed_turn_id,latest_event_id,history_id) "
                    "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(history_id,session_id) DO UPDATE SET "
                    "revision=excluded.revision, "
                    "paused=excluded.paused, reviewed_turn_id=excluded.reviewed_turn_id, "
                    "latest_event_id=excluded.latest_event_id",
                    (
                        session_id,
                        value["revision"],
                        paused,
                        reviewed_turn_id,
                        event.id,
                        self._require().history_id,
                    ),
                )
            return self.control(session_id)

    rebuild_commands = handoff.rebuild_commands

    command = handoff.command
    steering_command = handoff.steering_command

    @_native_operation
    def put(self, record, *, previous=None, content=None):
        return personal_queue.put(
            self,
            record,
            previous,
            content,
            capture_preserved_domains=capture_preserved_domains,
            project_input=_project_input,
        )

    def _latest_turn_facts(self, session_id):
        from branespace.data_layer.common.agent_custody.inputs.snapshot import (
            read_latest_turn_facts,
        )

        return read_latest_turn_facts(self, session_id)

    def _latest_accepted_turn_id(self, session_id):
        latest_row = self._connection.execute(
            "SELECT * FROM events WHERE event_type = %s AND "
            "payload_json::jsonb->>'conversation_id' = %s ORDER BY sequence DESC LIMIT 1",
            ("kernel.conversation.turn.accepted", session_id),
        ).fetchone()
        return None if latest_row is None else event_from_row(latest_row).payload.get("turn_id")

    require_claim = handoff.require_claim

    @_native_operation
    def turn_for_run(self, run_id):
        self._require()
        validate_uuid("run_id", run_id)
        from branespace.data_layer.common.agent_custody.turns.run_binding import (
            input_run_turn_query,
        )

        parameters = {"input_run": run_id, "input_turn_pattern": "kernel.conversation.turn.%"}
        rows = self._connection.execute(
            input_run_turn_query("postgresql"),
            parameters,
        ).fetchall()
        return personal_queue.run_turn(self, run_id, rows)

    steering_count = handoff.steering_count

    _require_context_turn = staticmethod(personal_facts.require_context_turn)
    _require_context_input = staticmethod(personal_facts.require_context_input)

    record_model_context = handoff.record_model_context

    def _routing(self, attempt_id):
        self._require()
        validate_uuid("attempt_id", attempt_id)
        if _INPUT_READS.eligible(self):
            return _INPUT_READS.route(self, attempt_id)
        row = self._connection.execute(
            "SELECT * FROM conversation_routing_attempts WHERE attempt_id = %s", (attempt_id,)
        ).fetchone()
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type = %s AND payload_json::jsonb->>'attempt_id' "
            'COLLATE "C" = %s ORDER BY sequence LIMIT 13',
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
        return checked_route(self, attempt_id, current, events, brane)

    _route_projection = staticmethod(personal_facts.require_route_projection)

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
        # Select every session membership, then seek each complete lifecycle.
        query = (
            "WITH candidates AS (SELECT payload_json::jsonb->>'attempt_id' COLLATE \"C\" AS attempt_id FROM events "
            "WHERE event_type = %s AND payload_json::jsonb->>'session_id' COLLATE \"C\" = %s "
            "UNION SELECT attempt_id FROM conversation_routing_attempts WHERE conversation_id = %s) "
            "SELECT c.attempt_id AS candidate_id, e.*, "
            + ", ".join("p." + field + " AS projected_" + field for field in fields)
            + " FROM candidates c LEFT JOIN events e ON e.event_type = %s "
            "AND e.payload_json::jsonb->>'attempt_id' COLLATE \"C\" = c.attempt_id "
            "LEFT JOIN conversation_routing_attempts p ON p.attempt_id = c.attempt_id "
            "ORDER BY c.attempt_id NULLS FIRST, e.sequence"
        )
        arguments = (ROUTING_ATTEMPT_EVENT, session_id, session_id, ROUTING_ATTEMPT_EVENT)
        active = []
        with self._connection.cursor(name="personal_routes_" + uuid4().hex) as cursor:
            cursor.execute(query, arguments)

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
            return self._input_reads.observe(
                self, ("active_routes", session_id), lambda: tuple(self._active_routes(session_id))
            )
        else:
            query = (
                "WITH canonical AS (SELECT payload_json::jsonb->>'attempt_id' COLLATE \"C\" AS attempt_id FROM events "
                "WHERE event_type = %s AND payload_json::jsonb->>'session_id' COLLATE \"C\" = %s "
                "ORDER BY sequence DESC LIMIT 1), projected AS ("
                "SELECT r.attempt_id FROM conversation_routing_attempts r LEFT JOIN events e "
                "ON e.id = r.latest_event_id WHERE r.conversation_id = %s "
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
    def route_by_request(self, digest):
        self._require()
        require_digest(digest)
        rows = self._connection.execute(
            "SELECT attempt_id FROM conversation_routing_attempts WHERE request_key_digest = %s UNION "
            "SELECT payload_json::jsonb->>'attempt_id' COLLATE \"C\" FROM events WHERE event_type = %s "
            "AND payload_json::jsonb->>'request_key_digest' COLLATE \"C\" = %s LIMIT 2",
            (digest, ROUTING_ATTEMPT_EVENT, digest),
        ).fetchall()
        return route_receipt(self, digest, rows)


def _work_candidates(store):
    return worker_candidates(
        store,
        partial(_candidate_inputs, store._connection, work_only=True),
        dialect="postgresql",
    )


def _project_input(store, record, previous, event):
    if previous is None:
        columns = (*_FIELDS, "latest_event_id")
        store._connection.execute(
            f"INSERT INTO conversation_pending_inputs ({','.join(columns)}) "
            f"VALUES ({','.join('%s' for _ in columns)})",
            (*record.payload().values(), event.id),
        )
    else:
        cursor = store._connection.execute(
            "UPDATE conversation_pending_inputs SET "
            + ",".join(key + " = %s" for key in _FIELDS)
            + ", latest_event_id = %s WHERE input_id = %s AND revision = %s AND state = %s",
            (
                *record.payload().values(),
                event.id,
                record.input_id,
                previous.revision,
                previous.state,
            ),
        )
        with closing(cursor):
            if cursor.rowcount != 1:
                raise PendingInputConflict("Personal input changed. Refresh before editing.")


_route_facts = personal_facts.route_facts
_INPUT_READS = PersonalInputReadAdapter(
    PostgreSQLPersonalPendingInputStore,
    "postgresql",
    event_type=PostgreSQLEventStore,
    metadata_type=PostgreSQLConversationMetadataStore,
    relations=PostgreSQLRelationStore,
)
PostgreSQLPersonalPendingInputStore._input_reads = _INPUT_READS
PostgreSQLPersonalPendingInputStore._capture_domains = staticmethod(capture_preserved_domains)
