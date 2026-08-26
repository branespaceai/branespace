from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetDefault,
    ModelEmbeddingTargetPresetDocument,
    ModelEmbeddingTargetPresetRecord,
    ModelEmbeddingTargetPresetStatus,
    ModelEmbeddingTargetPresetValidationError,
    validate_embedding_preset_id,
    validate_embedding_preset_revision,
    validate_timestamp,
)


class ModelEmbeddingTargetPresetReadError(RuntimeError):
    """Raised when the embedding-target preset projection cannot be read safely."""


class SQLiteModelEmbeddingTargetPresetStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create(
        self,
        *,
        preset_id: str,
        document: ModelEmbeddingTargetPresetDocument,
        revision: str,
        timestamp: str,
    ) -> ModelEmbeddingTargetPresetRecord:
        record = _active_record(
            preset_id=preset_id,
            document=document,
            revision=revision,
            created_at=timestamp,
            updated_at=timestamp,
        )
        self._connection.execute(
            """
            INSERT INTO model_embedding_target_presets (
                preset_id,
                display_name,
                embedding_provider_id,
                embedding_provider_plugin_id,
                embedding_model_id,
                revision,
                status,
                created_at,
                updated_at,
                deleted_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, NULL)
            """,
            _record_write_values(record),
        )
        return self._required_record(record.preset_id)

    def replace(
        self,
        *,
        preset_id: str,
        document: ModelEmbeddingTargetPresetDocument,
        revision: str,
        timestamp: str,
    ) -> ModelEmbeddingTargetPresetRecord:
        current = self._required_record(validate_embedding_preset_id(preset_id))
        record = _active_record(
            preset_id=current.preset_id,
            document=document,
            revision=revision,
            created_at=current.created_at,
            updated_at=timestamp,
        )
        cursor = self._connection.execute(
            """
            UPDATE model_embedding_target_presets
            SET
                display_name = ?,
                embedding_provider_id = ?,
                embedding_provider_plugin_id = ?,
                embedding_model_id = ?,
                revision = ?,
                status = 'active',
                updated_at = ?,
                deleted_at = NULL
            WHERE preset_id = ? AND status = 'active'
            """,
            (
                record.document.display_name,
                record.document.embedding_provider_id,
                record.document.embedding_provider_plugin_id,
                record.document.embedding_model_id,
                record.revision,
                record.updated_at,
                record.preset_id,
            ),
        )
        if cursor.rowcount != 1:
            raise ModelEmbeddingTargetPresetValidationError(
                "active embedding preset was not replaced."
            )
        return self._required_record(record.preset_id)

    def mark_deleted(
        self,
        *,
        preset_id: str,
        revision: str,
        timestamp: str,
    ) -> ModelEmbeddingTargetPresetRecord:
        preset_id = validate_embedding_preset_id(preset_id)
        revision = validate_embedding_preset_revision(revision)
        timestamp = validate_timestamp(timestamp)
        cursor = self._connection.execute(
            """
            UPDATE model_embedding_target_presets
            SET revision = ?, status = 'deleted', updated_at = ?, deleted_at = ?
            WHERE preset_id = ? AND status = 'active'
            """,
            (revision, timestamp, timestamp, preset_id),
        )
        if cursor.rowcount != 1:
            raise ModelEmbeddingTargetPresetValidationError(
                "active embedding preset was not deleted."
            )
        return self._required_record(preset_id)

    def get(self, preset_id: str) -> ModelEmbeddingTargetPresetRecord | None:
        preset_id = validate_embedding_preset_id(preset_id)
        row = self._connection.execute(
            _PRESET_SELECT + " WHERE preset_id = ?",
            (preset_id,),
        ).fetchone()
        return None if row is None else _record_from_row(row)

    def list_records(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
        include_deleted: bool,
    ) -> tuple[ModelEmbeddingTargetPresetRecord, ...]:
        if type(limit) is not int or not 1 <= limit <= 101:
            raise ModelEmbeddingTargetPresetValidationError("limit must be between 1 and 101.")
        after = None if after_preset_id is None else validate_embedding_preset_id(after_preset_id)
        clauses: list[str] = []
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
    ) -> ModelEmbeddingTargetPresetDefault:
        default = ModelEmbeddingTargetPresetDefault(
            preset_id=preset_id,
            preset_revision=preset_revision,
            set_at=timestamp,
        )
        preset = self._required_record(default.preset_id)
        if (
            preset.status is not ModelEmbeddingTargetPresetStatus.ACTIVE
            or preset.revision != default.preset_revision
        ):
            raise ModelEmbeddingTargetPresetValidationError(
                "default embedding preset is not current and active."
            )
        self._connection.execute(
            """
            INSERT INTO model_embedding_target_preset_default (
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
        stored = self.get_default()
        if stored is None:
            raise ModelEmbeddingTargetPresetValidationError(
                "embedding preset default was not persisted."
            )
        return stored

    def get_default(self) -> ModelEmbeddingTargetPresetDefault | None:
        row = self._connection.execute(
            """
            SELECT preset_id, preset_revision, set_at
            FROM model_embedding_target_preset_default
            WHERE singleton = 1
            """
        ).fetchone()
        if row is None:
            return None
        default = ModelEmbeddingTargetPresetDefault(
            preset_id=row["preset_id"],
            preset_revision=row["preset_revision"],
            set_at=row["set_at"],
        )
        preset = self._required_record(default.preset_id)
        if preset.status is not ModelEmbeddingTargetPresetStatus.ACTIVE:
            raise ModelEmbeddingTargetPresetValidationError(
                "embedding preset default references a deleted preset."
            )
        return default

    def clear_default(self) -> None:
        self._connection.execute(
            "DELETE FROM model_embedding_target_preset_default WHERE singleton = 1"
        )

    def _required_record(self, preset_id: str) -> ModelEmbeddingTargetPresetRecord:
        record = self.get(preset_id)
        if record is None:
            raise ModelEmbeddingTargetPresetValidationError("embedding preset was not persisted.")
        return record


def read_model_embedding_target_presets(
    path: Path,
    *,
    limit: int,
    after_preset_id: str | None = None,
    include_deleted: bool = False,
) -> tuple[ModelEmbeddingTargetPresetRecord, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteModelEmbeddingTargetPresetStore(connection).list_records(
                limit=limit,
                after_preset_id=after_preset_id,
                include_deleted=include_deleted,
            )
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetReadError(
            "embedding preset registry could not be read."
        ) from exc


def read_model_embedding_target_preset(
    path: Path,
    *,
    preset_id: str,
) -> ModelEmbeddingTargetPresetRecord | None:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteModelEmbeddingTargetPresetStore(connection).get(preset_id)
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetReadError("embedding preset could not be read.") from exc


def read_model_embedding_target_preset_default(
    path: Path,
) -> ModelEmbeddingTargetPresetDefault | None:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteModelEmbeddingTargetPresetStore(connection).get_default()
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetReadError(
            "embedding preset default could not be read."
        ) from exc


_PRESET_SELECT = """
SELECT
    preset_id,
    display_name,
    embedding_provider_id,
    embedding_provider_plugin_id,
    embedding_model_id,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
FROM model_embedding_target_presets
"""


def _active_record(
    *,
    preset_id: str,
    document: ModelEmbeddingTargetPresetDocument,
    revision: str,
    created_at: str,
    updated_at: str,
) -> ModelEmbeddingTargetPresetRecord:
    return ModelEmbeddingTargetPresetRecord(
        preset_id=preset_id,
        document=document,
        revision=revision,
        status=ModelEmbeddingTargetPresetStatus.ACTIVE,
        created_at=created_at,
        updated_at=updated_at,
    )


def _record_write_values(record: ModelEmbeddingTargetPresetRecord) -> tuple[str, ...]:
    return (
        record.preset_id,
        record.document.display_name,
        record.document.embedding_provider_id,
        record.document.embedding_provider_plugin_id,
        record.document.embedding_model_id,
        record.revision,
        record.created_at,
        record.updated_at,
    )


def _record_from_row(row: sqlite3.Row) -> ModelEmbeddingTargetPresetRecord:
    return ModelEmbeddingTargetPresetRecord(
        preset_id=row["preset_id"],
        document=ModelEmbeddingTargetPresetDocument(
            display_name=row["display_name"],
            embedding_provider_id=row["embedding_provider_id"],
            embedding_provider_plugin_id=row["embedding_provider_plugin_id"],
            embedding_model_id=row["embedding_model_id"],
        ),
        revision=row["revision"],
        status=ModelEmbeddingTargetPresetStatus(row["status"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )
