from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from branespace.kernel.domain.models.embedding_presets import (
    MODEL_EMBEDDING_TARGET_PRESET_CREATED_EVENT_TYPE,
    MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_SET_EVENT_TYPE,
    MODEL_EMBEDDING_TARGET_PRESET_DELETED_EVENT_TYPE,
    MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE,
    MODEL_EMBEDDING_TARGET_PRESET_REPLACED_EVENT_TYPE,
    ModelEmbeddingTargetPresetDefault,
    ModelEmbeddingTargetPresetDocument,
    ModelEmbeddingTargetPresetRecord,
    ModelEmbeddingTargetPresetStatus,
    embedding_preset_default_cleared_payload,
    embedding_preset_default_set_payload,
    embedding_preset_deleted_payload,
    embedding_preset_snapshot_payload,
    new_embedding_preset_revision,
    validate_command_origin,
    validate_embedding_preset_id,
    validate_embedding_preset_revision,
    validate_timestamp,
)
from branespace.kernel.ports.models.model_embedding_target_presets import (
    ModelEmbeddingTargetPresetStore,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import TransactionManager


class ModelEmbeddingTargetPresetError(RuntimeError):
    """Base error for one contract-specific embedding-target preset command."""


class ModelEmbeddingTargetPresetNotFound(ModelEmbeddingTargetPresetError):
    pass


class ModelEmbeddingTargetPresetRevisionConflict(ModelEmbeddingTargetPresetError):
    pass


class ModelEmbeddingTargetPresetDeleted(ModelEmbeddingTargetPresetError):
    pass


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetMutationResult:
    record: ModelEmbeddingTargetPresetRecord
    changed: bool


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetDefaultMutationResult:
    default: ModelEmbeddingTargetPresetDefault | None
    changed: bool


class ModelEmbeddingTargetPresetService:
    def __init__(
        self,
        *,
        presets: ModelEmbeddingTargetPresetStore,
        events: EventAppender,
        transactions: TransactionManager,
        revision_factory: Callable[[], str] = new_embedding_preset_revision,
    ) -> None:
        self._presets = presets
        self._events = events
        self._transactions = transactions
        self._revision_factory = revision_factory

    def create(
        self,
        *,
        preset_id: str,
        document: ModelEmbeddingTargetPresetDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> ModelEmbeddingTargetPresetMutationResult:
        preset_id = validate_embedding_preset_id(preset_id)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._presets.get(preset_id)
            if existing is not None:
                if (
                    existing.status is ModelEmbeddingTargetPresetStatus.ACTIVE
                    and existing.document == document
                ):
                    return ModelEmbeddingTargetPresetMutationResult(
                        record=existing,
                        changed=False,
                    )
                if existing.status is ModelEmbeddingTargetPresetStatus.DELETED:
                    raise ModelEmbeddingTargetPresetDeleted(
                        "embedding preset id was deleted and cannot be reused."
                    )
                raise ModelEmbeddingTargetPresetRevisionConflict(
                    "embedding preset id already exists."
                )
            revision = validate_embedding_preset_revision(self._revision_factory())
            prospective = ModelEmbeddingTargetPresetRecord(
                preset_id=preset_id,
                document=document,
                revision=revision,
                status=ModelEmbeddingTargetPresetStatus.ACTIVE,
                created_at=timestamp,
                updated_at=timestamp,
            )
            self._events.append(
                event_type=MODEL_EMBEDDING_TARGET_PRESET_CREATED_EVENT_TYPE,
                actor_id=actor_id,
                source=MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE,
                payload=embedding_preset_snapshot_payload(
                    prospective,
                    command_origin=command_origin,
                ),
            )
            record = self._presets.create(
                preset_id=preset_id,
                document=document,
                revision=revision,
                timestamp=timestamp,
            )
            if record != prospective:
                raise ModelEmbeddingTargetPresetError(
                    "embedding preset projection diverged from its event."
                )
            return ModelEmbeddingTargetPresetMutationResult(record=record, changed=True)

    def replace(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: ModelEmbeddingTargetPresetDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> ModelEmbeddingTargetPresetMutationResult:
        preset_id = validate_embedding_preset_id(preset_id)
        expected_revision = validate_embedding_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._required_active(preset_id)
            self._require_revision(existing, expected_revision)
            if existing.document == document:
                return ModelEmbeddingTargetPresetMutationResult(
                    record=existing,
                    changed=False,
                )
            revision = validate_embedding_preset_revision(self._revision_factory())
            prospective = ModelEmbeddingTargetPresetRecord(
                preset_id=preset_id,
                document=document,
                revision=revision,
                status=ModelEmbeddingTargetPresetStatus.ACTIVE,
                created_at=existing.created_at,
                updated_at=timestamp,
            )
            self._events.append(
                event_type=MODEL_EMBEDDING_TARGET_PRESET_REPLACED_EVENT_TYPE,
                actor_id=actor_id,
                source=MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE,
                payload=embedding_preset_snapshot_payload(
                    prospective,
                    command_origin=command_origin,
                ),
            )
            record = self._presets.replace(
                preset_id=preset_id,
                document=document,
                revision=revision,
                timestamp=timestamp,
            )
            if record != prospective:
                raise ModelEmbeddingTargetPresetError(
                    "embedding preset projection diverged from its event."
                )
            return ModelEmbeddingTargetPresetMutationResult(record=record, changed=True)

    def delete(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> ModelEmbeddingTargetPresetMutationResult:
        preset_id = validate_embedding_preset_id(preset_id)
        expected_revision = validate_embedding_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._presets.get(preset_id)
            if existing is None:
                raise ModelEmbeddingTargetPresetNotFound("embedding preset was not found.")
            self._require_revision(existing, expected_revision)
            if existing.status is ModelEmbeddingTargetPresetStatus.DELETED:
                return ModelEmbeddingTargetPresetMutationResult(
                    record=existing,
                    changed=False,
                )
            current_default = self._presets.get_default()
            if current_default is not None and current_default.preset_id == preset_id:
                self._events.append(
                    event_type=MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE,
                    payload=embedding_preset_default_cleared_payload(
                        current_default,
                        cleared_at=timestamp,
                        command_origin=command_origin,
                    ),
                )
                self._presets.clear_default()
            revision = validate_embedding_preset_revision(self._revision_factory())
            prospective = ModelEmbeddingTargetPresetRecord(
                preset_id=preset_id,
                document=existing.document,
                revision=revision,
                status=ModelEmbeddingTargetPresetStatus.DELETED,
                created_at=existing.created_at,
                updated_at=timestamp,
                deleted_at=timestamp,
            )
            self._events.append(
                event_type=MODEL_EMBEDDING_TARGET_PRESET_DELETED_EVENT_TYPE,
                actor_id=actor_id,
                source=MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE,
                payload=embedding_preset_deleted_payload(
                    prospective,
                    previous_revision=existing.revision,
                    command_origin=command_origin,
                ),
            )
            record = self._presets.mark_deleted(
                preset_id=preset_id,
                revision=revision,
                timestamp=timestamp,
            )
            if record != prospective:
                raise ModelEmbeddingTargetPresetError(
                    "embedding preset projection diverged from its event."
                )
            return ModelEmbeddingTargetPresetMutationResult(record=record, changed=True)

    def set_default(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> ModelEmbeddingTargetPresetDefaultMutationResult:
        preset_id = validate_embedding_preset_id(preset_id)
        expected_revision = validate_embedding_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            preset = self._required_active(preset_id)
            self._require_revision(preset, expected_revision)
            existing = self._presets.get_default()
            if existing is not None and existing.preset_id == preset_id:
                return ModelEmbeddingTargetPresetDefaultMutationResult(
                    default=existing,
                    changed=False,
                )
            prospective = ModelEmbeddingTargetPresetDefault(
                preset_id=preset_id,
                preset_revision=preset.revision,
                set_at=timestamp,
            )
            self._events.append(
                event_type=MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_SET_EVENT_TYPE,
                actor_id=actor_id,
                source=MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE,
                payload=embedding_preset_default_set_payload(
                    prospective,
                    command_origin=command_origin,
                ),
            )
            default = self._presets.set_default(
                preset_id=preset_id,
                preset_revision=preset.revision,
                timestamp=timestamp,
            )
            if default != prospective:
                raise ModelEmbeddingTargetPresetError(
                    "embedding preset default projection diverged from its event."
                )
            return ModelEmbeddingTargetPresetDefaultMutationResult(
                default=default,
                changed=True,
            )

    def clear_default(
        self,
        *,
        expected_preset_id: str | None,
        expected_preset_revision: str | None,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> ModelEmbeddingTargetPresetDefaultMutationResult:
        if (expected_preset_id is None) != (expected_preset_revision is None):
            raise ModelEmbeddingTargetPresetRevisionConflict(
                "embedding default identity must be supplied together."
            )
        if expected_preset_id is not None:
            expected_preset_id = validate_embedding_preset_id(expected_preset_id)
            expected_preset_revision = validate_embedding_preset_revision(expected_preset_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._presets.get_default()
            if existing is None:
                if expected_preset_id is not None:
                    raise ModelEmbeddingTargetPresetRevisionConflict(
                        "embedding preset default changed."
                    )
                return ModelEmbeddingTargetPresetDefaultMutationResult(
                    default=None,
                    changed=False,
                )
            if (
                existing.preset_id != expected_preset_id
                or existing.preset_revision != expected_preset_revision
            ):
                raise ModelEmbeddingTargetPresetRevisionConflict(
                    "embedding preset default changed."
                )
            self._events.append(
                event_type=MODEL_EMBEDDING_TARGET_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
                actor_id=actor_id,
                source=MODEL_EMBEDDING_TARGET_PRESET_EVENT_SOURCE,
                payload=embedding_preset_default_cleared_payload(
                    existing,
                    cleared_at=timestamp,
                    command_origin=command_origin,
                ),
            )
            self._presets.clear_default()
            return ModelEmbeddingTargetPresetDefaultMutationResult(
                default=None,
                changed=True,
            )

    def _required_active(self, preset_id: str) -> ModelEmbeddingTargetPresetRecord:
        record = self._presets.get(preset_id)
        if record is None:
            raise ModelEmbeddingTargetPresetNotFound("embedding preset was not found.")
        if record.status is ModelEmbeddingTargetPresetStatus.DELETED:
            raise ModelEmbeddingTargetPresetDeleted("embedding preset was deleted.")
        return record

    @staticmethod
    def _require_revision(
        record: ModelEmbeddingTargetPresetRecord,
        expected_revision: str,
    ) -> None:
        if record.revision != expected_revision:
            raise ModelEmbeddingTargetPresetRevisionConflict("embedding preset revision changed.")
