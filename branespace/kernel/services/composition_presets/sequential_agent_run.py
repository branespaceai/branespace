from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetStatus,
    new_preset_revision,
    validate_command_origin,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetAnyDocument,
    SequentialAgentRunCompositionPresetRecord,
    sequential_preset_default_cleared_payload,
    sequential_preset_default_set_payload,
    sequential_preset_deleted_payload,
    sequential_preset_family,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.ports.agents.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetRevisionUse,
    SequentialAgentRunCompositionPresetStore,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import TransactionManager


class SequentialAgentRunCompositionPresetError(RuntimeError):
    """Base error for one sequential trusted-host preset command."""


class SequentialAgentRunCompositionPresetNotFound(SequentialAgentRunCompositionPresetError):
    pass


class SequentialAgentRunCompositionPresetRevisionConflict(SequentialAgentRunCompositionPresetError):
    pass


class SequentialAgentRunCompositionPresetDeleted(SequentialAgentRunCompositionPresetError):
    pass


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetMutationResult:
    record: SequentialAgentRunCompositionPresetRecord
    changed: bool


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDefaultMutationResult:
    default: AgentRunCompositionPresetDefault | None
    changed: bool


class SequentialAgentRunCompositionPresetService:
    def __init__(
        self,
        *,
        presets: SequentialAgentRunCompositionPresetStore,
        revision_use: SequentialAgentRunCompositionPresetRevisionUse | None = None,
        events: EventAppender,
        transactions: TransactionManager,
        revision_factory: Callable[[], str] = new_preset_revision,
    ) -> None:
        self._presets = presets
        self._revision_use = revision_use
        self._events = events
        self._transactions = transactions
        self._revision_factory = revision_factory

    def create(
        self,
        *,
        preset_id: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> SequentialAgentRunCompositionPresetMutationResult:
        preset_id = validate_preset_id(preset_id)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        if sequential_preset_family(document) not in {
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
        }:
            raise SequentialAgentRunCompositionPresetRevisionConflict(
                "historical sequential composition presets cannot be created."
            )
        with self._transactions.transaction():
            existing = self._presets.get(preset_id)
            if existing is not None:
                if (
                    existing.status is AgentRunCompositionPresetStatus.ACTIVE
                    and existing.document == document
                ):
                    return SequentialAgentRunCompositionPresetMutationResult(
                        record=existing,
                        changed=False,
                    )
                if existing.status is AgentRunCompositionPresetStatus.DELETED:
                    raise SequentialAgentRunCompositionPresetDeleted(
                        "preset id was deleted and cannot be reused."
                    )
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "preset id already exists."
                )
            revision = validate_preset_revision(self._revision_factory())
            prospective = SequentialAgentRunCompositionPresetRecord(
                preset_id=preset_id,
                document=document,
                revision=revision,
                status=AgentRunCompositionPresetStatus.ACTIVE,
                created_at=timestamp,
                updated_at=timestamp,
            )
            self._events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                actor_id=actor_id,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=sequential_preset_snapshot_payload(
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
            self._require_projection(record, prospective)
            return SequentialAgentRunCompositionPresetMutationResult(
                record=record,
                changed=True,
            )

    def replace(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> SequentialAgentRunCompositionPresetMutationResult:
        preset_id = validate_preset_id(preset_id)
        expected_revision = validate_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        if sequential_preset_family(document) not in {
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
        }:
            raise SequentialAgentRunCompositionPresetRevisionConflict(
                "historical sequential composition presets cannot be replaced."
            )
        with self._transactions.transaction():
            existing = self._required_active(preset_id)
            self._require_revision(existing, expected_revision)
            family = sequential_preset_family(existing.document)
            if family != sequential_preset_family(document):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset family cannot be replaced in place."
                )
            current_default = (
                self._presets.get_default()
                if family
                in {
                    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
                    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
                }
                else None
            )
            exact_current_default = (
                current_default is not None
                and current_default.preset_id == preset_id
                and current_default.preset_revision == existing.revision
            )
            if (
                current_default is not None
                and current_default.preset_id == preset_id
                and not exact_current_default
            ):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset default revision changed."
                )
            if existing.document == document:
                return SequentialAgentRunCompositionPresetMutationResult(
                    record=existing,
                    changed=False,
                )
            if family in {
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
                SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
            } and (
                self._revision_use is None
                or self._revision_use.has_nonterminal_for_preset_revision(
                    preset_id=preset_id,
                    preset_revision=existing.revision,
                )
            ):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset revision is in use by a nonterminal turn."
                )
            revision = validate_preset_revision(self._revision_factory())
            prospective = SequentialAgentRunCompositionPresetRecord(
                preset_id=preset_id,
                document=document,
                revision=revision,
                status=AgentRunCompositionPresetStatus.ACTIVE,
                created_at=existing.created_at,
                updated_at=timestamp,
            )
            self._events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                actor_id=actor_id,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=sequential_preset_snapshot_payload(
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
            self._require_projection(record, prospective)
            if exact_current_default:
                prospective_default = AgentRunCompositionPresetDefault(
                    preset_id=preset_id,
                    preset_revision=record.revision,
                    set_at=timestamp,
                )
                self._events.append(
                    event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                    actor_id=actor_id,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    payload=sequential_preset_default_set_payload(
                        prospective_default,
                        command_origin=command_origin,
                        family=family,
                    ),
                )
                default = self._presets.set_default(
                    preset_id=preset_id,
                    preset_revision=record.revision,
                    timestamp=timestamp,
                )
                if default != prospective_default:
                    raise SequentialAgentRunCompositionPresetError(
                        "default projection diverged from its event."
                    )
            return SequentialAgentRunCompositionPresetMutationResult(
                record=record,
                changed=True,
            )

    def replace_family(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> SequentialAgentRunCompositionPresetMutationResult:
        """CAS-transition an eligible exact identity to one successor family."""

        preset_id = validate_preset_id(preset_id)
        expected_revision = validate_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._required_active(preset_id)
            self._require_revision(existing, expected_revision)
            family_transition = (
                sequential_preset_family(existing.document),
                sequential_preset_family(document),
            )
            is_restart_stable_selection_upgrade = family_transition == (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
            )
            is_tool_selection_upgrade = family_transition == (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
                SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
            )
            if not (is_restart_stable_selection_upgrade or is_tool_selection_upgrade):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset family replacement requires an exact successor."
                )
            if self._revision_use is None or (
                self._revision_use.has_nonterminal_for_preset_revision(
                    preset_id=preset_id,
                    preset_revision=existing.revision,
                )
            ):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset revision is in use by a nonterminal turn."
                )
            current_default = self._presets.get_default()
            exact_current_default = (
                current_default is not None
                and current_default.preset_id == preset_id
                and current_default.preset_revision == existing.revision
            )
            if (
                current_default is not None
                and current_default.preset_id == preset_id
                and not exact_current_default
            ):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset default revision changed."
                )
            revision = validate_preset_revision(self._revision_factory())
            prospective = SequentialAgentRunCompositionPresetRecord(
                preset_id=preset_id,
                document=document,
                revision=revision,
                status=AgentRunCompositionPresetStatus.ACTIVE,
                created_at=existing.created_at,
                updated_at=timestamp,
            )
            self._events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                actor_id=actor_id,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=sequential_preset_snapshot_payload(
                    prospective,
                    command_origin=command_origin,
                ),
            )
            record = self._presets.replace_family(
                preset_id=preset_id,
                expected_revision=expected_revision,
                document=document,
                revision=revision,
                timestamp=timestamp,
            )
            self._require_projection(record, prospective)
            if exact_current_default:
                prospective_default = AgentRunCompositionPresetDefault(
                    preset_id=preset_id,
                    preset_revision=record.revision,
                    set_at=timestamp,
                )
                self._events.append(
                    event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                    actor_id=actor_id,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    payload=sequential_preset_default_set_payload(
                        prospective_default,
                        command_origin=command_origin,
                        family=sequential_preset_family(record.document),
                    ),
                )
                default = self._presets.set_default(
                    preset_id=preset_id,
                    preset_revision=record.revision,
                    timestamp=timestamp,
                )
                if default != prospective_default:
                    raise SequentialAgentRunCompositionPresetError(
                        "default projection diverged from its event."
                    )
            return SequentialAgentRunCompositionPresetMutationResult(
                record=record,
                changed=True,
            )

    def delete(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> SequentialAgentRunCompositionPresetMutationResult:
        preset_id = validate_preset_id(preset_id)
        expected_revision = validate_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            existing = self._presets.get(preset_id)
            if existing is None:
                raise SequentialAgentRunCompositionPresetNotFound(
                    "composition preset was not found."
                )
            self._require_revision(existing, expected_revision)
            if existing.status is AgentRunCompositionPresetStatus.DELETED:
                return SequentialAgentRunCompositionPresetMutationResult(
                    record=existing,
                    changed=False,
                )
            if self._revision_use is None or self._revision_use.has_nonterminal_for_preset_revision(
                preset_id=preset_id,
                preset_revision=existing.revision,
            ):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset revision is in use by a nonterminal turn."
                )
            current_default = self._presets.get_default()
            if current_default is not None and current_default.preset_id == preset_id:
                self._events.append(
                    event_type=(SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE),
                    actor_id=actor_id,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    payload=sequential_preset_default_cleared_payload(
                        current_default,
                        cleared_at=timestamp,
                        command_origin=command_origin,
                        family=sequential_preset_family(existing.document),
                    ),
                )
                self._presets.clear_default()
            revision = validate_preset_revision(self._revision_factory())
            prospective = SequentialAgentRunCompositionPresetRecord(
                preset_id=preset_id,
                document=existing.document,
                revision=revision,
                status=AgentRunCompositionPresetStatus.DELETED,
                created_at=existing.created_at,
                updated_at=timestamp,
                deleted_at=timestamp,
            )
            self._events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
                actor_id=actor_id,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=sequential_preset_deleted_payload(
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
            self._require_projection(record, prospective)
            return SequentialAgentRunCompositionPresetMutationResult(
                record=record,
                changed=True,
            )

    def set_default(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> SequentialAgentRunCompositionPresetDefaultMutationResult:
        preset_id = validate_preset_id(preset_id)
        expected_revision = validate_preset_revision(expected_revision)
        timestamp = validate_timestamp(timestamp)
        command_origin = validate_command_origin(command_origin)
        with self._transactions.transaction():
            preset = self._required_active(preset_id)
            self._require_revision(preset, expected_revision)
            if sequential_preset_family(preset.document) not in {
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
                SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
            }:
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "historical sequential composition presets cannot become the default."
                )
            existing = self._presets.get_default()
            if (
                existing is not None
                and existing.preset_id == preset_id
                and existing.preset_revision == preset.revision
            ):
                return SequentialAgentRunCompositionPresetDefaultMutationResult(
                    default=existing,
                    changed=False,
                )
            prospective = AgentRunCompositionPresetDefault(
                preset_id=preset_id,
                preset_revision=preset.revision,
                set_at=timestamp,
            )
            self._events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                actor_id=actor_id,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=sequential_preset_default_set_payload(
                    prospective,
                    command_origin=command_origin,
                    family=sequential_preset_family(preset.document),
                ),
            )
            default = self._presets.set_default(
                preset_id=preset_id,
                preset_revision=preset.revision,
                timestamp=timestamp,
            )
            if default != prospective:
                raise SequentialAgentRunCompositionPresetError(
                    "default projection diverged from its event."
                )
            return SequentialAgentRunCompositionPresetDefaultMutationResult(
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
    ) -> SequentialAgentRunCompositionPresetDefaultMutationResult:
        if (expected_preset_id is None) != (expected_preset_revision is None):
            raise SequentialAgentRunCompositionPresetRevisionConflict(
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
                    raise SequentialAgentRunCompositionPresetRevisionConflict(
                        "composition preset default changed."
                    )
                return SequentialAgentRunCompositionPresetDefaultMutationResult(
                    default=None,
                    changed=False,
                )
            if (
                existing.preset_id != expected_preset_id
                or existing.preset_revision != expected_preset_revision
            ):
                raise SequentialAgentRunCompositionPresetRevisionConflict(
                    "composition preset default changed."
                )
            self._events.append(
                event_type=(SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE),
                actor_id=actor_id,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload=sequential_preset_default_cleared_payload(
                    existing,
                    cleared_at=timestamp,
                    command_origin=command_origin,
                    family=sequential_preset_family(
                        self._required_active(existing.preset_id).document
                    ),
                ),
            )
            self._presets.clear_default()
            return SequentialAgentRunCompositionPresetDefaultMutationResult(
                default=None,
                changed=True,
            )

    def _required_active(
        self,
        preset_id: str,
    ) -> SequentialAgentRunCompositionPresetRecord:
        record = self._presets.get(preset_id)
        if record is None:
            raise SequentialAgentRunCompositionPresetNotFound("composition preset was not found.")
        if record.status is AgentRunCompositionPresetStatus.DELETED:
            raise SequentialAgentRunCompositionPresetDeleted("composition preset was deleted.")
        return record

    @staticmethod
    def _require_revision(
        record: SequentialAgentRunCompositionPresetRecord,
        expected_revision: str,
    ) -> None:
        if record.revision != expected_revision:
            raise SequentialAgentRunCompositionPresetRevisionConflict(
                "composition preset revision changed."
            )

    @staticmethod
    def _require_projection(
        record: SequentialAgentRunCompositionPresetRecord,
        prospective: SequentialAgentRunCompositionPresetRecord,
    ) -> None:
        if record != prospective:
            raise SequentialAgentRunCompositionPresetError(
                "preset projection diverged from its event."
            )
