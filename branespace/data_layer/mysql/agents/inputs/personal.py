"""Local queue facts on one selected MySQL snapshot or caller-owned writer."""

import json
from contextlib import closing, contextmanager
from copy import copy
from functools import partial
from itertools import groupby
from threading import get_ident

from branespace.data_layer.agent_custody.inputs.inventory import (
    candidate_inputs as worker_candidates,
)
from branespace.data_layer.agent_custody.inputs.personal_facts import relation_fields
from branespace.data_layer.agent_custody.inputs.personal_reads import (
    PersonalInputReadAdapter,
    PersonalInputReceiptReads,
)
from branespace.data_layer.agent_custody.inputs.personal_reads import (
    native_operation as _native_operation,
)
from branespace.data_layer.agent_custody.inputs.recovery_lookup import locator as recovery_locator
from branespace.data_layer.agent_custody.inputs.transitions import (
    acknowledge_state,
    prepare_state_write,
    write_state,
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
from branespace.data_layer.transactions import operation_fragment
from branespace.data_layer.transactions.observations import prompt_domain_command
from branespace.data_layer.transactions.phase import repository_write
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
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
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


class MySQLPersonalPendingInputStore(PersonalInputReceiptReads):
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
        self._transactions.require_readable(self._connection)
        if self._readonly:
            if not self._reader_active or self._reader_thread != get_ident():
                raise TransactionScopeError("Personal queue reader requires its active snapshot.")
        else:
            self._transactions.require_active_for_connection(
                self._scope, connection=self._connection
            )
            self._transactions.require_writable(self._connection)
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
        row = native_row(
            self._connection,
            "SELECT input_id FROM conversation_pending_inputs WHERE session_id = %(1)s LIMIT 1",
            (session_id,),
        )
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
        with self._transactions.savepoint():
            yield

    def _require_writer(self):
        if self._readonly:
            raise TransactionScopeError("Personal queue reader grants no write authority.")
        self._transactions.require_active_for_connection(self._scope, connection=self._connection)

    def _history_pair(self, event_type, key, identity):
        from branespace.data_layer.agent_custody.inputs.snapshot import read_history_pair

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

    _relation_fields = staticmethod(relation_fields)

    def _require_relation(self, *args, **kwargs):
        expected = self._relation_fields(*args, **kwargs)
        relation = self._relations.get_relation(expected.pop("relation_id"))
        if relation is None or any(
            (getattr(relation, key) != value for key, value in expected.items())
        ):
            raise PendingInputConflict("Personal input relation is unavailable.")

    def _create_relation(self, *args, **kwargs):
        self._relations.create_relation(**self._relation_fields(*args, **kwargs))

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
        first, latest = self._history_pair(INPUT_EVENT, "input_id", input_id)
        brane = self._branes.get_brane(input_id)
        if row is None and first is None and (latest is None) and (brane is None):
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
        with closing(input_events(self._connection, record.input_id)) as facts:
            return require_personal_input_facts(record, (event_from_row(item) for item in facts))

    def _input_ids(self, session_id, active):
        yield from _candidate_inputs(self._connection, session_id=session_id, active=active)

    @_native_operation
    def list(self, session_id, *, active=True):
        from branespace.data_layer.agent_custody.inputs.personal_reads import read_personal_list

        return read_personal_list(self, session_id, active=active, adapter=_INPUT_READS)

    @_native_operation
    def snapshot_facts(self, session_id):
        from branespace.data_layer.agent_custody.inputs.snapshot import read_snapshot_facts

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
        # Omission uses the same canonical lineage proof as the writer inventory.
        with closing(
            worker_candidates(
                self,
                partial(_candidate_inputs, self._connection, work_only=True),
                dialect="mysql",
            )
        ) as candidates:
            for _ in candidates:
                return True
        return False

    @_native_operation
    def sessions(self):
        # Held intent has no automatic transition. Validate its entire lineage
        # before omission; ordinary queue reads keep it visible for review.
        self._require()
        selected = set()
        with closing(
            worker_candidates(
                self,
                partial(_candidate_inputs, self._connection, work_only=True),
                dialect="mysql",
            )
        ) as iterator:
            candidates = tuple(iterator)
        selected_set = _INPUT_READS.recovery_sessions(self, candidates)
        if selected_set is not NotImplemented:
            return selected_set
        for input_id in candidates:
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
            if self._readonly:
                self._no_capture(input_id)
                capture = None
            else:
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
        row = native_row(
            self._connection,
            "SELECT * FROM conversation_input_controls WHERE session_id = %(1)s AND history_id = %(2)s",
            (session_id, self._require().history_id),
        )
        first, latest = self._history_pair(CONTROL_EVENT, "session_id", session_id)
        if row is None and latest is None:
            return (dict(session_id=session_id, revision=0, paused=False, reviewed_turn_id=None), 0)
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
            or (first.actor_id != "local.node.operator")
            or (latest.source != INPUT_SOURCE)
            or (latest.actor_id != "local.node.operator")
            or (latest.id != row["latest_event_id"])
            or (canonical != value)
            or (type(latest.payload.get("paused")) is not bool)
            or (type(latest.payload.get("revision")) is not int)
            or (latest.payload["revision"] < 1)
            or (first.payload.get("revision") != 1)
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
        return (value, latest.sequence)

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
            with repository_write(self, self._scope, prompt_unchanged=("catalog", "authorization")):
                event = self._events.append(
                    event_type=CONTROL_EVENT,
                    source=INPUT_SOURCE,
                    actor_id="local.node.operator",
                    payload={**value, "history_id": self._require().history_id},
                )
                project(
                    self._connection,
                    self._transactions,
                    "conversation_input_controls",
                    {
                        "session_id": session_id,
                        "revision": value["revision"],
                        "paused": int(paused),
                        "reviewed_turn_id": reviewed_turn_id,
                        "latest_event_id": event.id,
                        "history_id": self._require().history_id,
                    },
                    keys=("history_id", "session_id"),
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
        record = PendingInput(**to_json_compatible(record.payload()))
        if previous is not None:
            previous = PendingInput(**to_json_compatible(previous.payload()))
        require_pending_input_content(record, previous, content)
        if self.get(record.input_id) != previous:
            raise PendingInputConflict("Personal input changed. Refresh before editing.")
        if previous is None and len(self.list(record.session_id)) >= MAX_PENDING_INPUTS:
            raise PendingInputConflict("Personal queue is full.")
        if record.target_turn_id is not None:
            target = self.get_turn(record.target_turn_id)
            if target is None or target.conversation_id != record.session_id:
                raise PendingInputConflict("Steering target belongs to another conversation.")
        preserved = capture_preserved_domains(self)
        group_links = (
            previous is None and bool(preserved) and self._input_reads.group_creation_links(self)
        )
        state_event = prepare_state_write(self, record, previous, content, preserved)
        with operation_fragment(self._transactions, self._atomic):
            if state_event is not None:
                with repository_write(self, self._scope, prompt_unchanged=preserved):
                    write_state(self, record, previous, state_event)
                return acknowledge_state(self, record, previous, state_event)
            with repository_write(self, self._scope, prompt_unchanged=preserved):
                event, graph_written, published, input_written, capture = self._append_input_graph(
                    record,
                    previous,
                    grouped=group_links,
                    content=content,
                )
            phase = self._transactions._storage_phase
            from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded

            verify_capture = input_written and fixed_writer_reads_excluded(phase.session)
            cut = phase.read_checkpoint(self._scope) if verify_capture else None
            if content is not None:
                # This exact personal envelope was detached and checked above.
                # Only its fixed content/snapshot writers inherit these domains.
                with prompt_domain_command(
                    self._transactions,
                    preserved=preserved,
                    fragments=(self._content, self._commands, self._steering),
                ):
                    if record.mode == "steer":
                        self._steering.publish(
                            brane_id=record.input_id, raw=content, scope=self._scope
                        )
                    elif published is not None:
                        kwargs = (
                            {"capture": capture} if verify_capture and capture is not None else {}
                        )
                        self._commands.capture_published(
                            brane_id=record.input_id,
                            stored=published,
                            raw=content,
                            scope=self._scope,
                            **kwargs,
                        )
                    else:
                        self._commands.publish(
                            brane_id=record.input_id, raw=content, scope=self._scope
                        )
            if input_written:
                # A hit in normalized command capture is read-only. An unknown
                # or newly written command takes the original current readback.
                if verify_capture and phase.read_checkpoint(self._scope) == cut:
                    return record
                return self.get(record.input_id)
            with repository_write(self, self._scope, prompt_unchanged=preserved):
                if not graph_written:
                    self._write_input_links(record, previous, event.id, grouped=group_links)
                values = record.payload() | {"latest_event_id": event.id}
                if previous is None:
                    insert(self._connection, "conversation_pending_inputs", values)
                else:
                    values.pop("input_id")
                    changed = update_matching(
                        self._connection,
                        "conversation_pending_inputs",
                        values,
                        expected={
                            "input_id": record.input_id,
                            "revision": previous.revision,
                            "state": previous.state,
                        },
                    )
                    if changed != 1:
                        raise PendingInputConflict(
                            "Personal input changed. Refresh before editing."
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
        return self._latest_turn_facts(session_id)[0]

    def _latest_turn_facts(self, session_id):
        from branespace.data_layer.agent_custody.inputs.snapshot import read_latest_turn_facts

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

    @_native_operation
    def require_claim(self, record, *, _command=None):
        self._owner(record.session_id)
        current = self.get(record.input_id)
        if current != record or record.state != "dispatching" or record.mode != "queue":
            raise PendingInputConflict("Personal queue claim changed.")
        if self.latest_turn(record.session_id).active_turn_id is not None:
            raise PendingInputConflict("Personal conversation has an active turn.")
        events, rows = self._intake._facts(
            record.session_id,
            claims={"pending": record.input_id},
            **({} if _command is None else {"command": _command}),
        )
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
        from branespace.data_layer.agent_custody.turns.run_binding import input_run_turn_query

        parameters = {"input_run": run_id, "input_turn_pattern": "kernel.conversation.turn.%"}
        rows = native_rows(self._connection, input_run_turn_query("mysql"), parameters)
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
            or (not 1 <= len(input_ids) <= MAX_PENDING_INPUTS)
            or (len(set(input_ids)) != len(input_ids))
        ):
            raise PendingInputConflict("Personal model update provenance is unavailable.")
        for input_id in input_ids:
            record = self.get(input_id)
            if (
                record is None
                or record.mode != "steer"
                or record.target_turn_id != turn_id
                or (record.turn_id != turn_id)
                or (record.state != "applied")
            ):
                raise PendingInputConflict(
                    "Personal model update is not an applied exact-turn input."
                )
        self._events.append_in_current_transaction(
            scope=self._scope,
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
        if (
            brane is None
            or brane.brane_type != ROUTING_ATTEMPT_BRANE
            or brane.source_event_id != events[0].id
            or (current.attempt_id != attempt_id)
        ):
            raise PendingInputConflict("Personal route contradicts canonical facts.")
        self._require_relation(
            attempt_id, "conversation", current.session_id, events[0].id, routing=True
        )
        if current.turn_id is not None:
            self._require_relation(attempt_id, "turn", current.turn_id, events[-1].id, routing=True)
        return (current, events[-1].sequence)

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
    def active_route(self, session_id):
        values = self._route_candidates(session_id, active=True)
        if len(values) > 1 or any(
            (
                record.state not in {"reserved", "classifying", "selected", "dispatching"}
                for record, _ in values
            )
        ):
            raise PendingInputConflict("Personal conversation has conflicting routes.")
        return values[0][0] if values else None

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


_INPUT_READS = PersonalInputReadAdapter(
    MySQLPersonalPendingInputStore,
    "mysql",
    event_type=MySQLEventStore,
    metadata_type=MySQLConversationMetadataStore,
    relations=MySQLRelationStore,
)
MySQLPersonalPendingInputStore._input_reads = _INPUT_READS
MySQLPersonalPendingInputStore._capture_domains = staticmethod(capture_preserved_domains)
