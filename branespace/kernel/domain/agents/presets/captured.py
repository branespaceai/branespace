"""Historical profile snapshots prove references without granting current use."""

from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
    AgentRunCompositionPresetStatus,
    require_current_preset,
)


def model_profile_snapshot(event):
    if event is None or event.event_type not in {
        AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
        AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    }:
        raise ValueError("Captured model profile snapshot is unavailable.")
    value = event.payload
    record = AgentRunCompositionPresetRecord(
        preset_id=value["preset_id"],
        revision=value["revision"],
        status=AgentRunCompositionPresetStatus.ACTIVE,
        created_at=value["created_at"],
        updated_at=value["updated_at"],
        document=AgentRunCompositionPresetDocument(
            **{name: value[name] for name in AgentRunCompositionPresetDocument.__dataclass_fields__}
        ),
    )
    return require_current_preset(record, event)
