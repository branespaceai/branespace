"""Canonical embedding targets and pinned defaults in native Oracle snapshots."""

from contextlib import contextmanager
from dataclasses import asdict

from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.substrate.events import _event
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

_TABLE = "model_embedding_target_presets"
_DEFAULT = "model_embedding_target_preset_default"
_COLUMNS = tuple(ModelEmbeddingTargetPresetDocument.__dataclass_fields__)
_KINDS = {
    kind: "kernel.model.embedding_target_preset." + kind
    for kind in ("created", "replaced", "deleted")
}
_IDENTITY = "JSON_VALUE(payload_json, '$.preset_id' RETURNING VARCHAR2(45) NULL ON ERROR)"
_KEY = (
    "CASE WHEN JSON_EXISTS(payload_json, '$?(@.preset_id.type() == \"string\")') "
    f"AND REGEXP_LIKE({_IDENTITY}, '^embed_preset_[0-9a-f]{{32}}$', 'c') THEN {_IDENTITY} END"
)


class OracleModelEmbeddingTargetPresetStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    @contextmanager
    def _snapshot(self):
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            yield

    def _projection(self, preset_id):
        value = row(
            self._connection,
            f"SELECT * FROM {_TABLE} WHERE preset_id=:preset_id",
            {"preset_id": validate_embedding_preset_id(preset_id)},
        )
        return None if value is None else _record(value)

    def _required(self, preset_id):
        value = self._projection(preset_id)
        if value is None:
            raise ModelEmbeddingTargetPresetValidationError(
                "Embedding preset projection is unavailable."
            )
        return value

    def _current(self, preset_id):
        values = rows(
            self._connection,
            "SELECT * FROM events WHERE event_type IN (:created,:replaced,:deleted) "
            "AND JSON_EXISTS(payload_json, '$?(@.preset_id.type() == \"string\" && @.preset_id == $identity)' "
            'PASSING :preset_id AS "identity") ORDER BY sequence DESC FETCH FIRST 2 ROWS ONLY',
            _KINDS | {"preset_id": validate_embedding_preset_id(preset_id)},
        )
        return require_embedding_preset_record(
            self._projection(preset_id), tuple(_event(value) for value in values)
        )

    def get(self, preset_id):
        with self._snapshot():
            return self._current(preset_id)

    def list_records(self, *, limit, after_preset_id, include_deleted):
        if type(limit) is not int or not 1 <= limit <= 101 or type(include_deleted) is not bool:
            raise ModelEmbeddingTargetPresetValidationError("Preset listing bounds are invalid.")
        cursor = None if after_preset_id is None else validate_embedding_preset_id(after_preset_id)
        with self._snapshot():
            result = []
            while len(result) < limit:
                candidates = rows(
                    self._connection,
                    f"WITH candidates AS (SELECT preset_id FROM {_TABLE} UNION "
                    f"SELECT {_KEY} AS preset_id FROM events WHERE event_type IN (:created,:replaced,:deleted)) "
                    "SELECT preset_id FROM candidates WHERE :after_id IS NULL "
                    "OR preset_id COLLATE BINARY>:after_id OR preset_id IS NULL "
                    "ORDER BY preset_id COLLATE BINARY NULLS FIRST FETCH FIRST 101 ROWS ONLY",
                    _KINDS | {"after_id": cursor},
                )
                if not candidates:
                    break
                for candidate in candidates:
                    cursor = validate_embedding_preset_id(candidate["preset_id"])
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
        execute(
            self._connection,
            f"INSERT INTO {_TABLE} (preset_id,"
            + ",".join(_COLUMNS)
            + ",revision,status,created_at,updated_at,deleted_at) VALUES (:preset_id,"
            + ",".join(":" + name for name in _COLUMNS)
            + ",:revision,'active',:timestamp,:timestamp,NULL)",
            asdict(record.document)
            | {
                "preset_id": record.preset_id,
                "revision": record.revision,
                "timestamp": record.created_at,
            },
        )
        return self._required(record.preset_id)

    def replace(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        previous = self._required(preset_id)
        record = _active(preset_id, document, revision, previous.created_at, timestamp)
        changed = execute(
            self._connection,
            f"UPDATE {_TABLE} SET "
            + ",".join(f"{name}=:{name}" for name in _COLUMNS)
            + ",revision=:revision,updated_at=:timestamp WHERE preset_id=:preset_id AND status='active'",
            asdict(record.document)
            | {
                "preset_id": record.preset_id,
                "revision": record.revision,
                "timestamp": record.updated_at,
            },
        )
        if changed != 1:
            raise ModelEmbeddingTargetPresetValidationError(
                "Active embedding preset was not replaced."
            )
        return self._required(record.preset_id)

    def mark_deleted(self, *, preset_id, revision, timestamp):
        self._transactions.require_writable(self._connection)
        previous = self._required(preset_id)
        record = ModelEmbeddingTargetPresetRecord(
            preset_id,
            previous.document,
            revision,
            ModelEmbeddingTargetPresetStatus.DELETED,
            previous.created_at,
            timestamp,
            timestamp,
        )
        changed = execute(
            self._connection,
            f"UPDATE {_TABLE} SET revision=:revision,status='deleted',updated_at=:timestamp,deleted_at=:timestamp "
            "WHERE preset_id=:preset_id AND status='active'",
            {
                "preset_id": record.preset_id,
                "revision": record.revision,
                "timestamp": record.updated_at,
            },
        )
        if changed != 1:
            raise ModelEmbeddingTargetPresetValidationError(
                "Active embedding preset was not deleted."
            )
        return self._required(record.preset_id)

    def _default_projection(self):
        value = row(
            self._connection,
            f"SELECT preset_id,preset_revision,set_at FROM {_DEFAULT} WHERE singleton=1",
        )
        return None if value is None else ModelEmbeddingTargetPresetDefault(**value)

    def get_default(self):
        with self._snapshot():
            fact = row(
                self._connection,
                "SELECT * FROM events WHERE event_type IN (:set_kind,:clear_kind) "
                "ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY",
                {
                    "set_kind": "kernel.model.embedding_target_preset.default_set",
                    "clear_kind": "kernel.model.embedding_target_preset.default_cleared",
                },
            )
            value = require_embedding_preset_default(
                self._default_projection(), None if fact is None else _event(fact)
            )
            if value is not None:
                current = self._current(value.preset_id)
                if current is None or current.status is not ModelEmbeddingTargetPresetStatus.ACTIVE:
                    raise ModelEmbeddingTargetPresetValidationError(
                        "Default has no active canonical target."
                    )
            return value

    def set_default(self, *, preset_id, preset_revision, timestamp):
        self._transactions.require_writable(self._connection)
        value = ModelEmbeddingTargetPresetDefault(preset_id, preset_revision, timestamp)
        current = self._required(value.preset_id)
        if (
            current.status is not ModelEmbeddingTargetPresetStatus.ACTIVE
            or current.revision != value.preset_revision
        ):
            raise ModelEmbeddingTargetPresetValidationError(
                "Default embedding preset is not current and active."
            )
        values = asdict(value)
        if (
            execute(
                self._connection,
                f"UPDATE {_DEFAULT} SET preset_id=:preset_id,preset_revision=:preset_revision,set_at=:set_at "
                "WHERE singleton=1",
                values,
            )
            == 0
        ):
            execute(
                self._connection,
                f"INSERT INTO {_DEFAULT} (singleton,preset_id,preset_revision,set_at) "
                "VALUES (1,:preset_id,:preset_revision,:set_at)",
                values,
            )
        return self._default_projection()

    def clear_default(self):
        self._transactions.require_writable(self._connection)
        execute(self._connection, f"DELETE FROM {_DEFAULT} WHERE singleton=1")


def _active(preset_id, document, revision, created_at, updated_at):
    return ModelEmbeddingTargetPresetRecord(
        preset_id,
        document,
        revision,
        ModelEmbeddingTargetPresetStatus.ACTIVE,
        created_at,
        updated_at,
    )


def _record(value):
    return ModelEmbeddingTargetPresetRecord(
        **{
            name: value[name]
            for name in (
                "preset_id",
                "revision",
                "status",
                "created_at",
                "updated_at",
                "deleted_at",
            )
        },
        document=ModelEmbeddingTargetPresetDocument(**{name: value[name] for name in _COLUMNS}),
    )
