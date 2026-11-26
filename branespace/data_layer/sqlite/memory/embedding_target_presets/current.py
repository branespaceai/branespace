"""Canonical saved-configuration reads on one native SQLite snapshot."""

from contextlib import nullcontext

from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetValidationError as ValidationError,
)
from branespace.kernel.domain.models.embedding_presets import (
    require_embedding_preset_default as require_default,
)
from branespace.kernel.domain.models.embedding_presets import (
    require_embedding_preset_record as require_record,
)
from branespace.kernel.domain.models.embedding_presets import (
    validate_embedding_preset_id as validate_preset_id,
)

_TYPES = tuple(
    "kernel.model.embedding_target_preset." + kind for kind in ("created", "replaced", "deleted")
)
_DEFAULT_TYPES = (
    "kernel.model.embedding_target_preset.default_set",
    "kernel.model.embedding_target_preset.default_cleared",
)


def _snapshot(store):
    connection = store._connection
    return (
        nullcontext()
        if connection.in_transaction
        else sqlite_read_snapshot(connection, transactions=store._transactions)
    )


def _current(store, preset_id):
    events = tuple(
        event_from_row(row)
        for row in store._connection.execute(
            "SELECT * FROM events WHERE json_extract(payload_json,'$.preset_id') = ? "
            "AND event_type IN (?,?,?) ORDER BY sequence DESC LIMIT 2",
            (preset_id, *_TYPES),
        ).fetchall()
    )
    return require_record(store._get_projection(preset_id), events)


def get_current(store, preset_id):
    with _snapshot(store):
        record = _current(store, validate_preset_id(preset_id))
        return record


def list_current(store, *, limit, after_preset_id, include_deleted):
    if type(limit) is not int or not 1 <= limit <= 101 or type(include_deleted) is not bool:
        raise ValidationError("Preset listing bounds are invalid.")
    cursor = "" if after_preset_id is None else validate_preset_id(after_preset_id)
    with _snapshot(store):
        result = []
        while len(result) < limit:
            rows = store._connection.execute(
                "WITH candidates AS (SELECT preset_id FROM model_embedding_target_presets UNION "
                "SELECT json_extract(payload_json,'$.preset_id') FROM events "
                "WHERE event_type IN (?,?,?)) SELECT preset_id FROM candidates "
                "WHERE preset_id > ? OR typeof(preset_id) != 'text' OR preset_id = '' "
                "ORDER BY preset_id LIMIT 101",
                (*_TYPES, cursor),
            ).fetchall()
            if not rows:
                break
            for row in rows:
                cursor = validate_preset_id(row["preset_id"])
                record = _current(store, cursor)
                if record is None:
                    raise ValidationError("Preset inventory lost canonical identity.")
                if include_deleted or record.status.value == "active":
                    result.append(record)
                    if len(result) == limit:
                        break
        return tuple(result)


def get_current_default(store):
    with _snapshot(store):
        row = store._connection.execute(
            "SELECT * FROM events WHERE event_type IN (?,?) ORDER BY sequence DESC LIMIT 1",
            _DEFAULT_TYPES,
        ).fetchone()
        value = require_default(
            store._get_default_projection(), None if row is None else event_from_row(row)
        )
        if value is not None:
            current = _current(store, value.preset_id)
            if current is None or current.status.value != "active":
                raise ValidationError("Preset default has no active canonical target.")
        return value
