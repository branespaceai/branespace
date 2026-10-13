"""Exact canonical nonterminal-use guard for saved sequential preset revisions."""

from branespace.data_layer.sqlserver.database.statements import row, rows
from branespace.data_layer.sqlserver.substrate.events import _event
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.personal_turns import (
    TURN_EVENT_TYPES,
    require_terminal_turn_event_facts,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_IDENTITY = (
    "CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1,2,3') "
    "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
    "([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1,2,3') COLLATE "
    "Latin1_General_100_BIN2_UTF8) END"
)
_KEY = (
    f"CASE WHEN ((CASE [__core__].core_json_type(payload_json,N'$',N'turn_id') WHEN 0 THEN "
    f"'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
    f"'array' WHEN 5 THEN 'object' END)='string') AND REGEXP_LIKE("
    f"{_IDENTITY}"
    f", '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$', 'c') THEN "
    f"{_IDENTITY}"
    f" END"
)


class SQLServerSequentialPresetRevisionUse:
    def __init__(self, connection, transactions, *, turns, history, expected_history=None):
        self._connection, self._transactions = connection, transactions
        self._turns, self._history, self._expected_history = turns, history, expected_history

    def has_nonterminal_for_preset_revision(self, *, preset_id, preset_revision):
        preset_id, preset_revision = (
            validate_preset_id(preset_id),
            validate_preset_revision(preset_revision),
        )
        for participant in (self._turns, self._history):
            if (
                participant._connection is not self._connection
                or participant._transactions is not self._transactions
            ):
                raise TransactionScopeError("Preset revision guard belongs to another session.")
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            current = self._history.require_current(self._expected_history)
            used, cursor = False, None
            while True:
                candidates = self._candidates(preset_id, preset_revision, cursor)
                if not candidates:
                    return used
                for value in candidates:
                    cursor = validate_uuid("turn_id", value["turn_id"])
                    projected = row(
                        self._connection,
                        "SELECT 1 FROM conversation_agent_turns WHERE turn_id=%(turn_id)s",
                        {"turn_id": cursor},
                    )
                    record = None if projected is None else self._turns.get(cursor)
                    if projected is not None and record is None:
                        raise AgentSessionTurnValidationError(
                            "Preset revision use has no current turn projection."
                        )
                    facts = self._facts(cursor)
                    if not facts:
                        raise AgentSessionTurnValidationError(
                            "Preset revision use has no canonical turn evidence."
                        )
                    managed = (
                        require_terminal_turn_event_facts(
                            facts, preset_id=preset_id, preset_revision=preset_revision
                        )
                        if record is None
                        else require_turn_facts(record, facts)
                    )
                    history_id = (
                        current.identity.history_id if managed is None else managed.history_id
                    )
                    if managed is not None and managed.store_id != current.identity.store_id:
                        raise AgentSessionTurnValidationError(
                            "Preset revision use belongs to another store."
                        )
                    self._history.require_fact_history(
                        history_id, facts[0].sequence, last_sequence=facts[-1].sequence
                    )
                    if (
                        record is not None
                        and history_id == current.history_id
                        and record.selection.preset_id == preset_id
                        and record.selection.preset_revision == preset_revision
                        and record.state.value in {"queued", "running", "cancellation_requested"}
                    ):
                        used = True

    def _facts(self, turn_id):
        parameters = {f"kind{index}": kind for index, kind in enumerate(TURN_EVENT_TYPES)}
        return tuple(
            _event(value)
            for value in rows(
                self._connection,
                (
                    f"SELECT * FROM events WHERE event_type IN ("
                    f"{','.join('%(' + name + ')s' for name in parameters)}"
                    f") AND ((CASE [__core__].core_json_type(payload_json,N'$',N'turn_id') WHEN "
                    f"0 THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                    f"'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                    f"CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'tu"
                    f"rn_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max)"
                    f",%(turn_id)s)) ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 9 ROWS ONLY"
                ),
                parameters | {"turn_id": turn_id},
            )
        )

    def _candidates(self, preset_id, preset_revision, cursor):
        return rows(
            self._connection,
            (
                f"WITH accepted AS (SELECT "
                f"{_KEY}"
                f" AS turn_id FROM events WHERE event_type='kernel.conversation.turn.accepted' "
                f"AND ((CASE [__core__].core_json_type(payload_json,N'$',N'preset_id') WHEN 0 "
                f"THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
                f"WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND (CASE "
                f"[__core__].core_json_type(payload_json,N'$',N'preset_revision') WHEN 0 THEN "
                f"'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 "
                f"THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                f"CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'preset"
                f"_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(pre"
                f"set_id)s) AND CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json"
                f",N'$',N'preset_revision',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT("
                f"varbinary(max),%(preset_revision)s))), candidates AS (SELECT turn_id FROM "
                f"accepted UNION SELECT turn_id FROM conversation_agent_turns WHERE "
                f"preset_id=%(preset_id)s AND preset_revision=%(preset_revision)s AND state IN "
                f"('queued','running','cancellation_requested')) SELECT turn_id FROM candidates "
                f"WHERE %(after_id)s IS NULL OR turn_id COLLATE "
                f"Latin1_General_100_BIN2_UTF8>%(after_id)s OR turn_id IS NULL ORDER BY turn_id "
                f"COLLATE Latin1_General_100_BIN2_UTF8 OFFSET 0 ROWS FETCH NEXT 100 ROWS ONLY"
            ),
            {"preset_id": preset_id, "preset_revision": preset_revision, "after_id": cursor},
        )
