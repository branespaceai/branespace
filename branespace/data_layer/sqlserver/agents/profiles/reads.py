"""Canonical saved Agent configuration on an owned native SQLServer snapshot."""

from branespace.data_layer.sqlserver.database.statements import row, rows
from branespace.data_layer.sqlserver.substrate.events import _event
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

_KINDS = {
    kind: "kernel.agent_run.sequential_composition_preset." + kind
    for kind in ("created", "replaced", "deleted")
}
_IDENTITY = (
    "CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N'$',N'preset_id',N'1,2,3') "
    "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=39 THEN "
    "([__core__].core_json_scalar(payload_json,N'$',N'preset_id',N'1,2,3') COLLATE "
    "Latin1_General_100_BIN2_UTF8) END"
)
_KEY = (
    f"CASE WHEN ((CASE [__core__].core_json_type(payload_json,N'$',N'preset_id') WHEN 0 THEN "
    f"'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
    f"'array' WHEN 5 THEN 'object' END)='string') AND REGEXP_LIKE("
    f"{_IDENTITY}"
    f", '^preset_[0-9a-f]{{32}}$', 'c') THEN "
    f"{_IDENTITY}"
    f" END"
)


def _current(store, preset_id):
    facts = rows(
        store._connection,
        (
            "SELECT * FROM events WHERE event_type IN (%(created)s,%(replaced)s,%(deleted)s) "
            "AND ((CASE [__core__].core_json_type(payload_json,N'$',N'preset_id') WHEN 0 THEN "
            "'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 "
            "THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
            "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'preset_id'"
            ",N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(preset_id)s"
            ")) ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"
        ),
        _KINDS | {"preset_id": preset_id},
    )
    return require_sequential_preset_record(
        store._get_projection(preset_id), tuple(_event(value) for value in facts)
    )


def get_current(store, preset_id):
    with store._snapshot():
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
    if (
        type(limit) is not int
        or not 1 <= limit <= 101
        or type(include_deleted) is not bool
        or type(function_tools_only) is not bool
    ):
        raise SequentialAgentRunCompositionPresetValidationError(
            "Preset listing bounds are invalid."
        )
    cursor = None if after_preset_id is None else validate_preset_id(after_preset_id)
    with store._snapshot():
        result = []
        while len(result) < limit:
            candidates = rows(
                store._connection,
                (
                    f"WITH candidates AS (SELECT preset_id FROM "
                    f"agent_run_sequential_composition_presets UNION SELECT "
                    f"{_KEY}"
                    f" AS preset_id FROM events WHERE event_type IN "
                    f"(%(created)s,%(replaced)s,%(deleted)s)) SELECT preset_id FROM candidates "
                    f"WHERE %(after_id)s IS NULL OR preset_id COLLATE "
                    f"Latin1_General_100_BIN2_UTF8>%(after_id)s OR preset_id IS NULL ORDER BY "
                    f"preset_id COLLATE Latin1_General_100_BIN2_UTF8 OFFSET 0 ROWS FETCH NEXT "
                    f"101 ROWS ONLY"
                ),
                _KINDS | {"after_id": cursor},
            )
            if not candidates:
                break
            for value in candidates:
                cursor = validate_preset_id(value["preset_id"])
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
    with store._snapshot():
        fact = row(
            store._connection,
            (
                "SELECT * FROM events WHERE event_type IN (%(set_kind)s,%(clear_kind)s) ORDER "
                "BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
            ),
            {
                "set_kind": "kernel.agent_run.sequential_composition_preset.default_set",
                "clear_kind": "kernel.agent_run.sequential_composition_preset.default_cleared",
            },
        )
        value = require_sequential_preset_default(
            store._get_default_projection(), None if fact is None else _event(fact)
        )
        if value is not None:
            current = _current(store, value.preset_id)
            if current is None or current.status.value != "active":
                raise SequentialAgentRunCompositionPresetValidationError(
                    "Preset default has no active canonical target."
                )
        return value
