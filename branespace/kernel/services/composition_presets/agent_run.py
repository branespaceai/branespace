from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
    AgentRunCompositionPresetStatus,
    new_preset_revision,
    preset_default_cleared_payload,
    preset_default_set_payload,
    preset_deleted_payload,
    preset_snapshot_payload,
    validate_command_origin,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)
from branespace.kernel.ports.agents.agent_run_composition_presets import (
    AgentRunCompositionPresetStore,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import TransactionManager


class AgentRunCompositionPresetError(RuntimeError):
    """Base error for one contract-specific composition preset command."""


class AgentRunCompositionPresetNotFound(AgentRunCompositionPresetError):
    pass


class AgentRunCompositionPresetRevisionConflict(AgentRunCompositionPresetError):
    pass


class AgentRunCompositionPresetDeleted(AgentRunCompositionPresetError):
    pass


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetMutationResult:
    record: AgentRunCompositionPresetRecord
    changed: bool


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetDefaultMutationResult:
    default: AgentRunCompositionPresetDefault | None
    changed: bool


class AgentRunCompositionPresetService:
    def __init__(
        self,
        *,
        presets: AgentRunCompositionPresetStore,
        events: EventAppender,
        transactions: TransactionManager,
        revision_factory: Callable[[], str] = new_preset_revision,
    ) -> None:
        self._presets = presets
        self._events = events
        self._transactions = transactions
        self._revision_factory = revision_factory

    def create(
        self,
        *,
        preset_id: str,
        document: AgentRunCompositionPresetDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> AgentRunCompositionPresetMutationResult:
        preset_id = validate_preset_id(preset_id)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._presets.get(preset_id)
            if existing is not None:
                if (
                    existing.status is AgentRunCompositionPresetStatus.ACTIVE
                    and existing.document == document
                ):
                    return AgentRunCompositionPresetMutationResult(
                        record=existing,
                        changed=False,
                    )
                if existing.status is AgentRunCompositionPresetStatus.DELETED:
                    raise AgentRunCompositionPresetDeleted(
                        "preset id was deleted and cannot be reused."
                    )
                raise AgentRunCompositionPresetRevisionConflict("preset id already exists.")
            revision = validate_preset_revision(self._revision_factory())
            prospective = AgentRunCompositionPresetRecord(
                preset_id=preset_id,
                document=document,
                revision=revision,
                status=AgentRunCompositionPresetStatus.ACTIVE,
                created_at=timestamp,
                updated_at=timestamp,
            )
            self._events.append(
                event_type=AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                actor_id=actor_id,
                source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=preset_snapshot_payload(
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
                raise AgentRunCompositionPresetError("preset projection diverged from its event.")
            return AgentRunCompositionPresetMutationResult(record=record, changed=True)

    def replace(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: AgentRunCompositionPresetDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> AgentRunCompositionPresetMutationResult:
        preset_id = validate_preset_id(preset_id)
        expected_revision = validate_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._required_active(preset_id)
            self._require_revision(existing, expected_revision)
            if existing.document == document:
                return AgentRunCompositionPresetMutationResult(
                    record=existing,
                    changed=False,
                )
            revision = validate_preset_revision(self._revision_factory())
            prospective = AgentRunCompositionPresetRecord(
                preset_id=preset_id,
                document=document,
                revision=revision,
                status=AgentRunCompositionPresetStatus.ACTIVE,
                created_at=existing.created_at,
                updated_at=timestamp,
            )
            self._events.append(
                event_type=AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                actor_id=actor_id,
                source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=preset_snapshot_payload(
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
                raise AgentRunCompositionPresetError("preset projection diverged from its event.")
            return AgentRunCompositionPresetMutationResult(record=record, changed=True)

    def delete(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> AgentRunCompositionPresetMutationResult:
        preset_id = validate_preset_id(preset_id)
        expected_revision = validate_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._presets.get(preset_id)
            if existing is None:
                raise AgentRunCompositionPresetNotFound("composition preset was not found.")
            self._require_revision(existing, expected_revision)
            if existing.status is AgentRunCompositionPresetStatus.DELETED:
                return AgentRunCompositionPresetMutationResult(
                    record=existing,
                    changed=False,
                )
            current_default = self._presets.get_default()
            if current_default is not None and current_default.preset_id == preset_id:
                self._events.append(
                    event_type=AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    payload=preset_default_cleared_payload(
                        current_default,
                        cleared_at=timestamp,
                        command_origin=command_origin,
                    ),
                )
                self._presets.clear_default()
            revision = validate_preset_revision(self._revision_factory())
            prospective = AgentRunCompositionPresetRecord(
                preset_id=preset_id,
                document=existing.document,
                revision=revision,
                status=AgentRunCompositionPresetStatus.DELETED,
                created_at=existing.created_at,
                updated_at=timestamp,
                deleted_at=timestamp,
            )
            self._events.append(
                event_type=AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
                actor_id=actor_id,
                source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=preset_deleted_payload(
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
                raise AgentRunCompositionPresetError("preset projection diverged from its event.")
            return AgentRunCompositionPresetMutationResult(record=record, changed=True)

    def set_default(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> AgentRunCompositionPresetDefaultMutationResult:
        preset_id = validate_preset_id(preset_id)
        expected_revision = validate_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            preset = self._required_active(preset_id)
            self._require_revision(preset, expected_revision)
            existing = self._presets.get_default()
            if (
                existing is not None
                and existing.preset_id == preset_id
                and existing.preset_revision == preset.revision
            ):
                return AgentRunCompositionPresetDefaultMutationResult(
                    default=existing,
                    changed=False,
                )
            prospective = AgentRunCompositionPresetDefault(
                preset_id=preset_id,
                preset_revision=preset.revision,
                set_at=timestamp,
            )
            self._events.append(
                event_type=AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                actor_id=actor_id,
                source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=preset_default_set_payload(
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
                raise AgentRunCompositionPresetError("default projection diverged from its event.")
            return AgentRunCompositionPresetDefaultMutationResult(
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
    ) -> AgentRunCompositionPresetDefaultMutationResult:
        if (expected_preset_id is None) != (expected_preset_revision is None):
            raise AgentRunCompositionPresetRevisionConflict(
                "default identity must be supplied together."
            )
        if expected_preset_id is not None:
            expected_preset_id = validate_preset_id(expected_preset_id)
            expected_preset_revision = validate_preset_revision(expected_preset_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._presets.get_default()
            if existing is None:
                if expected_preset_id is not None:
                    raise AgentRunCompositionPresetRevisionConflict(
                        "composition preset default changed."
                    )
                return AgentRunCompositionPresetDefaultMutationResult(
                    default=None,
                    changed=False,
                )
            if (
                existing.preset_id != expected_preset_id
                or existing.preset_revision != expected_preset_revision
            ):
                raise AgentRunCompositionPresetRevisionConflict(
                    "composition preset default changed."
                )
            self._events.append(
                event_type=AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
                actor_id=actor_id,
                source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=preset_default_cleared_payload(
                    existing,
                    cleared_at=timestamp,
                    command_origin=command_origin,
                ),
            )
            self._presets.clear_default()
            return AgentRunCompositionPresetDefaultMutationResult(
                default=None,
                changed=True,
            )

    def _required_active(self, preset_id: str) -> AgentRunCompositionPresetRecord:
        record = self._presets.get(preset_id)
        if record is None:
            raise AgentRunCompositionPresetNotFound("composition preset was not found.")
        if record.status is AgentRunCompositionPresetStatus.DELETED:
            raise AgentRunCompositionPresetDeleted("composition preset was deleted.")
        return record

    @staticmethod
    def _require_revision(
        record: AgentRunCompositionPresetRecord,
        expected_revision: str,
    ) -> None:
        if record.revision != expected_revision:
            raise AgentRunCompositionPresetRevisionConflict("composition preset revision changed.")
