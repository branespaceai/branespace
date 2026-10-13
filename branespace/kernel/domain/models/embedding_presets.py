from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.events import validate_payload

MODEL_EMBEDDING_TARGET_PRESET_FAMILY = "model.embedding_target_preset.v1"
MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE = "kernel.model.embedding_target_presets"
MODEL_EMBEDDING_TARGET_PRESET_CREATED_EVENT_TYPE = "kernel.model.embedding_target_preset.created"
MODEL_EMBEDDING_TARGET_PRESET_REPLACED_EVENT_TYPE = "kernel.model.embedding_target_preset.replaced"
MODEL_EMBEDDING_TARGET_PRESET_DELETED_EVENT_TYPE = "kernel.model.embedding_target_preset.deleted"
MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_SET_EVENT_TYPE = (
    "kernel.model.embedding_target_preset.default_set"
)
MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_CLEARED_EVENT_TYPE = (
    "kernel.model.embedding_target_preset.default_cleared"
)

EMBEDDING_PRESET_ID_PATTERN = re.compile(r"^embed_preset_[0-9a-f]{32}$")
EMBEDDING_PRESET_REVISION_PATTERN = re.compile(r"^rev_[0-9a-f]{32}$")
TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$"
)
MAX_DISPLAY_NAME_BYTES = 128
MAX_SELECTION_BYTES = 255
ALLOWED_COMMAND_ORIGINS = frozenset({LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN})


class ModelEmbeddingTargetPresetStatus(StrEnum):
    ACTIVE = "active"
    DELETED = "deleted"


class ModelEmbeddingTargetPresetValidationError(ValueError):
    """Raised when an embedding-target preset violates its closed contract."""


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetDocument:
    display_name: str
    embedding_provider_id: str
    embedding_provider_plugin_id: str
    embedding_model_id: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "display_name",
            _bounded_text("display_name", self.display_name, MAX_DISPLAY_NAME_BYTES),
        )
        for field_name in (
            "embedding_provider_id",
            "embedding_provider_plugin_id",
            "embedding_model_id",
        ):
            object.__setattr__(
                self,
                field_name,
                _bounded_text(field_name, getattr(self, field_name), MAX_SELECTION_BYTES),
            )


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetRecord:
    preset_id: str
    document: ModelEmbeddingTargetPresetDocument
    revision: str
    status: ModelEmbeddingTargetPresetStatus
    created_at: str
    updated_at: str
    deleted_at: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "preset_id", validate_embedding_preset_id(self.preset_id))
        if not isinstance(self.document, ModelEmbeddingTargetPresetDocument):
            raise ModelEmbeddingTargetPresetValidationError(
                "document must be a ModelEmbeddingTargetPresetDocument."
            )
        object.__setattr__(
            self,
            "revision",
            validate_embedding_preset_revision(self.revision),
        )
        try:
            status = ModelEmbeddingTargetPresetStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise ModelEmbeddingTargetPresetValidationError("status is invalid.") from exc
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "created_at", validate_timestamp(self.created_at))
        object.__setattr__(self, "updated_at", validate_timestamp(self.updated_at))
        if self.updated_at < self.created_at:
            raise ModelEmbeddingTargetPresetValidationError(
                "updated_at must not precede created_at."
            )
        if status is ModelEmbeddingTargetPresetStatus.ACTIVE:
            if self.deleted_at is not None:
                raise ModelEmbeddingTargetPresetValidationError(
                    "active preset must not have deleted_at."
                )
        else:
            deleted_at = validate_timestamp(self.deleted_at)
            if deleted_at < self.created_at:
                raise ModelEmbeddingTargetPresetValidationError(
                    "deleted_at must not precede created_at."
                )
            object.__setattr__(self, "deleted_at", deleted_at)


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetDefault:
    preset_id: str
    preset_revision: str
    set_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "preset_id", validate_embedding_preset_id(self.preset_id))
        object.__setattr__(
            self,
            "preset_revision",
            validate_embedding_preset_revision(self.preset_revision),
        )
        object.__setattr__(self, "set_at", validate_timestamp(self.set_at))


def new_embedding_preset_id() -> str:
    return "embed_preset_" + uuid.uuid4().hex


def new_embedding_preset_revision() -> str:
    return "rev_" + uuid.uuid4().hex


def validate_embedding_preset_id(value: Any) -> str:
    if not isinstance(value, str) or EMBEDDING_PRESET_ID_PATTERN.fullmatch(value) is None:
        raise ModelEmbeddingTargetPresetValidationError(
            "preset_id must use embed_preset_ plus 32 lowercase hex chars."
        )
    return value


def validate_embedding_preset_revision(value: Any) -> str:
    if not isinstance(value, str) or EMBEDDING_PRESET_REVISION_PATTERN.fullmatch(value) is None:
        raise ModelEmbeddingTargetPresetValidationError(
            "revision must use rev_ plus 32 lowercase hex chars."
        )
    return value


def validate_timestamp(value: Any) -> str:
    if not isinstance(value, str) or TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise ModelEmbeddingTargetPresetValidationError(
            "timestamp must be canonical UTC milliseconds."
        )
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise ModelEmbeddingTargetPresetValidationError(
            "timestamp must be canonical UTC milliseconds."
        ) from exc
    return value


def validate_command_origin(value: Any) -> str:
    if not isinstance(value, str) or value not in ALLOWED_COMMAND_ORIGINS:
        raise ModelEmbeddingTargetPresetValidationError("command_origin is not supported.")
    return value


def embedding_preset_snapshot_payload(
    record: ModelEmbeddingTargetPresetRecord,
    *,
    command_origin: str,
) -> Mapping[str, Any]:
    if record.status is not ModelEmbeddingTargetPresetStatus.ACTIVE:
        raise ModelEmbeddingTargetPresetValidationError("snapshot event requires an active preset.")
    document = record.document
    return _event_payload(
        {
            "family": MODEL_EMBEDDING_TARGET_PRESET_FAMILY,
            "preset_id": record.preset_id,
            "display_name": document.display_name,
            "embedding_provider_id": document.embedding_provider_id,
            "embedding_provider_plugin_id": document.embedding_provider_plugin_id,
            "embedding_model_id": document.embedding_model_id,
            "revision": record.revision,
            "status": record.status.value,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "deleted_at": None,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def embedding_preset_deleted_payload(
    record: ModelEmbeddingTargetPresetRecord,
    *,
    previous_revision: str,
    command_origin: str,
) -> Mapping[str, Any]:
    if record.status is not ModelEmbeddingTargetPresetStatus.DELETED:
        raise ModelEmbeddingTargetPresetValidationError("deleted event requires a deleted preset.")
    return _event_payload(
        {
            "family": MODEL_EMBEDDING_TARGET_PRESET_FAMILY,
            "preset_id": record.preset_id,
            "previous_revision": validate_embedding_preset_revision(previous_revision),
            "revision": record.revision,
            "deleted_at": record.deleted_at,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def embedding_preset_default_set_payload(
    default: ModelEmbeddingTargetPresetDefault,
    *,
    command_origin: str,
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": MODEL_EMBEDDING_TARGET_PRESET_FAMILY,
            "preset_id": default.preset_id,
            "preset_revision": default.preset_revision,
            "set_at": default.set_at,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def embedding_preset_default_cleared_payload(
    default: ModelEmbeddingTargetPresetDefault,
    *,
    cleared_at: str,
    command_origin: str,
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": MODEL_EMBEDDING_TARGET_PRESET_FAMILY,
            "preset_id": default.preset_id,
            "preset_revision": default.preset_revision,
            "cleared_at": validate_timestamp(cleared_at),
            "command_origin": validate_command_origin(command_origin),
        }
    )


def _event_payload(value: dict[str, Any]) -> Mapping[str, Any]:
    try:
        validate_payload(value)
    except Exception as exc:
        raise ModelEmbeddingTargetPresetValidationError(
            "embedding-target preset event payload is invalid."
        ) from exc
    return value


def _bounded_text(field_name: str, value: Any, maximum_bytes: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ModelEmbeddingTargetPresetValidationError(
            f"{field_name} must not be empty, padded, or contain control characters."
        )
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ModelEmbeddingTargetPresetValidationError(
            f"{field_name} must contain valid Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_bytes:
        raise ModelEmbeddingTargetPresetValidationError(
            f"{field_name} exceeds {maximum_bytes} UTF-8 bytes."
        )
    return value


def require_embedding_preset_record(record, events):
    """Check a projection against its latest closed snapshot or tombstone."""
    from dataclasses import replace

    if record is None and not events:
        return None
    try:
        if record is None or not events:
            raise ValueError
        latest = events[0]
        if latest.source != MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE:
            raise ValueError
        if latest.event_type == MODEL_EMBEDDING_TARGET_PRESET_DELETED_EVENT_TYPE:
            if len(events) != 2:
                raise ValueError
            snapshot = events[1]
            active = replace(
                record,
                revision=snapshot.payload["revision"],
                status=ModelEmbeddingTargetPresetStatus.ACTIVE,
                updated_at=snapshot.payload["updated_at"],
                deleted_at=None,
            )
            _require_embedding_snapshot(active, snapshot)
            if record.status is not ModelEmbeddingTargetPresetStatus.DELETED:
                raise ValueError
            expected = embedding_preset_deleted_payload(
                record,
                previous_revision=active.revision,
                command_origin=latest.payload["command_origin"],
            )
            if latest.payload != expected or record.updated_at != record.deleted_at:
                raise ValueError
            if record.revision == active.revision or record.updated_at < active.updated_at:
                raise ValueError
        else:
            if latest.event_type == MODEL_EMBEDDING_TARGET_PRESET_CREATED_EVENT_TYPE:
                if len(events) != 1:
                    raise ValueError
            elif (
                len(events) != 2
                or events[1].source != MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE
                or events[1].event_type
                not in {
                    MODEL_EMBEDDING_TARGET_PRESET_CREATED_EVENT_TYPE,
                    MODEL_EMBEDDING_TARGET_PRESET_REPLACED_EVENT_TYPE,
                }
                or events[1].payload["revision"] == record.revision
                or events[1].payload["created_at"] != record.created_at
                or events[1].payload["updated_at"] > record.updated_at
            ):
                raise ValueError
            _require_embedding_snapshot(record, latest)
        return record
    except KeyError, TypeError, ValueError:
        raise ModelEmbeddingTargetPresetValidationError(
            "Embedding preset canonical projection is unavailable."
        ) from None


def _require_embedding_snapshot(record, event):
    if (
        event.source != MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE
        or event.event_type
        not in {
            MODEL_EMBEDDING_TARGET_PRESET_CREATED_EVENT_TYPE,
            MODEL_EMBEDDING_TARGET_PRESET_REPLACED_EVENT_TYPE,
        }
        or event.payload
        != embedding_preset_snapshot_payload(record, command_origin=event.payload["command_origin"])
        or (
            event.event_type == MODEL_EMBEDDING_TARGET_PRESET_CREATED_EVENT_TYPE
            and record.created_at != record.updated_at
        )
    ):
        raise ValueError


def require_embedding_preset_default(default, event):
    """A missing pointer is valid only when its canonical head is absent or cleared."""
    try:
        if event is None:
            if default is not None:
                raise ValueError
            return None
        if event.source != MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE:
            raise ValueError
        if event.event_type == MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_SET_EVENT_TYPE:
            if default is None or event.payload != embedding_preset_default_set_payload(
                default, command_origin=event.payload["command_origin"]
            ):
                raise ValueError
        elif event.event_type == MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_CLEARED_EVENT_TYPE:
            value = ModelEmbeddingTargetPresetDefault(
                preset_id=event.payload["preset_id"],
                preset_revision=event.payload["preset_revision"],
                set_at=event.payload["cleared_at"],
            )
            if default is not None or event.payload != embedding_preset_default_cleared_payload(
                value, cleared_at=value.set_at, command_origin=event.payload["command_origin"]
            ):
                raise ValueError
        else:
            raise ValueError
        return default
    except KeyError, TypeError, ValueError:
        raise ModelEmbeddingTargetPresetValidationError(
            "Embedding preset default canonical projection is unavailable."
        ) from None
