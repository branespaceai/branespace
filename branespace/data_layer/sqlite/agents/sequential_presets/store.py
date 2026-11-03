from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.data_layer.sqlite.agents.sequential_presets.function_tool_bindings import (
    atomic_preset_write,
    read_function_tool_bindings,
    write_function_tool_bindings,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetStatus,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetAnyDocument,
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunFunctionToolPresetDocument,
    sequential_preset_family,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)


class SequentialAgentRunCompositionPresetReadError(RuntimeError):
    """Raised when the sequential preset projection cannot be read safely."""


class SQLiteSequentialAgentRunCompositionPresetStore:
    def __init__(
        self, connection: sqlite3.Connection, *, legacy_only: bool = False, transactions=None
    ) -> None:
        self._connection = connection
        self._transactions = transactions
        self._legacy_only = legacy_only

    @atomic_preset_write
    def create(
        self,
        *,
        preset_id: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord:
        record = _active_record(
            preset_id=preset_id,
            document=document,
            revision=revision,
            created_at=timestamp,
            updated_at=timestamp,
        )
        self._connection.execute(
            """
            INSERT INTO agent_run_sequential_composition_presets (
                preset_id,
                family,
                display_name,
                agent_provider_id,
                agent_provider_plugin_id,
                model_provider_id,
                model_provider_plugin_id,
                model_id,
                compaction_provider_id,
                compaction_provider_plugin_id,
                memory_mode,
                memory_plugin_id,
                memory_recall_provider_id,
                memory_observe_provider_id,
                memory_scope_id,
                computer_resource_reference,
                computer_selection_id,
                image_generation_provider_id,
                image_generation_provider_plugin_id,
                image_generation_model_id,
                web_search_provider_id,
                web_search_provider_plugin_id,
                web_search_model_id,
                function_tool_binding_set_digest,
                function_tool_execution_profile,
                revision,
                status,
                created_at,
                updated_at,
                deleted_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                'active', ?, ?, NULL
            )
            """,
            _record_write_values(record),
        )
        write_function_tool_bindings(self._connection, record)
        return self._required_record(record.preset_id)

    @atomic_preset_write
    def replace(
        self,
        *,
        preset_id: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord:
        current = self._required_record(validate_preset_id(preset_id))
        if sequential_preset_family(current.document) != sequential_preset_family(document):
            raise SequentialAgentRunCompositionPresetValidationError(
                "sequential composition preset family cannot be replaced in place."
            )
        record = _active_record(
            preset_id=current.preset_id,
            document=document,
            revision=revision,
            created_at=current.created_at,
            updated_at=timestamp,
        )
        document = record.document
        cursor = self._connection.execute(
            """
            UPDATE agent_run_sequential_composition_presets
            SET
                display_name = ?,
                agent_provider_id = ?,
                agent_provider_plugin_id = ?,
                model_provider_id = ?,
                model_provider_plugin_id = ?,
                model_id = ?,
                compaction_provider_id = ?,
                compaction_provider_plugin_id = ?,
                memory_mode = ?,
                memory_plugin_id = ?,
                memory_recall_provider_id = ?,
                memory_observe_provider_id = ?,
                memory_scope_id = ?,
                computer_resource_reference = ?,
                computer_selection_id = ?,
                image_generation_provider_id = ?,
                image_generation_provider_plugin_id = ?,
                image_generation_model_id = ?,
                web_search_provider_id = ?,
                web_search_provider_plugin_id = ?,
                web_search_model_id = ?,
                function_tool_binding_set_digest = ?,
                function_tool_execution_profile = ?,
                revision = ?,
                status = 'active',
                updated_at = ?,
                deleted_at = NULL
            WHERE preset_id = ? AND status = 'active'
            """,
            (
                document.display_name,
                document.agent_provider_id,
                document.agent_provider_plugin_id,
                document.model_provider_id,
                document.model_provider_plugin_id,
                document.model_id,
                document.compaction_provider_id,
                document.compaction_provider_plugin_id,
                document.memory_mode.value,
                document.memory_plugin_id,
                document.memory_recall_provider_id,
                document.memory_observe_provider_id,
                document.memory_scope_id,
                *_computer_selection_write_values(document),
                *_tool_selection_write_values(document),
                *_function_tool_write_values(document),
                record.revision,
                record.updated_at,
                record.preset_id,
            ),
        )
        if cursor.rowcount != 1:
            raise SequentialAgentRunCompositionPresetValidationError(
                "active sequential composition preset was not replaced."
            )
        write_function_tool_bindings(self._connection, record)
        return self._required_record(record.preset_id)

    @atomic_preset_write
    def replace_family(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord:
        current = self._required_record(validate_preset_id(preset_id))
        expected_revision = validate_preset_revision(expected_revision)
        if current.revision != expected_revision:
            raise SequentialAgentRunCompositionPresetValidationError(
                "sequential composition preset revision changed."
            )
        if sequential_preset_family(current.document) == sequential_preset_family(document):
            raise SequentialAgentRunCompositionPresetValidationError(
                "sequential composition preset family replacement requires a new family."
            )
        record = _active_record(
            preset_id=current.preset_id,
            document=document,
            revision=revision,
            created_at=current.created_at,
            updated_at=timestamp,
        )
        values = _record_write_values(record)
        cursor = self._connection.execute(
            """
            UPDATE agent_run_sequential_composition_presets
            SET
                family = ?,
                display_name = ?,
                agent_provider_id = ?,
                agent_provider_plugin_id = ?,
                model_provider_id = ?,
                model_provider_plugin_id = ?,
                model_id = ?,
                compaction_provider_id = ?,
                compaction_provider_plugin_id = ?,
                memory_mode = ?,
                memory_plugin_id = ?,
                memory_recall_provider_id = ?,
                memory_observe_provider_id = ?,
                memory_scope_id = ?,
                computer_resource_reference = ?,
                computer_selection_id = ?,
                image_generation_provider_id = ?,
                image_generation_provider_plugin_id = ?,
                image_generation_model_id = ?,
                web_search_provider_id = ?,
                web_search_provider_plugin_id = ?,
                web_search_model_id = ?,
                function_tool_binding_set_digest = ?,
                function_tool_execution_profile = ?,
                revision = ?,
                status = 'active',
                updated_at = ?,
                deleted_at = NULL
            WHERE preset_id = ? AND revision = ? AND status = 'active'
            """,
            (
                *values[1:-3],
                record.revision,
                record.updated_at,
                record.preset_id,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise SequentialAgentRunCompositionPresetValidationError(
                "active sequential composition preset family was not replaced."
            )
        write_function_tool_bindings(self._connection, record)
        return self._required_record(record.preset_id)

    @atomic_preset_write
    def mark_deleted(
        self,
        *,
        preset_id: str,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord:
        preset_id = validate_preset_id(preset_id)
        self._required_record(preset_id)
        revision = validate_preset_revision(revision)
        timestamp = validate_timestamp(timestamp)
        cursor = self._connection.execute(
            """
            UPDATE agent_run_sequential_composition_presets
            SET revision = ?, status = 'deleted', updated_at = ?, deleted_at = ?
            WHERE preset_id = ? AND status = 'active'
            """,
            (revision, timestamp, timestamp, preset_id),
        )
        if cursor.rowcount != 1:
            raise SequentialAgentRunCompositionPresetValidationError(
                "active sequential composition preset was not deleted."
            )
        return self._required_record(preset_id)

    def _get_projection(self, preset_id: str) -> SequentialAgentRunCompositionPresetRecord | None:
        preset_id = validate_preset_id(preset_id)
        row = self._connection.execute(
            _PRESET_SELECT + " WHERE preset_id = ?",
            (preset_id,),
        ).fetchone()
        return None if row is None else self._projection_from_row(row)

    def _projection_from_row(self, row, *, binding_rows=None):
        return _record_from_row(row, connection=self._connection, binding_rows=binding_rows)

    def set_default(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetDefault:
        default = AgentRunCompositionPresetDefault(
            preset_id=preset_id,
            preset_revision=preset_revision,
            set_at=timestamp,
        )
        preset = self._required_record(default.preset_id)
        if (
            preset.status is not AgentRunCompositionPresetStatus.ACTIVE
            or preset.revision != default.preset_revision
        ):
            raise SequentialAgentRunCompositionPresetValidationError(
                "default sequential composition preset is not current and active."
            )
        self._connection.execute(
            """
            INSERT INTO agent_run_sequential_composition_preset_default (
                singleton, preset_id, preset_revision, set_at
            )
            VALUES (1, ?, ?, ?)
            ON CONFLICT(singleton) DO UPDATE SET
                preset_id = excluded.preset_id,
                preset_revision = excluded.preset_revision,
                set_at = excluded.set_at
            """,
            (default.preset_id, default.preset_revision, default.set_at),
        )
        stored = self._get_default_projection()
        if stored is None:
            raise SequentialAgentRunCompositionPresetValidationError(
                "sequential composition preset default was not persisted."
            )
        return stored

    def _get_default_projection(self) -> AgentRunCompositionPresetDefault | None:
        row = self._connection.execute(
            """
            SELECT preset_id, preset_revision, set_at
            FROM agent_run_sequential_composition_preset_default
            WHERE singleton = 1
            """
        ).fetchone()
        if row is None:
            return None
        default = AgentRunCompositionPresetDefault(
            preset_id=row["preset_id"],
            preset_revision=row["preset_revision"],
            set_at=row["set_at"],
        )
        # A legacy-only listing still exposes the shared Agent default pointer.
        preset = SQLiteSequentialAgentRunCompositionPresetStore(self._connection)._required_record(
            default.preset_id
        )
        if preset.status is not AgentRunCompositionPresetStatus.ACTIVE:
            raise SequentialAgentRunCompositionPresetValidationError(
                "sequential composition preset default references a deleted preset."
            )
        return default

    def clear_default(self) -> None:
        self._connection.execute(
            "DELETE FROM agent_run_sequential_composition_preset_default WHERE singleton = 1"
        )

    def get(self, preset_id):
        from .current import get_current

        return get_current(self, preset_id)

    def list_records(self, *, limit, after_preset_id, include_deleted, function_tools_only=False):
        from .current import list_current

        return list_current(
            self,
            limit=limit,
            after_preset_id=after_preset_id,
            include_deleted=include_deleted,
            function_tools_only=function_tools_only,
        )

    def get_default(self):
        from .current import get_current_default

        return get_current_default(self)

    def _required_record(self, preset_id: str) -> SequentialAgentRunCompositionPresetRecord:
        record = self._get_projection(preset_id)
        if record is None or (
            self._legacy_only
            and sequential_preset_family(record.document)
            == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        ):
            raise SequentialAgentRunCompositionPresetValidationError(
                "sequential composition preset was not persisted in this view."
            )
        return record


def read_sequential_agent_run_composition_presets(
    path: Path,
    *,
    limit: int,
    after_preset_id: str | None = None,
    include_deleted: bool = False,
) -> tuple[SequentialAgentRunCompositionPresetRecord, ...]:
    return _read(
        path,
        lambda store: store.list_records(
            limit=limit,
            after_preset_id=after_preset_id,
            include_deleted=include_deleted,
        ),
        "sequential composition preset registry could not be read.",
    )


def read_sequential_agent_run_composition_preset(
    path: Path,
    *,
    preset_id: str,
) -> SequentialAgentRunCompositionPresetRecord | None:
    return _read(
        path,
        lambda store: store.get(preset_id),
        "sequential composition preset could not be read.",
    )


def read_sequential_agent_run_composition_preset_default(
    path: Path,
) -> AgentRunCompositionPresetDefault | None:
    return _read(
        path,
        lambda store: store.get_default(),
        "sequential composition preset default could not be read.",
    )


def _read(path: Path, operation, message: str):
    try:
        connection = connect_readonly_database(path)
        try:
            return operation(
                SQLiteSequentialAgentRunCompositionPresetStore(connection, legacy_only=True)
            )
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        ValueError,
        SequentialAgentRunCompositionPresetValidationError,
    ) as exc:
        raise SequentialAgentRunCompositionPresetReadError(message) from exc


_PRESET_SELECT = """
SELECT
    preset_id,
    family,
    display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    compaction_provider_id,
    compaction_provider_plugin_id,
    memory_mode,
    memory_plugin_id,
    memory_recall_provider_id,
    memory_observe_provider_id,
    memory_scope_id,
    computer_resource_reference,
    computer_selection_id,
    image_generation_provider_id,
    image_generation_provider_plugin_id,
    image_generation_model_id,
    web_search_provider_id,
    web_search_provider_plugin_id,
    web_search_model_id,
    function_tool_binding_set_digest,
    function_tool_execution_profile,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
FROM agent_run_sequential_composition_presets
"""


def _active_record(
    *,
    preset_id: str,
    document: SequentialAgentRunCompositionPresetAnyDocument,
    revision: str,
    created_at: str,
    updated_at: str,
) -> SequentialAgentRunCompositionPresetRecord:
    return SequentialAgentRunCompositionPresetRecord(
        preset_id=preset_id,
        document=document,
        revision=revision,
        status=AgentRunCompositionPresetStatus.ACTIVE,
        created_at=created_at,
        updated_at=updated_at,
    )


def _record_write_values(record: SequentialAgentRunCompositionPresetRecord) -> tuple[object, ...]:
    document = record.document
    return (
        record.preset_id,
        sequential_preset_family(document),
        document.display_name,
        document.agent_provider_id,
        document.agent_provider_plugin_id,
        document.model_provider_id,
        document.model_provider_plugin_id,
        document.model_id,
        document.compaction_provider_id,
        document.compaction_provider_plugin_id,
        document.memory_mode.value,
        document.memory_plugin_id,
        document.memory_recall_provider_id,
        document.memory_observe_provider_id,
        document.memory_scope_id,
        *_computer_selection_write_values(document),
        *_tool_selection_write_values(document),
        *_function_tool_write_values(document),
        record.revision,
        record.created_at,
        record.updated_at,
    )


def _record_from_row(
    row: sqlite3.Row, *, connection: sqlite3.Connection, binding_rows=None
) -> SequentialAgentRunCompositionPresetRecord:
    common = {
        "display_name": row["display_name"],
        "agent_provider_id": row["agent_provider_id"],
        "agent_provider_plugin_id": row["agent_provider_plugin_id"],
        "model_provider_id": row["model_provider_id"],
        "model_provider_plugin_id": row["model_provider_plugin_id"],
        "model_id": row["model_id"],
        "compaction_provider_id": row["compaction_provider_id"],
        "compaction_provider_plugin_id": row["compaction_provider_plugin_id"],
        "memory_mode": row["memory_mode"],
        "memory_plugin_id": row["memory_plugin_id"],
        "memory_recall_provider_id": row["memory_recall_provider_id"],
        "memory_observe_provider_id": row["memory_observe_provider_id"],
        "memory_scope_id": row["memory_scope_id"],
    }
    if row["family"] == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY:
        document = SequentialAgentRunCompositionPresetDocument(
            **common,
            computer_resource_reference=row["computer_resource_reference"],
        )
    elif row["family"] == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2:
        document = SequentialAgentRunCompositionPresetDocumentV2(
            **common,
            computer_resource_reference=row["computer_resource_reference"],
            image_generation_provider_id=row["image_generation_provider_id"],
            image_generation_provider_plugin_id=(row["image_generation_provider_plugin_id"]),
            image_generation_model_id=row["image_generation_model_id"],
            web_search_provider_id=row["web_search_provider_id"],
            web_search_provider_plugin_id=row["web_search_provider_plugin_id"],
            web_search_model_id=row["web_search_model_id"],
        )
    elif row["family"] == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3:
        document = SequentialAgentRunCompositionPresetDocumentV3(
            **common,
            computer_resource_reference=row["computer_resource_reference"],
            image_generation_provider_id=row["image_generation_provider_id"],
            image_generation_provider_plugin_id=(row["image_generation_provider_plugin_id"]),
            image_generation_model_id=row["image_generation_model_id"],
            web_search_provider_id=row["web_search_provider_id"],
            web_search_provider_plugin_id=row["web_search_provider_plugin_id"],
            web_search_model_id=row["web_search_model_id"],
        )
    elif row["family"] == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4:
        document = SequentialAgentRunCompositionPresetDocumentV4(
            **common,
            computer_resource_reference=row["computer_resource_reference"],
            image_generation_provider_id=row["image_generation_provider_id"],
            image_generation_provider_plugin_id=(row["image_generation_provider_plugin_id"]),
            image_generation_model_id=row["image_generation_model_id"],
            web_search_provider_id=row["web_search_provider_id"],
            web_search_provider_plugin_id=row["web_search_provider_plugin_id"],
            web_search_model_id=row["web_search_model_id"],
        )
    elif row["family"] in {
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
        SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    }:
        function_tools = row["family"] == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        constructor = (
            SequentialAgentRunFunctionToolPresetDocument
            if function_tools
            else SequentialAgentRunCompositionPresetDocumentV5
        )
        document = constructor(
            **common,
            computer_selection_id=ComputerSelectionId(value=row["computer_selection_id"]),
            image_generation_provider_id=row["image_generation_provider_id"],
            image_generation_provider_plugin_id=(row["image_generation_provider_plugin_id"]),
            image_generation_model_id=row["image_generation_model_id"],
            web_search_provider_id=row["web_search_provider_id"],
            web_search_provider_plugin_id=row["web_search_provider_plugin_id"],
            web_search_model_id=row["web_search_model_id"],
            **(
                {
                    "function_tool_bindings": read_function_tool_bindings(
                        connection, row, binding_rows=binding_rows
                    ),
                    "execution_profile": row["function_tool_execution_profile"],
                }
                if function_tools
                else {}
            ),
        )
    else:
        raise SequentialAgentRunCompositionPresetValidationError(
            "stored sequential composition preset family is invalid."
        )
    return SequentialAgentRunCompositionPresetRecord(
        preset_id=row["preset_id"],
        document=document,
        revision=row["revision"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )


def _tool_selection_write_values(
    document: SequentialAgentRunCompositionPresetAnyDocument,
) -> tuple[str | None, ...]:
    if type(document) is SequentialAgentRunCompositionPresetDocument:
        return (None, None, None, None, None, None)
    if type(document) in {
        SequentialAgentRunCompositionPresetDocumentV2,
        SequentialAgentRunCompositionPresetDocumentV3,
        SequentialAgentRunCompositionPresetDocumentV4,
        SequentialAgentRunCompositionPresetDocumentV5,
        SequentialAgentRunFunctionToolPresetDocument,
    }:
        return (
            document.image_generation_provider_id,
            document.image_generation_provider_plugin_id,
            document.image_generation_model_id,
            document.web_search_provider_id,
            document.web_search_provider_plugin_id,
            document.web_search_model_id,
        )
    raise SequentialAgentRunCompositionPresetValidationError(
        "sequential composition preset document family is invalid."
    )


def _computer_selection_write_values(
    document: SequentialAgentRunCompositionPresetAnyDocument,
) -> tuple[str | None, str | None]:
    if type(document) in {
        SequentialAgentRunCompositionPresetDocumentV5,
        SequentialAgentRunFunctionToolPresetDocument,
    }:
        return (None, document.computer_selection_id.value)
    if type(document) in {
        SequentialAgentRunCompositionPresetDocument,
        SequentialAgentRunCompositionPresetDocumentV2,
        SequentialAgentRunCompositionPresetDocumentV3,
        SequentialAgentRunCompositionPresetDocumentV4,
    }:
        return (document.computer_resource_reference, None)
    raise SequentialAgentRunCompositionPresetValidationError(
        "sequential composition preset document family is invalid."
    )


def _function_tool_write_values(document) -> tuple[str | None, str | None]:
    if type(document) is SequentialAgentRunFunctionToolPresetDocument:
        return document.function_tool_bindings.digest, document.execution_profile
    return None, None
