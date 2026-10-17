"""Exact saved sequential configuration proofs shared by native persistence readers."""

from dataclasses import replace

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SequentialAgentRunCompositionPresetValidationError,
    sequential_preset_default_cleared_payload,
    sequential_preset_default_set_payload,
    sequential_preset_deleted_payload,
    sequential_preset_snapshot_payload,
)


def require_sequential_preset_record(record, events):
    if record is None and not events:
        return None
    try:
        if record is None or not events:
            raise ValueError
        latest = events[0]
        if latest.source != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE:
            raise ValueError
        if latest.event_type == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE:
            if len(events) != 2:
                raise ValueError
            snapshot = events[1]
            active = replace(
                record,
                revision=snapshot.payload["revision"],
                status=AgentRunCompositionPresetStatus.ACTIVE,
                updated_at=snapshot.payload["updated_at"],
                deleted_at=None,
            )
            require_sequential_preset_snapshot(active, snapshot)
            if record.status is not AgentRunCompositionPresetStatus.DELETED:
                raise ValueError
            expected = sequential_preset_deleted_payload(
                record,
                previous_revision=active.revision,
                command_origin=latest.payload["command_origin"],
            )
            if latest.payload != expected or record.updated_at != record.deleted_at:
                raise ValueError
            if record.revision == active.revision or record.updated_at < active.updated_at:
                raise ValueError
        else:
            if latest.event_type == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE:
                if len(events) != 1:
                    raise ValueError
            elif (
                len(events) != 2
                or events[1].source != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
                or events[1].event_type
                not in {
                    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                }
                or events[1].payload["revision"] == record.revision
                or events[1].payload["created_at"] != record.created_at
                or events[1].payload["updated_at"] > record.updated_at
            ):
                raise ValueError
            require_sequential_preset_snapshot(record, latest)
        return record
    except KeyError, TypeError, ValueError:
        raise SequentialAgentRunCompositionPresetValidationError(
            "Sequential preset canonical projection is unavailable."
        ) from None


def require_sequential_preset_snapshot(record, event):
    if (
        event.source != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
        or event.event_type
        not in {
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
        }
        or event.payload
        != sequential_preset_snapshot_payload(
            record, command_origin=event.payload["command_origin"]
        )
        or (
            event.event_type == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE
            and record.created_at != record.updated_at
        )
    ):
        raise ValueError


def require_sequential_preset_default(default, event):
    try:
        if event is None:
            if default is not None:
                raise ValueError
            return None
        if event.source != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE:
            raise ValueError
        if event.event_type == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE:
            if default is None or event.payload != sequential_preset_default_set_payload(
                default,
                command_origin=event.payload["command_origin"],
                family=event.payload["family"],
            ):
                raise ValueError
        elif event.event_type == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE:
            value = AgentRunCompositionPresetDefault(
                preset_id=event.payload["preset_id"],
                preset_revision=event.payload["preset_revision"],
                set_at=event.payload["cleared_at"],
            )
            if default is not None or event.payload != sequential_preset_default_cleared_payload(
                value,
                cleared_at=value.set_at,
                command_origin=event.payload["command_origin"],
                family=event.payload["family"],
            ):
                raise ValueError
        else:
            raise ValueError
        return default
    except KeyError, TypeError, ValueError:
        raise SequentialAgentRunCompositionPresetValidationError(
            "Sequential preset default canonical projection is unavailable."
        ) from None
