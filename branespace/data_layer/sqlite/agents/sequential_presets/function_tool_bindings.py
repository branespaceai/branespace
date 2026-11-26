"""Ordered current-revision binding projections; canonical intent lives in events."""

from __future__ import annotations

import sqlite3
from functools import wraps

from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json


def atomic_preset_write(method):
    """Keep the parent and ordered children atomic, also for adapter-only callers."""

    @wraps(method)
    def wrapped(self, *args, **kwargs):
        connection = self._connection
        connection.execute("SAVEPOINT sequential_preset_write")
        try:
            result = method(self, *args, **kwargs)
            connection.execute("RELEASE sequential_preset_write")
            return result
        except BaseException:
            connection.execute("ROLLBACK TO sequential_preset_write")
            connection.execute("RELEASE sequential_preset_write")
            raise

    return wrapped


def write_function_tool_bindings(
    connection: sqlite3.Connection, record: SequentialAgentRunCompositionPresetRecord
) -> None:
    if type(record.document) is not SequentialAgentRunFunctionToolPresetDocument:
        return
    connection.execute(
        "DELETE FROM agent_run_function_tool_preset_bindings WHERE preset_id = ?",
        (record.preset_id,),
    )
    connection.executemany(
        """INSERT INTO agent_run_function_tool_preset_bindings
           (preset_id, preset_revision, preset_family, ordinal, binding_id,
            source_class, binding_digest, binding_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            (
                record.preset_id,
                record.revision,
                SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
                binding.payload["ordinal"],
                binding.payload["binding_id"],
                binding.payload["source_class"],
                binding.digest,
                canonical_json_bytes(binding.payload).decode("utf-8"),
            )
            for binding in record.document.function_tool_bindings.bindings
        ),
    )


def read_function_tool_bindings(
    connection: sqlite3.Connection, row: sqlite3.Row, *, binding_rows=None
):
    rows = binding_rows
    if rows is None:
        rows = connection.execute(
            """SELECT preset_revision, ordinal, binding_id, source_class, binding_digest, binding_json
               FROM agent_run_function_tool_preset_bindings WHERE preset_id = ? ORDER BY ordinal
               LIMIT 33""",
            (row["preset_id"],),
        ).fetchall()
    bindings = []
    for child in rows:
        binding = SavedToolBinding(
            parse_bounded_json(child["binding_json"], maximum_bytes=65_536, require_canonical=True)
        )
        if (
            child["preset_revision"] != row["revision"]
            or child["binding_digest"] != binding.digest
            or any(
                child[key] != binding.payload[key]
                for key in ("ordinal", "binding_id", "source_class")
            )
        ):
            raise SequentialAgentRunCompositionPresetValidationError(
                "stored function tool binding is invalid."
            )
        bindings.append(binding)
    result = SavedToolBindingSet(tuple(bindings))
    if result.digest != row["function_tool_binding_set_digest"]:
        raise SequentialAgentRunCompositionPresetValidationError(
            "stored function tool binding set is invalid."
        )
    return result
