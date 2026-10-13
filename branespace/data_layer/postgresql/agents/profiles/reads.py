"""Canonical saved sequential configuration on a native PostgreSQL snapshot."""

from contextlib import nullcontext

from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.substrate.events import _event
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetValidationError,
    sequential_preset_family,
)
from branespace.kernel.domain.agents.presets.sequential_preset_events import (
    require_sequential_preset_default,
    require_sequential_preset_record,
)

_TYPES = tuple(
    "kernel.agent_run.sequential_composition_preset." + kind
    for kind in ("created", "replaced", "deleted")
)
_DEFAULT_TYPES = (
    "kernel.agent_run.sequential_composition_preset.default_set",
    "kernel.agent_run.sequential_composition_preset.default_cleared",
)


def _snapshot(store):
    return (
        postgresql_read_snapshot(store._connection)
        if store._connection.info.transaction_status == TransactionStatus.IDLE
        else nullcontext()
    )


def _current(store, preset_id):
    events = tuple(
        _event(row)
        for row in store._connection.execute(
            "SELECT * FROM events WHERE (payload_json::jsonb->>'preset_id') COLLATE \"C\" = %s "
            "AND event_type IN (%s,%s,%s) ORDER BY sequence DESC LIMIT 2",
            (preset_id, *_TYPES),
        ).fetchall()
    )
    return require_sequential_preset_record(store._get_projection(preset_id), events)


def get_current(store, preset_id):
    with _snapshot(store):
        record = _current(store, validate_preset_id(preset_id))
        if (
            record is not None
            and store._legacy_only
            and sequential_preset_family(record.document)
            == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        ):
            return None
        return record


def list_current(store, *, limit, after_preset_id, include_deleted, function_tools_only=False):
    if type(limit) is not int or not 1 <= limit <= 101 or type(include_deleted) is not bool:
        raise SequentialAgentRunCompositionPresetValidationError(
            "Preset listing bounds are invalid."
        )
    cursor = "" if after_preset_id is None else validate_preset_id(after_preset_id)
    with _snapshot(store):
        result = []
        while len(result) < limit:
            rows = store._connection.execute(
                "WITH candidates AS (SELECT preset_id FROM agent_run_sequential_composition_presets UNION "
                "SELECT (payload_json::jsonb->>'preset_id') COLLATE \"C\" FROM events WHERE event_type IN (%s,%s,%s)) "
                "SELECT preset_id FROM candidates WHERE preset_id > %s OR preset_id IS NULL OR preset_id = '' "
                "ORDER BY preset_id LIMIT 101",
                (*_TYPES, cursor),
            ).fetchall()
            if not rows:
                break
            for row in rows:
                cursor = validate_preset_id(row["preset_id"])
                record = _current(store, cursor)
                if record is None:
                    raise SequentialAgentRunCompositionPresetValidationError(
                        "Preset inventory lost canonical identity."
                    )
                function_tools = (
                    sequential_preset_family(record.document)
                    == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
                )
                if (store._legacy_only and function_tools) or (
                    function_tools_only and not function_tools
                ):
                    continue
                if include_deleted or record.status.value == "active":
                    result.append(record)
                    if len(result) == limit:
                        break
        return tuple(result)


def get_current_default(store):
    with _snapshot(store):
        row = store._connection.execute(
            "SELECT * FROM events WHERE event_type IN (%s,%s) ORDER BY sequence DESC LIMIT 1",
            _DEFAULT_TYPES,
        ).fetchone()
        value = require_sequential_preset_default(
            store._get_default_projection(), None if row is None else _event(row)
        )
        if value is not None:
            current = _current(store, value.preset_id)
            if current is None or current.status.value != "active":
                raise SequentialAgentRunCompositionPresetValidationError(
                    "Preset default has no active canonical target."
                )
        return value
