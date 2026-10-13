"""Exact canonical nonterminal-use guard for saved sequential preset revisions."""

from branespace.data_layer.mysql.database.statements import row, rows
from branespace.data_layer.mysql.substrate.events import _event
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
    "(CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) "
    "COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) "
    "END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    "utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END "
    "END)"
)
_KEY = (
    f"CASE WHEN ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN "
    f"'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
    f"'$.turn_id')) COLLATE utf8mb4_0900_bin)) END)='string') AND REGEXP_LIKE("
    f"{_IDENTITY}"
    f", '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$', 'c') THEN "
    f"{_IDENTITY}"
    f" END"
)


class MySQLSequentialPresetRevisionUse:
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
                    f") AND ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) "
                    f"COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' "
                    f"THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                    f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
                    f"utf8mb4_0900_bin)) END)='string' AND "
                    f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
                    f"utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(turn_id)s) ORDER BY "
                    f"sequence LIMIT 9"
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
                f" AS turn_id FROM events WHERE event_type='kernel.conversation.turn.accepte"
                f"d' AND ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) "
                f"COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
                f"utf8mb4_0900_bin)) END)='string' AND (CASE "
                f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_revision')) COLLATE "
                f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_revision')) COLLATE "
                f"utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_js"
                f"on, '$.preset_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
                f"%(preset_id)s AND (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                f"'$.preset_revision')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin "
                f"= %(preset_revision)s)), candidates AS (SELECT turn_id FROM accepted "
                f"UNION SELECT turn_id FROM conversation_agent_turns WHERE "
                f"preset_id=%(preset_id)s AND preset_revision=%(preset_revision)s AND state "
                f"IN ('queued','running','cancellation_requested')) SELECT turn_id FROM "
                f"candidates WHERE %(after_id)s IS NULL OR turn_id COLLATE "
                f"utf8mb4_0900_bin>%(after_id)s OR turn_id IS NULL ORDER BY turn_id COLLATE "
                f"utf8mb4_0900_bin LIMIT 100"
            ),
            {"preset_id": preset_id, "preset_revision": preset_revision, "after_id": cursor},
        )
