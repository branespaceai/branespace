from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
    read_stored_event,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
    AgentRunCompositionPresetStatus,
    AgentRunCompositionPresetValidationError,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)


class AgentRunCompositionPresetReadError(RuntimeError):
    """Raised when the family-specific preset projection cannot be read safely."""


class SQLiteAgentRunCompositionPresetStore:
    def __init__(self, connection: sqlite3.Connection, transactions=None) -> None:
        self._connection = connection
        self._transactions = transactions

    def create(
        self,
        *,
        preset_id: str,
        document: AgentRunCompositionPresetDocument,
        revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetRecord:
        record = _active_record(
            preset_id=preset_id,
            document=document,
            revision=revision,
            created_at=timestamp,
            updated_at=timestamp,
        )
        self._connection.execute(
            """
            INSERT INTO agent_run_model_only_composition_presets (
                preset_id,
                display_name,
                agent_provider_id,
                agent_provider_plugin_id,
                model_provider_id,
                model_provider_plugin_id,
                model_id,
                compaction_provider_id,
                compaction_provider_plugin_id,
                revision,
                status,
                created_at,
                updated_at,
                deleted_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, NULL)
            """,
            _record_write_values(record),
        )
        return self._required_record(record.preset_id)

    def replace(
        self,
        *,
        preset_id: str,
        document: AgentRunCompositionPresetDocument,
        revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetRecord:
        current = self._required_record(validate_preset_id(preset_id))
        record = _active_record(
            preset_id=current.preset_id,
            document=document,
            revision=revision,
            created_at=current.created_at,
            updated_at=timestamp,
        )
        cursor = self._connection.execute(
            """
            UPDATE agent_run_model_only_composition_presets
            SET
                display_name = ?,
                agent_provider_id = ?,
                agent_provider_plugin_id = ?,
                model_provider_id = ?,
                model_provider_plugin_id = ?,
                model_id = ?,
                compaction_provider_id = ?,
                compaction_provider_plugin_id = ?,
                revision = ?,
                status = 'active',
                updated_at = ?,
                deleted_at = NULL
            WHERE preset_id = ? AND status = 'active'
            """,
            (
                record.document.display_name,
                record.document.agent_provider_id,
                record.document.agent_provider_plugin_id,
                record.document.model_provider_id,
                record.document.model_provider_plugin_id,
                record.document.model_id,
                record.document.compaction_provider_id,
                record.document.compaction_provider_plugin_id,
                record.revision,
                record.updated_at,
                record.preset_id,
            ),
        )
        if cursor.rowcount != 1:
            raise AgentRunCompositionPresetValidationError(
                "active composition preset was not replaced."
            )
        return self._required_record(record.preset_id)

    def mark_deleted(
        self,
        *,
        preset_id: str,
        revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetRecord:
        preset_id = validate_preset_id(preset_id)
        revision = validate_preset_revision(revision)
        timestamp = validate_timestamp(timestamp)
        cursor = self._connection.execute(
            """
            UPDATE agent_run_model_only_composition_presets
            SET
                revision = ?,
                status = 'deleted',
                updated_at = ?,
                deleted_at = ?
            WHERE preset_id = ? AND status = 'active'
            """,
            (revision, timestamp, timestamp, preset_id),
        )
        if cursor.rowcount != 1:
            raise AgentRunCompositionPresetValidationError(
                "active composition preset was not deleted."
            )
        return self._required_record(preset_id)

    def get(self, preset_id: str) -> AgentRunCompositionPresetRecord | None:
        from branespace.data_layer.common.agent_custody.currentness.profiles import (
            admitted_preset_projection,
        )

        preset_id = validate_preset_id(preset_id)
        observed = admitted_preset_projection(self, preset_id, _record_from_row)
        if observed is not NotImplemented:
            return observed
        row = self._connection.execute(
            _PRESET_SELECT + " WHERE preset_id = ?",
            (preset_id,),
        ).fetchone()
        return None if row is None else _record_from_row(row)

    def get_with_latest_event(self, preset_id):
        from branespace.data_layer.common.agent_custody.currentness.profiles import (
            model_preset_with_event,
        )

        return model_preset_with_event(
            self,
            preset_id,
            dialect="sqlite",
            head=_LATEST_PRESET_EVENT,
            kinds=_MUTATION_TYPES,
            projection=_record_from_row,
            event=read_stored_event,
            readers=_MODEL_PRESET_READERS,
        )

    def latest_event(self, preset_id):
        row = self._connection.execute(
            _LATEST_PRESET_EVENT,
            (*_MUTATION_TYPES, validate_preset_id(preset_id)),
        ).fetchone()
        return None if row is None else read_stored_event(row)

    def list_latest_events(self, *, limit, after_preset_id):
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentRunCompositionPresetValidationError("limit must be between 1 and 101.")
        after = "" if after_preset_id is None else validate_preset_id(after_preset_id)
        rows = self._connection.execute(
            """WITH heads AS (
                SELECT id, json_extract(payload_json, '$.preset_id') AS preset_id,
                    ROW_NUMBER() OVER (
                        PARTITION BY json_extract(payload_json, '$.preset_id') ORDER BY sequence DESC
                    ) AS position
                FROM events WHERE event_type IN (?, ?, ?)
            ) SELECT e.* FROM heads h JOIN events e ON e.id=h.id
              WHERE h.position=1 AND h.preset_id > ? ORDER BY h.preset_id LIMIT ?""",
            (*_MUTATION_TYPES, after, limit),
        ).fetchall()
        return tuple(read_stored_event(row) for row in rows)

    def list_records(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
        include_deleted: bool,
    ) -> tuple[AgentRunCompositionPresetRecord, ...]:
        # Query adapters request one look-ahead row for keyset pagination.
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentRunCompositionPresetValidationError("limit must be between 1 and 101.")
        after = None if after_preset_id is None else validate_preset_id(after_preset_id)
        clauses = []
        values: list[object] = []
        if not include_deleted:
            clauses.append("status = 'active'")
        if after is not None:
            clauses.append("preset_id > ?")
            values.append(after)
        where = "" if not clauses else " WHERE " + " AND ".join(clauses)
        rows = self._connection.execute(
            _PRESET_SELECT + where + " ORDER BY preset_id LIMIT ?",
            (*values, limit),
        ).fetchall()
        return tuple(_record_from_row(row) for row in rows)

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
            raise AgentRunCompositionPresetValidationError(
                "default composition preset is not current and active."
            )
        self._connection.execute(
            """
            INSERT INTO agent_run_model_only_composition_preset_default (
                singleton,
                preset_id,
                preset_revision,
                set_at
            )
            VALUES (1, ?, ?, ?)
            ON CONFLICT(singleton) DO UPDATE SET
                preset_id = excluded.preset_id,
                preset_revision = excluded.preset_revision,
                set_at = excluded.set_at
            """,
            (default.preset_id, default.preset_revision, default.set_at),
        )
        stored = self.get_default()
        if stored is None:
            raise AgentRunCompositionPresetValidationError(
                "composition preset default was not persisted."
            )
        return stored

    def get_default(self) -> AgentRunCompositionPresetDefault | None:
        row = self._connection.execute(
            """
            SELECT preset_id, preset_revision, set_at
            FROM agent_run_model_only_composition_preset_default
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
        preset = self._required_record(default.preset_id)
        if preset.status is not AgentRunCompositionPresetStatus.ACTIVE:
            raise AgentRunCompositionPresetValidationError(
                "composition preset default references a deleted preset."
            )
        return default

    def clear_default(self) -> None:
        self._connection.execute(
            "DELETE FROM agent_run_model_only_composition_preset_default WHERE singleton = 1"
        )

    def _required_record(self, preset_id: str) -> AgentRunCompositionPresetRecord:
        record = self.get(preset_id)
        if record is None:
            raise AgentRunCompositionPresetValidationError("composition preset was not persisted.")
        return record


def read_agent_run_composition_presets(
    path: Path,
    *,
    limit: int,
    after_preset_id: str | None = None,
    include_deleted: bool = False,
) -> tuple[AgentRunCompositionPresetRecord, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteAgentRunCompositionPresetStore(connection).list_records(
                limit=limit,
                after_preset_id=after_preset_id,
                include_deleted=include_deleted,
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError, AgentRunCompositionPresetValidationError) as exc:
        raise AgentRunCompositionPresetReadError(
            "composition preset registry could not be read."
        ) from exc


def read_agent_run_composition_preset(
    path: Path,
    *,
    preset_id: str,
) -> AgentRunCompositionPresetRecord | None:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteAgentRunCompositionPresetStore(connection).get(preset_id)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError, AgentRunCompositionPresetValidationError) as exc:
        raise AgentRunCompositionPresetReadError("composition preset could not be read.") from exc


def read_agent_run_composition_preset_default(
    path: Path,
) -> AgentRunCompositionPresetDefault | None:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteAgentRunCompositionPresetStore(connection).get_default()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError, AgentRunCompositionPresetValidationError) as exc:
        raise AgentRunCompositionPresetReadError(
            "composition preset default could not be read."
        ) from exc


_PRESET_SELECT = """
SELECT
    preset_id,
    display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    compaction_provider_id,
    compaction_provider_plugin_id,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
FROM agent_run_model_only_composition_presets
"""


def _active_record(
    *,
    preset_id: str,
    document: AgentRunCompositionPresetDocument,
    revision: str,
    created_at: str,
    updated_at: str,
) -> AgentRunCompositionPresetRecord:
    return AgentRunCompositionPresetRecord(
        preset_id=preset_id,
        document=document,
        revision=revision,
        status=AgentRunCompositionPresetStatus.ACTIVE,
        created_at=created_at,
        updated_at=updated_at,
    )


def _record_write_values(record: AgentRunCompositionPresetRecord) -> tuple[str, ...]:
    return (
        record.preset_id,
        record.document.display_name,
        record.document.agent_provider_id,
        record.document.agent_provider_plugin_id,
        record.document.model_provider_id,
        record.document.model_provider_plugin_id,
        record.document.model_id,
        record.document.compaction_provider_id,
        record.document.compaction_provider_plugin_id,
        record.revision,
        record.created_at,
        record.updated_at,
    )


def _record_from_row(row: sqlite3.Row) -> AgentRunCompositionPresetRecord:
    return AgentRunCompositionPresetRecord(
        preset_id=row["preset_id"],
        document=AgentRunCompositionPresetDocument(
            display_name=row["display_name"],
            agent_provider_id=row["agent_provider_id"],
            agent_provider_plugin_id=row["agent_provider_plugin_id"],
            model_provider_id=row["model_provider_id"],
            model_provider_plugin_id=row["model_provider_plugin_id"],
            model_id=row["model_id"],
            compaction_provider_id=row["compaction_provider_id"],
            compaction_provider_plugin_id=row["compaction_provider_plugin_id"],
        ),
        revision=row["revision"],
        status=AgentRunCompositionPresetStatus(row["status"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )


_MUTATION_TYPES = (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
)


_MODEL_PRESET_READERS = (
    SQLiteAgentRunCompositionPresetStore.get,
    SQLiteAgentRunCompositionPresetStore.latest_event,
)
_LATEST_PRESET_EVENT = (
    "SELECT * FROM events WHERE event_type IN (?, ?, ?) "
    """AND json_extract(payload_json, '$.preset_id') = ? ORDER BY sequence DESC LIMIT 1"""
)
