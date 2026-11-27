"""Scoped personal worker custody on the selected SQLite persistence session."""

import hashlib
from contextlib import closing, contextmanager, nullcontext
from itertools import groupby

from branespace.data_layer.common.agent_custody.availability.idle_proof import NoWorkWitness
from branespace.data_layer.common.agent_custody.turns.candidates import (
    conversation_candidate_query,
    conversation_inventory_query,
)
from branespace.data_layer.common.agent_custody.turns.personal_reads import (
    PersonalTurnReadAdapter,
    acknowledge_personal_write,
    read_complete_history,
)
from branespace.data_layer.common.agent_custody.turns.private_owner import require_turn_ownership
from branespace.data_layer.common.transactions.phase import read_observed_record, repository_write
from branespace.data_layer.sqlite.agents.conversation_turns.attachments import (
    first_appearance_attachment_versions,
)
from branespace.data_layer.sqlite.agents.conversation_turns.cohorts import (
    require_current,
    require_projection,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.sessions.personal_turns import (
    LOCAL_TURN_ORIGINS,
    TURN_EVENT_TYPES,
    require_local_scope,
    require_profiles,
    require_terminal_turn_event_facts,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    TERMINAL_AGENT_SESSION_TURN_STATES,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SQLitePersonalTurnStore:
    complete_history_before = read_complete_history

    def __init__(
        self,
        connection,
        transactions,
        *,
        turns,
        identities,
        ownership,
        history,
        expected_history=None,
        no_work_proof=None,
        read_adapter=None,
    ):
        self._connection, self._transactions = connection, transactions
        self._turns, self._identities, self._ownership = turns, identities, ownership
        self._history, self._expected_history = history, expected_history
        self._no_work_proof = no_work_proof
        self._read_adapter = read_adapter

    @contextmanager
    def _snapshot(self, principal_scope, allowed_profiles, scope):
        require_profiles(allowed_profiles)
        for participant in (self._turns, self._identities, self._ownership, self._history):
            if (
                participant._connection is not self._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Personal turn participant belongs to another session.")
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        with (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        ):
            require_local_scope(self._identities.read(), principal_scope)
            current = self._history.require_current(self._expected_history, scope=scope)
            yield current

    def _facts(self, turn_id, before_sequence=None):
        placeholders = ",".join("?" for _ in TURN_EVENT_TYPES)
        return tuple(
            event_from_row(row)
            for row in self._connection.execute(
                "SELECT * FROM events WHERE json_extract(payload_json, '$.turn_id') = ? "
                f"AND event_type IN ({placeholders}) "
                + ("" if before_sequence is None else "AND sequence < ? ")
                + "ORDER BY sequence LIMIT 9",
                (turn_id, *TURN_EVENT_TYPES)
                if before_sequence is None
                else (turn_id, *TURN_EVENT_TYPES, before_sequence),
            ).fetchall()
        )

    def _validate(
        self, record, events, principal_scope, current, *, projected=True, ownership=None
    ):
        managed = require_turn_facts(record, events)
        owner = (
            principal_scope
            if managed is None
            else PrincipalScope(managed.principal_id, managed.private_space_id)
        )
        if ownership is None:
            self._ownership.require_private_scope(owner)
            ownership = self._ownership.get_owned(record.conversation_id, owner)
        # The inventory owner supplies only its just-read canonical ownership;
        # no callback or write separates that acquisition from these predicates.
        require_turn_ownership(record, owner, ownership)
        historical = self._history.fact_history(
            events[0].sequence, last_sequence=events[-1].sequence
        )
        if managed is not None and (
            managed.store_id != current.identity.store_id
            or managed.history_id != historical.history_id
        ):
            raise AgentSessionTurnValidationError(
                "Managed turn belongs to another store or history."
            )
        if projected:
            require_projection(self._connection, record.turn_id, historical)
        return record

    def _read(self, turn_id, principal_scope, current, *, before_sequence=None, ownership=None):
        if self._read_adapter is not None:
            value = self._read_adapter.acquire(
                self,
                turn_id,
                principal_scope,
                current,
                before_sequence=before_sequence,
                ownership=ownership,
            )
            if value is not NotImplemented:
                return value
        record = self._turns.get(validate_uuid("turn_id", turn_id))
        events = self._facts(turn_id, before_sequence)
        if record is None and not events:
            return None
        if record is None or not events:
            raise AgentSessionTurnValidationError(
                "Canonical personal turn projection is unavailable."
            )
        return self._validate(record, events, principal_scope, current, ownership=ownership)

    @staticmethod
    def _require_selected(record, allowed_profiles):
        if (
            record is None
            or record.command_origin not in LOCAL_TURN_ORIGINS
            or record.execution_profile not in allowed_profiles
        ):
            raise AgentSessionTurnValidationError("Turn is outside the personal worker profile.")
        return record

    def get_many(self, turn_ids, *, conversation_id, principal_scope, allowed_profiles, scope=None):
        from branespace.data_layer.common.agent_custody.turns.personal_reads import (
            read_personal_turn_set,
        )

        return read_personal_turn_set(
            self,
            turn_ids,
            conversation_id=conversation_id,
            principal_scope=principal_scope,
            allowed_profiles=allowed_profiles,
            scope=scope,
        )

    def inspect_local(self, turn_id, *, principal_scope, allowed_profiles, scope=None):
        from branespace.data_layer.common.agent_custody.turns.personal_reads import (
            inspect_local_turn,
        )

        return inspect_local_turn(
            self,
            turn_id,
            principal_scope=principal_scope,
            allowed_profiles=allowed_profiles,
            scope=scope,
        )

    def get(self, turn_id, *, principal_scope, allowed_profiles, scope=None):
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            record = self._read(turn_id, principal_scope, current)
            return None if record is None else self._require_selected(record, allowed_profiles)

    def require_personal_turn(self, turn_id, *, principal_scope, allowed_profiles, scope=None):
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            record = self._require_selected(
                self._read(turn_id, principal_scope, current), allowed_profiles
            )
            require_current(record, current)
            return record

    def _require_terminal_closure(self, events, current):
        # Only a complete canonical closure can omit a missing projection from
        # live worker custody, including legitimately deleted terminal history.
        if not events:
            raise AgentSessionTurnValidationError("Personal turn has no canonical evidence.")
        accepted = events[0].payload
        managed = require_terminal_turn_event_facts(
            events,
            preset_id=accepted.get("preset_id"),
            preset_revision=accepted.get("preset_revision"),
        )
        historical = current
        if current.transition_sequence is not None:
            historical = self._history.fact_history(
                events[0].sequence, last_sequence=events[-1].sequence
            )
        if managed is not None and (
            managed.store_id != current.identity.store_id
            or managed.history_id != historical.history_id
        ):
            raise CoreStorageUnavailable("Historical fact belongs to another history.")
        # Initial history has no transition; facts share the caller's snapshot.
        return historical

    @contextmanager
    def _active_candidates(self, principal_scope, current, *, conversation_id=None):
        # Enumerate every canonical/projected identity. A terminal-looking head
        # is not a closure proof. Only the bounded domain validator can omit it.
        placeholders = ",".join("?" for _ in TURN_EVENT_TYPES)
        query = (
            "WITH facts AS (SELECT events.*, json_extract(payload_json, '$.turn_id') AS candidate_turn_id, "
            "ROW_NUMBER() OVER (PARTITION BY json_extract(payload_json, '$.turn_id') "
            "ORDER BY sequence) AS first_rank "
            f"FROM events WHERE event_type IN ({placeholders})), "
            "candidates AS (SELECT candidate_turn_id AS turn_id FROM facts "
            "UNION SELECT turn_id FROM conversation_agent_turns) "
            "SELECT candidates.turn_id AS selected_turn_id, "
            "projected.turn_id IS NOT NULL AS candidate_projected, "
            "projected.state AS candidate_state, "
            "projected.history_transition_id AS candidate_history_transition_id, "
            "facts.* FROM candidates "
            "LEFT JOIN conversation_agent_turns projected ON projected.turn_id = candidates.turn_id "
            "LEFT JOIN facts ON facts.candidate_turn_id = candidates.turn_id "
            "AND facts.first_rank <= 9 AND (projected.turn_id IS NULL OR "
            "projected.state IN ('completed','failed','cancelled','outcome_unknown')) "
            "ORDER BY candidates.turn_id, facts.sequence"
        )
        arguments = TURN_EVENT_TYPES
        if conversation_id is not None:
            query = conversation_candidate_query(
                turn_key="json_extract(payload_json, '$.turn_id')",
                conversation_key="json_extract(payload_json, '$.conversation_id')",
                conversation_bind=":conversation_id",
                ordering="candidates.turn_id",
                history_column=False,
            )
            arguments = {"conversation_id": conversation_id}
        with closing(self._connection.execute(query, arguments)) as cursor:
            records = self._candidate_records(cursor, principal_scope, current)
            try:
                yield records
            finally:
                records.close()

    def _candidate_records(self, cursor, principal_scope, current):
        def rows():
            if not hasattr(cursor, "fetchmany"):
                yield from cursor
                return
            while batch := cursor.fetchmany(100):
                yield from batch

        for turn_id, group in groupby(rows(), key=lambda row: row["selected_turn_id"]):
            validate_uuid("turn_id", turn_id)
            first = next(group)
            if (
                first["candidate_projected"]
                and first["candidate_state"] not in TERMINAL_AGENT_SESSION_TURN_STATES
            ):
                record = self._read(turn_id, principal_scope, current)
                if record.accepted_event_sequence > (current.transition_sequence or 0):
                    yield record
            else:
                if first["id"] is None:
                    raise AgentSessionTurnValidationError(
                        "Personal turn has no canonical evidence."
                    )
                events = (event_from_row(first), *(event_from_row(row) for row in group))
                historical = self._require_terminal_closure(events, current)
                if first["candidate_projected"]:
                    columns = (
                        first.keys()
                    )  # sqlite3.Row membership checks values, not column names.
                    if "candidate_history_transition_id" not in columns:
                        require_projection(self._connection, turn_id, historical)
                    elif first["candidate_history_transition_id"] != historical.transition_event_id:
                        raise AgentSessionTurnValidationError(
                            "Turn history projection contradicts canonical acceptance."
                        )
                if (
                    first["candidate_projected"]
                    and first["candidate_state"] != events[-1].event_type.rsplit(".", 1)[1]
                ):
                    raise AgentSessionTurnValidationError(
                        "Turn projection contradicts canonical terminal closure."
                    )

    def _idle_selection(self, principal_scope, allowed_profiles, current):
        # Closure omission uses only canonical facts plus projection presence,
        # state and (where stored) history. Fingerprint those exact inputs;
        # active projection contents and ownership are validated freshly below.
        placeholders = ",".join("?" for _ in TURN_EVENT_TYPES)
        head = self._connection.execute(
            f"SELECT id, sequence FROM events WHERE event_type IN ({placeholders}) "
            "ORDER BY sequence DESC LIMIT 1",
            TURN_EVENT_TYPES,
        ).fetchone()
        query = (
            "WITH candidates AS (SELECT json_extract(payload_json, '$.turn_id') AS turn_id "
            f"FROM events WHERE event_type IN ({placeholders}) "
            "UNION SELECT turn_id FROM conversation_agent_turns) "
            "SELECT candidates.turn_id, projected.turn_id IS NOT NULL AS projected, "
            "projected.state, projected.history_transition_id FROM candidates "
            "LEFT JOIN conversation_agent_turns projected ON projected.turn_id = candidates.turn_id "
            "ORDER BY candidates.turn_id"
        )
        digest = hashlib.sha256(b"branespace.personal-idle-candidates.v2\0")
        count = 0
        selected = None
        with closing(self._connection.execute(query, TURN_EVENT_TYPES)) as cursor:
            while rows := cursor.fetchmany(100):
                for row in rows:
                    turn_id = validate_uuid("turn_id", row["turn_id"])
                    # Each per-row digest has a fixed width and preserves exact
                    # types without retaining an unbounded identity collection.
                    digest.update(
                        bytes.fromhex(
                            storage_payload_digest(
                                [
                                    turn_id,
                                    bool(row["projected"]),
                                    row["state"],
                                    row["history_transition_id"],
                                ]
                            ).removeprefix("sha256:")
                        )
                    )
                    count += 1
                    if row["projected"] and row["state"] not in TERMINAL_AGENT_SESSION_TURN_STATES:
                        record = self._read(turn_id, principal_scope, current)
                        if (
                            record.accepted_event_sequence > (current.transition_sequence or 0)
                            and record.command_origin in LOCAL_TURN_ORIGINS
                            and record.execution_profile in allowed_profiles
                            and record.state == "queued"
                            and (
                                selected is None
                                or record.accepted_event_sequence < selected.accepted_event_sequence
                            )
                        ):
                            selected = record
        witness = NoWorkWitness(
            history_digest=storage_payload_digest(current.to_payload()),
            scope_digest=storage_payload_digest(
                {
                    "principal_id": principal_scope.principal_id,
                    "private_space_id": principal_scope.private_space_id,
                    "profiles": list(allowed_profiles),
                }
            ),
            head_id=None if head is None else head["id"],
            head_sequence=0 if head is None else head["sequence"],
            candidate_digest=digest.hexdigest(),
            candidate_count=count,
        )
        return witness, (() if selected is None else (selected,))

    def _select(self, principal_scope, allowed_profiles, scope, *, states, limit, reuse_idle=False):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise AgentSessionTurnValidationError("Personal worker selection limit is invalid.")
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            from branespace.data_layer.common.agent_custody.turns.candidates import (
                changed_worker_candidates,
                worker_frontier,
            )

            observed, prior, empty = worker_frontier(self, current, scope, dialect="sqlite")
            if empty:
                return ()
            if prior is not None:
                selected = []
                for record in changed_worker_candidates(
                    self,
                    principal_scope,
                    current,
                    prior,
                    dialect="sqlite",
                ):
                    if (
                        record is not None
                        and record.command_origin in LOCAL_TURN_ORIGINS
                        and record.execution_profile in allowed_profiles
                        and record.state in states
                    ):
                        selected.append(record)
                        selected.sort(key=lambda item: item.accepted_event_sequence)
                        del selected[limit:]
                self._no_work_proof.stage_frontier(
                    observed, transactions=self._transactions, scope=scope
                )
                return tuple(selected)
            proof = self._no_work_proof if reuse_idle else None
            if proof is not None and not proof.eligible(scope):
                proof = None
            witness = None
            if proof is not None and proof.has_witness:
                witness, selected = self._idle_selection(principal_scope, allowed_profiles, current)
                if proof.matches(witness):
                    return selected
            selected = []
            with self._active_candidates(principal_scope, current) as records:
                for record in records:
                    # Canonical validation precedes exclusion by owner/profile/state.
                    if (
                        record is not None
                        and record.command_origin in LOCAL_TURN_ORIGINS
                        and record.execution_profile in allowed_profiles
                        and record.state in states
                    ):
                        selected.append(record)
                        selected.sort(key=lambda item: item.accepted_event_sequence)
                        del selected[limit:]
            if not selected and proof is not None and proof.can_stage:
                if witness is None:
                    witness, _ = self._idle_selection(principal_scope, allowed_profiles, current)
                proof.stage(witness)
            if observed is not None:
                self._no_work_proof.stage_frontier(
                    observed, transactions=self._transactions, scope=scope
                )
            return tuple(selected)

    def next_queued(self, *, principal_scope, allowed_profiles, scope=None):
        records = self._queued(principal_scope, allowed_profiles, scope, limit=1)
        return records[0] if records else None

    def queued_for_claim(self, *, principal_scope, allowed_profiles, scope=None):
        records = self._queued(principal_scope, allowed_profiles, scope, limit=2)
        return (records[0] if records else None), len(records) > 1

    def _queued(self, principal_scope, allowed_profiles, scope, *, limit):
        try:
            return self._select(
                principal_scope,
                allowed_profiles,
                scope,
                states={"queued"},
                limit=limit,
                reuse_idle=limit == 1,
            )
        except BaseException:
            if self._no_work_proof is not None:
                self._no_work_proof.fail()
            raise

    def list_running(self, *, principal_scope, allowed_profiles, limit, scope=None):
        return self._select(
            principal_scope,
            allowed_profiles,
            scope,
            states={"running", "cancellation_requested"},
            limit=limit,
        )

    def active_for_conversation(
        self, conversation_id, *, principal_scope, allowed_profiles, scope=None
    ):
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            conversation_id = validate_uuid("conversation_id", conversation_id)
            if self._ownership.get_owned(conversation_id, principal_scope) is None:
                raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
            from branespace.data_layer.common.agent_custody.turns.candidates import (
                active_conversation_candidates,
            )

            records = active_conversation_candidates(
                self, principal_scope, current, scope, conversation_id, dialect="sqlite"
            )
            active = [
                record
                for record in records
                if record is not None
                and record.conversation_id == conversation_id
                and record.state in {"queued", "running", "cancellation_requested"}
            ]
            if len(active) > 1:
                raise AgentSessionTurnValidationError("Conversation has conflicting active turns.")
            return active[0] if active else None

    def _conversation_rows(
        self, conversation_id, *, after_sequence, before_sequence, limit, terminal
    ):
        query, parameters = conversation_inventory_query(
            conversation_id,
            dialect="sqlite",
            after_sequence=after_sequence,
            before_sequence=before_sequence,
            limit=limit,
            terminal=terminal,
        )
        cursor = self._connection.execute(query, parameters)
        try:
            return cursor.fetchall()
        finally:
            cursor.close()

    def _read_inventory_record(self, turn_id, principal_scope, current, ownership):
        return self._read_owned_inventory_record(turn_id, principal_scope, current, ownership)

    def _read_owned_inventory_record(self, turn_id, principal_scope, current, ownership):
        """Candidate: join only this inventory's already acquired ownership facts."""
        return self._read(turn_id, principal_scope, current, ownership=ownership)

    def _inventory(
        self,
        conversation_id,
        principal_scope,
        current,
        *,
        after_sequence,
        before_sequence,
        limit,
        terminal,
    ):
        from branespace.kernel.domain.agents.sessions.history_contracts import (
            CONVERSATION_HISTORY_PAGE_SIZE,
        )

        maximum = CONVERSATION_HISTORY_PAGE_SIZE if terminal else 101
        if type(limit) is not int or not 1 <= limit <= maximum:
            raise AgentSessionTurnValidationError("Personal turn inventory limit is invalid.")
        for value, minimum in ((after_sequence, 0), (before_sequence, 1)):
            if value is not None and (type(value) is not int or not minimum <= value < 2**63):
                raise AgentSessionTurnValidationError("Personal turn inventory cursor is invalid.")
        conversation_id = validate_uuid("conversation_id", conversation_id)
        ownership = self._ownership.get_owned(conversation_id, principal_scope)
        if ownership is None:
            raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
        selectors = dict(
            conversation_id=conversation_id,
            after_sequence=after_sequence,
            before_sequence=before_sequence,
            limit=limit,
            terminal=terminal,
        )
        records = NotImplemented
        if type(self._read_adapter) is PersonalTurnReadAdapter:
            records = self._read_adapter.acquire_page(
                self, principal_scope, current, ownership, **selectors
            )
        if records is NotImplemented:
            records = tuple(
                self._read_inventory_record(row["turn_id"], principal_scope, current, ownership)
                for row in self._conversation_rows(**selectors)
            )
        if any(
            record is None
            or record.conversation_id != conversation_id
            or (terminal and record.state not in {"completed", "failed", "cancelled"})
            or (before_sequence is not None and record.accepted_event_sequence >= before_sequence)
            or (after_sequence is not None and record.accepted_event_sequence <= after_sequence)
            for record in records
        ):
            raise AgentSessionTurnValidationError(
                "Personal turn inventory contradicts canonical facts."
            )
        return records

    def history_before(
        self,
        *,
        conversation_id,
        before_sequence,
        limit,
        principal_scope,
        allowed_profiles,
        scope=None,
    ):
        from branespace.kernel.domain.agents.sessions.history_contracts import (
            CONVERSATION_HISTORY_PAGE_SIZE,
        )

        conversation_id = validate_uuid("conversation_id", conversation_id)
        if type(limit) is not int or not 1 <= limit <= CONVERSATION_HISTORY_PAGE_SIZE:
            raise AgentSessionTurnValidationError("Personal turn inventory limit is invalid.")
        if before_sequence is not None and (
            type(before_sequence) is not int or not 1 <= before_sequence < 2**63
        ):
            raise AgentSessionTurnValidationError("Personal turn inventory cursor is invalid.")
        from branespace.data_layer.common.agent_custody.turns.personal_reads import (
            read_history_page,
        )

        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            return read_history_page(
                self,
                conversation_id,
                before_sequence,
                limit,
                principal_scope,
                allowed_profiles,
                current,
            )

    def list_for_conversation(
        self,
        *,
        conversation_id,
        limit,
        principal_scope,
        allowed_profiles,
        after_sequence=None,
        scope=None,
    ):
        # Validate before lookup: Python considers True == 1 and 1.0 == 1,
        # but neither is an admitted integer selector for this contract.
        conversation_id = validate_uuid("conversation_id", conversation_id)
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentSessionTurnValidationError("Personal turn inventory limit is invalid.")
        if after_sequence is not None and (
            type(after_sequence) is not int or not 0 <= after_sequence < 2**63
        ):
            raise AgentSessionTurnValidationError("Personal turn inventory cursor is invalid.")
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            return read_observed_record(
                self,
                participant="personal_turns",
                key=(
                    "for_conversation",
                    conversation_id,
                    after_sequence,
                    limit,
                    principal_scope,
                    allowed_profiles,
                ),
                read=lambda: self._inventory(
                    conversation_id,
                    principal_scope,
                    current,
                    after_sequence=after_sequence,
                    before_sequence=None,
                    limit=limit,
                    terminal=False,
                ),
            )

    def publish_turn_message(self, registry, content_store, events, message, fields, **transition):
        from branespace.data_layer.common.agent_custody.turns.transitions import (
            publish_turn_message,
        )

        return publish_turn_message(
            self, registry, content_store, events, message, fields, **transition
        )

    publish_reserved_queued_turn = publish_turn_message
    publish_queued_turn_answer = publish_turn_message
    publish_constructed_turn_message = publish_turn_message

    def append_queued_acceptance(
        self, events, fields, values, *, principal_scope, allowed_profiles, scope
    ):
        from branespace.data_layer.common.agent_custody.turns.transitions import (
            append_queued_acceptance,
        )

        return append_queued_acceptance(
            self,
            events,
            fields,
            values,
            principal_scope=principal_scope,
            allowed_profiles=allowed_profiles,
            scope=scope,
        )

    def append_transition(
        self,
        events,
        previous,
        fields,
        timestamp,
        *,
        reason,
        principal_scope,
        allowed_profiles,
        scope,
    ):
        from branespace.data_layer.common.agent_custody.turns.transitions import append_transition

        return append_transition(
            self,
            events,
            previous,
            fields,
            timestamp,
            reason=reason,
            principal_scope=principal_scope,
            allowed_profiles=allowed_profiles,
            scope=scope,
        )

    def insert_queued(
        self, record, *, principal_scope, allowed_profiles, scope, attachment_relation_ids=()
    ):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            self._require_selected(record, allowed_profiles)
            reader = self._read_adapter
            if type(reader) is not PersonalTurnReadAdapter or not reader.require_new_acceptance(
                self,
                record,
                principal_scope,
                current,
            ):
                self._validate(
                    record, self._facts(record.turn_id), principal_scope, current, projected=False
                )
            require_current(record, current)
            with repository_write(self, scope, prompt_unchanged=("catalog", "authorization")):
                return self._turns.insert_queued(
                    record, attachment_relation_ids=attachment_relation_ids
                )

    def first_appearance_attachment_versions(
        self, record, *, principal_scope, allowed_profiles, scope=None
    ):
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            canonical = self._require_selected(
                self._read(record.turn_id, principal_scope, current), allowed_profiles
            )
            if canonical != record:
                raise AgentSessionTurnValidationError("Personal turn projection is stale.")
            return first_appearance_attachment_versions(self._connection, canonical)

    @contextmanager
    def _atomic_projection(self):
        self._connection.execute("SAVEPOINT personal_turn_projection")
        try:
            yield
        except BaseException:
            self._connection.execute("ROLLBACK TO personal_turn_projection")
            self._connection.execute("RELEASE personal_turn_projection")
            raise
        else:
            self._connection.execute("RELEASE personal_turn_projection")

    def _mutate(self, method, *, principal_scope, allowed_profiles, scope, **values):
        states = {
            key: value for key, value in values.items() if type(value) is AgentSessionTurnState
        }
        values = to_json_compatible(values)
        values.update(states)
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            previous = self._read(
                values["turn_id"],
                principal_scope,
                current,
                before_sequence=values["event_sequence"],
            )
            self._require_selected(previous, allowed_profiles)
            require_current(previous, current)
            with (
                repository_write(
                    self,
                    scope,
                    prompt_unchanged=("catalog", "authorization"),
                ),
                self._atomic_projection(),
            ):
                result = getattr(self._turns, method)(**values)
                return acknowledge_personal_write(self, result, principal_scope, current)

    def list_interrupted_remote_turns(self, *, principal_scope, allowed_profiles, limit, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise AgentSessionTurnValidationError("Remote recovery selection limit is invalid.")
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            selected = []
            with self._active_candidates(principal_scope, current) as records:
                for record in records:
                    if (
                        record is not None
                        and record.command_origin == "remote.channel"
                        and record.execution_profile in allowed_profiles
                        and record.state in {"running", "cancellation_requested"}
                    ):
                        selected.append(record)
                        selected.sort(key=lambda item: item.accepted_event_sequence)
                        del selected[limit:]
            return tuple(selected)

    def mark_running(self, **values):
        return self._mutate("mark_running", **values)

    def mark_cancellation_requested(self, **values):
        return self._mutate("mark_cancellation_requested", **values)

    def mark_cancelled(self, **values):
        return self._mutate("mark_cancelled", **values)

    def mark_terminal(self, **values):
        return self._mutate("mark_terminal", **values)
