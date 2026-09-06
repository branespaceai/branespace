"""Targeted reconstruction of the additive family from canonical preset events."""

from __future__ import annotations

import sqlite3

from branespace.data_layer.sqlite.sequential_agent_run_composition_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.json_values import parse_bounded_json
from branespace.kernel.domain.agents.composition_presets import (
    AgentRunCompositionPresetStatus,
    validate_preset_id,
)
from branespace.kernel.domain.agents.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunCompositionPresetValidationError,
    replay_function_tool_preset_transition,
)
from branespace.kernel.ports.transactions import TransactionScope


def rebuild_function_tool_preset(
    connection: sqlite3.Connection,
    *,
    transactions: SQLiteUnitOfWork,
    scope: TransactionScope,
    preset_id: str,
) -> SequentialAgentRunCompositionPresetRecord:
    """Rebuild selection metadata only; no grants, callbacks, defaults, or runtime repair."""
    transactions.require_active_for_connection(scope, connection=connection)
    preset_id = validate_preset_id(preset_id)
    current = None
    for row in connection.execute(
        """SELECT event_type, payload_json FROM events WHERE source = ?
           AND json_extract(payload_json, '$.preset_id') = ? ORDER BY sequence""",
        (SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE, preset_id),
    ):
        current = replay_function_tool_preset_transition(
            current,
            event_type=row["event_type"],
            payload=parse_bounded_json(row["payload_json"], maximum_bytes=2_200_000),
        )
    if current is None:
        raise SequentialAgentRunCompositionPresetValidationError(
            "function tool preset event lineage is missing."
        )
    existing = connection.execute(
        "SELECT family FROM agent_run_sequential_composition_presets WHERE preset_id = ?",
        (preset_id,),
    ).fetchone()
    if (
        existing is not None
        and existing["family"] != SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
    ):
        raise SequentialAgentRunCompositionPresetValidationError(
            "function tool preset identity conflicts with another family."
        )
    connection.execute("SAVEPOINT function_tool_preset_rebuild")
    try:
        connection.execute(
            "DELETE FROM agent_run_sequential_composition_presets WHERE preset_id = ?", (preset_id,)
        )
        store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
        store.create(
            preset_id=preset_id,
            document=current.document,
            revision=current.revision,
            timestamp=current.created_at,
        )
        if current.status is AgentRunCompositionPresetStatus.DELETED:
            store.mark_deleted(
                preset_id=preset_id, revision=current.revision, timestamp=current.deleted_at
            )
        else:
            store.replace(
                preset_id=preset_id,
                document=current.document,
                revision=current.revision,
                timestamp=current.updated_at,
            )
        if store.get(preset_id) != current:
            raise SequentialAgentRunCompositionPresetValidationError(
                "function tool preset replay readback failed."
            )
        connection.execute("RELEASE function_tool_preset_rebuild")
    except BaseException:
        connection.execute("ROLLBACK TO function_tool_preset_rebuild")
        connection.execute("RELEASE function_tool_preset_rebuild")
        raise
    return current
