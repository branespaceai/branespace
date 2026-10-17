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


def sequential_profile_snapshot(event):
    """Resolve an existing ordinary Agent family at its exact immutable event."""
    from dataclasses import fields

    from branespace.kernel.domain.agents.presets import sequential_composition_presets as p
    from branespace.kernel.domain.agents.presets.sequential_preset_events import (
        require_sequential_preset_snapshot,
    )
    from branespace.kernel.domain.computer.resources.resource_selections import ComputerSelectionId

    if event is None:
        raise ValueError("Captured Agent profile snapshot is unavailable.")
    types = {
        p.SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY: p.SequentialAgentRunCompositionPresetDocument,
        p.SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2: p.SequentialAgentRunCompositionPresetDocumentV2,
        p.SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3: p.SequentialAgentRunCompositionPresetDocumentV3,
        p.SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4: p.SequentialAgentRunCompositionPresetDocumentV4,
        p.SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5: p.SequentialAgentRunCompositionPresetDocumentV5,
    }
    value = event.payload
    constructor = types[value["family"]]
    values = {field.name: value[field.name] for field in fields(constructor)}
    if "computer_selection_id" in values:
        values["computer_selection_id"] = ComputerSelectionId(values["computer_selection_id"])
    record = p.SequentialAgentRunCompositionPresetRecord(
        preset_id=value["preset_id"],
        revision=value["revision"],
        status=AgentRunCompositionPresetStatus.ACTIVE,
        created_at=value["created_at"],
        updated_at=value["updated_at"],
        document=constructor(**values),
    )
    require_sequential_preset_snapshot(record, event)
    return record
