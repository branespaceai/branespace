"""Local queue facts on one selected MySQL snapshot or caller-owned writer."""

from contextlib import closing, contextmanager
from copy import copy
from functools import partial
from itertools import groupby
from threading import get_ident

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
from branespace.data_layer.mysql.agents.conversations.metadata import MySQLConversationMetadataStore
from branespace.data_layer.mysql.agents.inputs.commands import capture_preserved_domains
from branespace.data_layer.mysql.agents.inputs.personal_queries import (
    ROUTE_FIELDS,
    input_events,
    latest_route_ids,
    route_rows,
)
from branespace.data_layer.mysql.agents.inputs.personal_queries import (
    candidate_inputs as _candidate_inputs,
)
from branespace.data_layer.mysql.database.event_queries import (
    identity_key,
    identity_match,
)
from branespace.data_layer.mysql.database.records import insert, project, update_matching
from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.substrate.events import MySQLEventStore
from branespace.data_layer.mysql.substrate.events import _event as event_from_row
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_EVENT,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CAPTURE_EVENT,
    CONTROL_EVENT,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    PendingInputConflict,
    require_personal_input_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.governance.identity import RESOURCE_OWNERSHIP_RELATION_TYPE
from branespace.kernel.domain.substrate.branes import RELATION_CREATED_EVENT_TYPE
from branespace.kernel.domain.tools.agent.values.primitives import require_digest


class MySQLPersonalPendingInputStore(PersonalInputReceiptReads):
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
        self._connection, self._transactions = (connection, transactions)
        self._personal_turns, self._conversations = (personal_turns, conversations)
        self._identities, self._ownership, self._history = (identities, ownership, history)
        self._events, self._branes, self._relations = (events, branes, relations)
        self._intake, self._deletions, self._managed = (intake, deletions, managed_inputs)
        from branespace.data_layer.mysql.agents.inputs.commands import PersonalCommandContentStore
        from branespace.data_layer.mysql.agents.inputs.steering import (
            MySQLSteeringInputContentStore,
        )

        self._commands = PersonalCommandContentStore(
            connection,
            transactions,
            content=content,
            models=models,
            require_readable=require_readable,
        )
        self._content = content
        self._steering = MySQLSteeringInputContentStore(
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
        self._transactions.require_readable(self._connection)
        bound = copy(self)
        bound._principal_scope, bound._scope = (principal_scope, None)
        bound._readonly = bound._reader_active = True
        bound._reader_thread = get_ident()
        try:
            with authority_snapshot(self._connection, self._transactions):
                bound._require()
                yield bound
        finally:
            bound._reader_active = False

    def bound(self, principal_scope, scope):
        bound = copy(self)
        bound._principal_scope, bound._scope = (principal_scope, scope)
        bound._readonly = False
        bound._require()
        return bound

    def _require(self):
        return personal_queue.require_current(self)

    _owner = handoff._owner

    def _deleted(self, session_id, principal_scope=None):
        def pending_input():
            return native_row(
                self._connection,
                "SELECT input_id FROM conversation_pending_inputs WHERE session_id = %(1)s LIMIT 1",
                (session_id,),
            )

        return personal_queue.deleted(self, session_id, principal_scope, pending_input)

    @contextmanager
    def _atomic(self):
        self._require_writer()
        with self._transactions.savepoint():
            yield

    _require_writer = handoff._require_writer

    def _history_pair(self, event_type, key, identity):
        from branespace.data_layer.common.agent_custody.inputs.snapshot import read_history_pair

        return read_history_pair(
            self._connection, event_type, key, identity, dialect="mysql", decode=event_from_row
        )

    def _no_capture(self, input_id):
        capture = native_row(
            self._connection,
            "SELECT input_id FROM managed_pending_input_origins WHERE input_id = %(1)s",
            (input_id,),
        )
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
        row = native_row(
            self._connection,
            "SELECT * FROM conversation_pending_inputs WHERE input_id = %(1)s",
            (input_id,),
        )
        checked = read_scalar_input(self, input_id, row)

        def relation_source(key, value):
            source_row = native_row(
                self._connection,
                (
                    f"SELECT * FROM events WHERE event_type=%(kind)s AND "
                    f"{identity_match('input_id')}"
                    f" AND "
                    f"{identity_match(key, 'value')}"
                    f" ORDER BY sequence LIMIT 1"
                ),
                {"kind": INPUT_EVENT, "input_id": input_id, "value": value},
            )
            return None if source_row is None else event_from_row(source_row)

        return personal_queue.scalar_input(self, input_id, checked, relation_source)

    def _require_input_facts(self, record):
        with closing(input_events(self._connection, record.input_id)) as facts:
            return require_personal_input_facts(record, (event_from_row(item) for item in facts))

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
        record = native_row(
            self._connection,
            "SELECT NOT EXISTS(SELECT 1 FROM events WHERE event_type = %(1)s) "
            "AND NOT EXISTS(SELECT 1 FROM conversation_pending_inputs) AS ledger_empty",
            (INPUT_EVENT,),
        )
        return record["ledger_empty"] == 1

    @_native_operation
    def has_work_candidates(self):
        return personal_queue.has_work(_work_candidates(self))

    @_native_operation
    def sessions(self):
        # Held intent has no automatic transition. Validate its entire lineage
        # before omission; ordinary queue reads keep it visible for review.
        self._require()
        with closing(_work_candidates(self)) as iterator:
            candidates = tuple(iterator)
        return personal_queue.recovery_sessions(self, candidates, _INPUT_READS)

    def _recovery_owner(self, session_id):
        """Classify canonical custody before consulting its mutable owner index."""
        validate_uuid("session_id", session_id)
        rows = native_rows(
            self._connection,
            (
                "SELECT * FROM events FORCE INDEX (events_ownership_resource) WHERE "
                f"{recovery_locator('mysql')} IN (%(session_id)s, '?') AND "
                f"event_type=%(kind)s AND "
                f"{identity_match('relation_type')}"
                f" AND EXISTS (SELECT 1 FROM JSON_TABLE(payload_json,'$.participants[*]' "
                f"COLUMNS (brane_item JSON PATH '$')) brane_items WHERE ((CASE "
                f"(JSON_TYPE(JSON_EXTRACT(brane_items.brane_item, '$.role')) COLLATE "
                f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                f"LOWER((JSON_TYPE(JSON_EXTRACT(brane_items.brane_item, '$.role')) COLLATE "
                f"utf8mb4_0900_bin)) END)='string' AND (CASE "
                f"(JSON_TYPE(JSON_EXTRACT(brane_items.brane_item, '$.target_id')) COLLATE "
                f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                f"LOWER((JSON_TYPE(JSON_EXTRACT(brane_items.brane_item, '$.target_id')) "
                f"COLLATE utf8mb4_0900_bin)) END)='string' AND "
                f"(JSON_TYPE(JSON_EXTRACT(brane_items.brane_item, '$.role')) COLLATE "
                f"utf8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(brane_items.bran"
                f"e_item, '$.role')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
                f"'resource' AND (JSON_UNQUOTE(JSON_EXTRACT(brane_items.brane_item, "
                f"'$.target_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
                f"%(session_id)s)) ORDER BY sequence LIMIT 2"
            ),
            {
                "kind": RELATION_CREATED_EVENT_TYPE,
                "relation_type": RESOURCE_OWNERSHIP_RELATION_TYPE,
                "session_id": session_id,
            },
        )
        if len(rows) != 1:
            raise PendingInputConflict("Recovery owner provenance is unavailable.")
        event = event_from_row(rows[0])
        return self._owner_from_event(event, session_id)

    def _control(self, session_id):
        self._owner(session_id)
        row = native_row(
            self._connection,
            "SELECT * FROM conversation_input_controls WHERE session_id = %(1)s AND history_id = %(2)s",
            (session_id, self._require().history_id),
        )
        first, latest = self._history_pair(CONTROL_EVENT, "session_id", session_id)
        return validated_control(self, session_id, row, first, latest)

    @_native_operation
    def control(self, session_id):
        return self._control(session_id)[0]

    @_native_operation
    def set_control(self, session_id, *, expected_revision, paused, reviewed_turn_id=None):
        return personal_queue.set_control(
            self,
            session_id,
            expected_revision=expected_revision,
            paused=paused,
            reviewed_turn_id=reviewed_turn_id,
            project=project,
        )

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
        latest_row = native_row(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type='kernel.conversation.turn.accepted' AND "
                f"{identity_match('conversation_id')}"
                f" ORDER BY sequence DESC LIMIT 1"
            ),
            {"conversation_id": session_id},
        )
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
        rows = native_rows(self._connection, input_run_turn_query("mysql"), parameters)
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
        row = native_row(
            self._connection,
            "SELECT * FROM conversation_routing_attempts WHERE attempt_id = %(1)s",
            (attempt_id,),
        )
        rows = native_rows(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('attempt_id')}"
                f" ORDER BY sequence LIMIT 13"
            ),
            {"kind": ROUTING_ATTEMPT_EVENT, "attempt_id": attempt_id},
        )
        if row is None and (not rows):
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
        active = []
        with closing(route_rows(self._connection, session_id)) as records:
            for identity, grouped in groupby(records, key=lambda item: item["candidate_id"]):
                facts = []
                projection = None
                for record in grouped:
                    if record["id"] is None or len(facts) >= 12:
                        raise PendingInputConflict("Personal route lineage is unavailable.")
                    facts.append(event_from_row(record))
                    projection = {field: record["projected_" + field] for field in ROUTE_FIELDS}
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
        values = []
        for record in latest_route_ids(self._connection, session_id):
            value = self._routing(record["attempt_id"])
            if value is None or value[0].session_id != session_id:
                raise PendingInputConflict("Personal route inventory is unavailable.")
            values.append(value)
        return values

    @_native_operation
    def route_by_request(self, digest):
        self._require()
        require_digest(digest)
        rows = native_rows(
            self._connection,
            (
                f"SELECT attempt_id FROM conversation_routing_attempts WHERE "
                f"request_key_digest=%(digest)s UNION SELECT "
                f"{identity_key('attempt_id')}"
                f" FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('request_key_digest', 'digest')}"
                f" LIMIT 2"
            ),
            {"kind": ROUTING_ATTEMPT_EVENT, "digest": digest},
        )
        return route_receipt(self, digest, rows)


def _work_candidates(store):
    return worker_candidates(
        store,
        partial(_candidate_inputs, store._connection, work_only=True),
        dialect="mysql",
    )


def _project_input(store, record, previous, event):
    values = record.payload() | {"latest_event_id": event.id}
    if previous is None:
        insert(store._connection, "conversation_pending_inputs", values)
    else:
        values.pop("input_id")
        changed = update_matching(
            store._connection,
            "conversation_pending_inputs",
            values,
            expected={
                "input_id": record.input_id,
                "revision": previous.revision,
                "state": previous.state,
            },
        )
        if changed != 1:
            raise PendingInputConflict("Personal input changed. Refresh before editing.")


_route_facts = personal_facts.route_facts
_INPUT_READS = PersonalInputReadAdapter(
    MySQLPersonalPendingInputStore,
    "mysql",
    event_type=MySQLEventStore,
    metadata_type=MySQLConversationMetadataStore,
    relations=MySQLRelationStore,
)
MySQLPersonalPendingInputStore._input_reads = _INPUT_READS
MySQLPersonalPendingInputStore._capture_domains = staticmethod(capture_preserved_domains)
