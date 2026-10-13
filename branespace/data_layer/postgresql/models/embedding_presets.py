"""Closed embedding target presets on one native PostgreSQL session."""

from contextlib import nullcontext

from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.substrate.events import _event
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetDefault,
    ModelEmbeddingTargetPresetDocument,
    ModelEmbeddingTargetPresetRecord,
    ModelEmbeddingTargetPresetStatus,
    ModelEmbeddingTargetPresetValidationError,
    require_embedding_preset_default,
    require_embedding_preset_record,
    validate_embedding_preset_id,
)

_TYPES = tuple(
    "kernel.model.embedding_target_preset." + kind for kind in ("created", "replaced", "deleted")
)
_DEFAULT_TYPES = (
    "kernel.model.embedding_target_preset.default_set",
    "kernel.model.embedding_target_preset.default_cleared",
)


class PostgreSQLModelEmbeddingTargetPresetStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def _snapshot(self):
        return (
            postgresql_read_snapshot(self._connection)
            if self._connection.info.transaction_status == TransactionStatus.IDLE
            else nullcontext()
        )

    def _projection(self, preset_id):
        row = self._connection.execute(
            "SELECT * FROM model_embedding_target_presets WHERE preset_id = %s",
            (validate_embedding_preset_id(preset_id),),
        ).fetchone()
        return None if row is None else _record(row)

    def _required(self, preset_id):
        value = self._projection(preset_id)
        if value is None:
            raise ModelEmbeddingTargetPresetValidationError(
                "Embedding preset projection is unavailable."
            )
        return value

    def _current(self, preset_id):
        events = tuple(
            _event(row)
            for row in self._connection.execute(
                "SELECT * FROM events WHERE (payload_json::jsonb->>'preset_id') COLLATE \"C\" = %s "
                "AND event_type IN (%s,%s,%s) ORDER BY sequence DESC LIMIT 2",
                (validate_embedding_preset_id(preset_id), *_TYPES),
            ).fetchall()
        )
        return require_embedding_preset_record(self._projection(preset_id), events)

    def get(self, preset_id):
        with self._snapshot():
            return self._current(preset_id)

    def list_records(self, *, limit, after_preset_id, include_deleted):
        if type(limit) is not int or not 1 <= limit <= 101 or type(include_deleted) is not bool:
            raise ModelEmbeddingTargetPresetValidationError("Preset listing bounds are invalid.")
        cursor = "" if after_preset_id is None else validate_embedding_preset_id(after_preset_id)
        with self._snapshot():
            result = []
            while len(result) < limit:
                rows = self._connection.execute(
                    "WITH candidates AS (SELECT preset_id FROM model_embedding_target_presets UNION "
                    "SELECT (payload_json::jsonb->>'preset_id') COLLATE \"C\" FROM events "
                    "WHERE event_type IN (%s,%s,%s)) SELECT preset_id FROM candidates "
                    "WHERE preset_id > %s OR preset_id IS NULL OR preset_id = '' ORDER BY preset_id LIMIT 101",
                    (*_TYPES, cursor),
                ).fetchall()
                if not rows:
                    break
                for row in rows:
                    cursor = validate_embedding_preset_id(row["preset_id"])
                    record = self._current(cursor)
                    if record is None:
                        raise ModelEmbeddingTargetPresetValidationError(
                            "Preset inventory lost canonical identity."
                        )
                    if include_deleted or record.status is ModelEmbeddingTargetPresetStatus.ACTIVE:
                        result.append(record)
                        if len(result) == limit:
                            break
            return tuple(result)

    def create(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        record = _active(preset_id, document, revision, timestamp, timestamp)
        self._connection.execute(
            "INSERT INTO model_embedding_target_presets (preset_id,display_name,embedding_provider_id,"
            "embedding_provider_plugin_id,embedding_model_id,revision,status,created_at,updated_at,deleted_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,'active',%s,%s,NULL)",
            (
                record.preset_id,
                *_document_values(record.document),
                record.revision,
                record.created_at,
                record.updated_at,
            ),
        )
        return self._required(record.preset_id)

    def replace(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        current = self._required(preset_id)
        record = _active(preset_id, document, revision, current.created_at, timestamp)
        cursor = self._connection.execute(
            "UPDATE model_embedding_target_presets SET display_name=%s,embedding_provider_id=%s,"
            "embedding_provider_plugin_id=%s,embedding_model_id=%s,revision=%s,updated_at=%s "
            "WHERE preset_id=%s AND status='active'",
            (
                *_document_values(record.document),
                record.revision,
                record.updated_at,
                record.preset_id,
            ),
        )
        if cursor.rowcount != 1:
            raise ModelEmbeddingTargetPresetValidationError(
                "Active embedding preset was not replaced."
            )
        return self._required(record.preset_id)

    def mark_deleted(self, *, preset_id, revision, timestamp):
        self._transactions.require_writable(self._connection)
        current = self._required(preset_id)
        record = ModelEmbeddingTargetPresetRecord(
            preset_id=preset_id,
            document=current.document,
            revision=revision,
            status=ModelEmbeddingTargetPresetStatus.DELETED,
            created_at=current.created_at,
            updated_at=timestamp,
            deleted_at=timestamp,
        )
        cursor = self._connection.execute(
            "UPDATE model_embedding_target_presets SET revision=%s,status='deleted',updated_at=%s,deleted_at=%s "
            "WHERE preset_id=%s AND status='active'",
            (record.revision, record.updated_at, record.deleted_at, record.preset_id),
        )
        if cursor.rowcount != 1:
            raise ModelEmbeddingTargetPresetValidationError(
                "Active embedding preset was not deleted."
            )
        return self._required(preset_id)

    def _default_projection(self):
        row = self._connection.execute(
            "SELECT preset_id,preset_revision,set_at FROM model_embedding_target_preset_default WHERE singleton=1"
        ).fetchone()
        return None if row is None else ModelEmbeddingTargetPresetDefault(**row)

    def get_default(self):
        with self._snapshot():
            row = self._connection.execute(
                "SELECT * FROM events WHERE event_type IN (%s,%s) ORDER BY sequence DESC LIMIT 1",
                _DEFAULT_TYPES,
            ).fetchone()
            value = require_embedding_preset_default(
                self._default_projection(), None if row is None else _event(row)
            )
            if value is not None:
                record = self._current(value.preset_id)
                if record is None or record.status is not ModelEmbeddingTargetPresetStatus.ACTIVE:
                    raise ModelEmbeddingTargetPresetValidationError(
                        "Preset default has no active canonical target."
                    )
            return value

    def set_default(self, *, preset_id, preset_revision, timestamp):
        self._transactions.require_writable(self._connection)
        value = ModelEmbeddingTargetPresetDefault(preset_id, preset_revision, timestamp)
        record = self._required(preset_id)
        if (
            record.status is not ModelEmbeddingTargetPresetStatus.ACTIVE
            or record.revision != preset_revision
        ):
            raise ModelEmbeddingTargetPresetValidationError(
                "Preset default target is not current and active."
            )
        self._connection.execute(
            "INSERT INTO model_embedding_target_preset_default (singleton,preset_id,preset_revision,set_at) "
            "VALUES (1,%s,%s,%s) ON CONFLICT(singleton) DO UPDATE SET preset_id=excluded.preset_id,"
            "preset_revision=excluded.preset_revision,set_at=excluded.set_at",
            (value.preset_id, value.preset_revision, value.set_at),
        )
        return self._default_projection()

    def clear_default(self):
        self._transactions.require_writable(self._connection)
        self._connection.execute(
            "DELETE FROM model_embedding_target_preset_default WHERE singleton=1"
        )


def _document_values(document):
    return (
        document.display_name,
        document.embedding_provider_id,
        document.embedding_provider_plugin_id,
        document.embedding_model_id,
    )


def _active(preset_id, document, revision, created_at, updated_at):
    return ModelEmbeddingTargetPresetRecord(
        preset_id,
        document,
        revision,
        ModelEmbeddingTargetPresetStatus.ACTIVE,
        created_at,
        updated_at,
    )


def _record(row):
    return ModelEmbeddingTargetPresetRecord(
        preset_id=row["preset_id"],
        document=ModelEmbeddingTargetPresetDocument(
            **{
                key: row[key]
                for key in (
                    "display_name",
                    "embedding_provider_id",
                    "embedding_provider_plugin_id",
                    "embedding_model_id",
                )
            }
        ),
        revision=row["revision"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )
