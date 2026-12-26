"""Scoped personal worker custody on the selected SQLServer persistence session."""

import hashlib
from contextlib import closing, contextmanager
from itertools import groupby

from branespace.data_layer.common.agent_custody.turns import personal_operations
from branespace.data_layer.common.agent_custody.turns.personal_operations import (
    active_personal_turn,
    earlier_queued,
    idle_witness,
    require_server_projection,
    require_server_turn_history,
    select_worker_turns,
)
from branespace.data_layer.common.agent_custody.turns.personal_reads import (
    read_complete_history,
)
from branespace.data_layer.sqlserver.agents.conversations import personal_queries
from branespace.data_layer.sqlserver.agents.conversations.attachments import (
    first_appearance_attachment_versions,
)
from branespace.data_layer.sqlserver.database.statements import row
from branespace.data_layer.sqlserver.substrate.events import _event as event_from_row
from branespace.kernel.domain.agents.sessions.personal_turns import (
    LOCAL_TURN_ORIGINS,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    TERMINAL_AGENT_SESSION_TURN_STATES,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.substrate.storage import (
    storage_payload_digest,
)


class SQLServerPersonalTurnStore:
    complete_history_before = read_complete_history

    __init__ = personal_operations.__init__

    _snapshot = personal_operations.server_snapshot

    def _facts(self, turn_id, before_sequence=None):
        return tuple(
            event_from_row(value)
            for value in personal_queries.facts(self._connection, turn_id, before_sequence)
        )

    def _validate(self, record, events, principal_scope, current, *, ownership=None):
        history_id = require_server_turn_history(
            self, record, events, principal_scope, current, ownership
        )
        projected = row(
            self._connection,
            "SELECT history_id FROM conversation_agent_turns WHERE turn_id=%(turn_id)s",
            {"turn_id": record.turn_id},
        )
        if projected is not None and projected["history_id"] != history_id:
            raise AgentSessionTurnValidationError(
                "Turn history projection differs from acceptance."
            )
        return record

    _read = personal_operations.read_server_turn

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

    inspect_local = personal_operations.inspect_local

    def get(self, turn_id, *, principal_scope, allowed_profiles, scope=None):
        with self._snapshot(principal_scope, allowed_profiles, scope) as current:
            record = self._read(turn_id, principal_scope, current)
            return None if record is None else self._require_selected(record, allowed_profiles)

    def require_personal_turn(self, turn_id, *, principal_scope, allowed_profiles, scope=None):
        record = self.get(
            turn_id, principal_scope=principal_scope, allowed_profiles=allowed_profiles, scope=scope
        )
        return self._require_selected(record, allowed_profiles)

    _require_terminal_closure = personal_operations.require_server_terminal_closure

    @contextmanager
    def _active_candidates(self, principal_scope, current, *, conversation_id=None):
        # Stream complete bounded lifecycle groups, retaining malformed identities.
        with (
            closing(
                personal_queries.active_candidates(
                    self._connection, conversation_id=conversation_id
                )
            ) as cursor,
            closing(self._candidate_records(cursor, principal_scope, current)) as records,
        ):
            yield records

    def _candidate_records(self, cursor, principal_scope, current):
        for turn_id, group in groupby(cursor, key=lambda value: value["selected_turn_id"]):
            validate_uuid("turn_id", turn_id)
            first = next(group)
            if (
                first["candidate_projected"]
                and first["candidate_state"] not in TERMINAL_AGENT_SESSION_TURN_STATES
            ):
                yield self._read(turn_id, principal_scope, current)
            else:
                if first["id"] is None:
                    raise AgentSessionTurnValidationError(
                        "Personal turn has no canonical evidence."
                    )
                events = (event_from_row(first), *(event_from_row(row) for row in group))
                self._require_terminal_closure(events, current)
                require_server_projection(first, events, current)

    def _idle_selection(self, principal_scope, allowed_profiles, current):
        # Fingerprint the exact closure inputs. Active custody is validated afresh.
        head = personal_queries.idle_head(self._connection)
        digest = hashlib.sha256(b"branespace.personal-idle-candidates.v2\0")
        count, selected = 0, None
        with closing(personal_queries.idle_candidates(self._connection)) as candidates:
            for value in candidates:
                turn_id = validate_uuid("turn_id", value["turn_id"])
                digest.update(
                    bytes.fromhex(
                        storage_payload_digest(
                            [turn_id, bool(value["projected"]), value["state"], value["history_id"]]
                        ).removeprefix("sha256:")
                    )
                )
                count += 1
                if value["projected"] and value["state"] not in TERMINAL_AGENT_SESSION_TURN_STATES:
                    record = self._read(turn_id, principal_scope, current)
                    if earlier_queued(record, selected, allowed_profiles):
                        selected = record
        witness = idle_witness(principal_scope, allowed_profiles, current, head, digest, count)
        return witness, (() if selected is None else (selected,))

    def _select(self, principal_scope, allowed_profiles, scope, *, states, limit, reuse_idle=False):
        return select_worker_turns(
            self,
            principal_scope,
            allowed_profiles,
            scope,
            states=states,
            limit=limit,
            reuse_idle=reuse_idle,
            dialect="sqlserver",
        )

    next_queued = personal_operations.next_queued
    queued_for_claim = personal_operations.queued_for_claim
    _queued = personal_operations.queued
    list_running = personal_operations.list_running
    list_interrupted_remote_turns = personal_operations.list_interrupted_remote_turns

    def active_for_conversation(
        self, conversation_id, *, principal_scope, allowed_profiles, scope=None
    ):
        return active_personal_turn(
            self, conversation_id, principal_scope, allowed_profiles, scope, dialect="sqlserver"
        )

    def _conversation_rows(
        self, conversation_id, *, after_sequence, before_sequence, limit, terminal
    ):
        return personal_queries.conversation_candidates(
            self._connection,
            conversation_id,
            after_sequence=after_sequence,
            before_sequence=before_sequence,
            limit=limit,
            terminal=terminal,
        )

    _read_inventory_record = personal_operations.read_inventory_record
    _read_owned_inventory_record = personal_operations.read_owned_inventory_record
    _inventory = personal_operations.inventory
    history_before = personal_operations.history_before
    list_for_conversation = personal_operations.list_for_conversation
    publish_turn_message = personal_operations.publish_turn_message

    publish_reserved_queued_turn = publish_turn_message
    publish_queued_turn_answer = publish_turn_message
    publish_constructed_turn_message = publish_turn_message

    append_queued_acceptance = personal_operations.append_queued_acceptance
    append_transition = personal_operations.append_transition

    insert_queued = personal_operations.insert_server_queued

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
        with self._transactions.savepoint():
            yield

    _mutate = personal_operations.mutate_server_turn

    mark_running = personal_operations.mark_running
    mark_cancellation_requested = personal_operations.mark_cancellation_requested
    mark_cancelled = personal_operations.mark_cancelled
    mark_terminal = personal_operations.mark_terminal
