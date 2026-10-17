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


def sequential_profile_snapshot(event, *, function_tools=False):
    """Resolve an existing Agent family at its exact immutable event."""
    from collections.abc import Sequence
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
        p.SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY: p.SequentialAgentRunFunctionToolPresetDocument,
    }
    value = event.payload
    constructor = types[value["family"]]
    if (constructor is p.SequentialAgentRunFunctionToolPresetDocument) != function_tools:
        raise ValueError("Captured Agent profile family differs from the command.")
    values = {
        field.name: value[field.name]
        for field in fields(constructor)
        if field.name != "function_tool_bindings"
    }
    if constructor is p.SequentialAgentRunFunctionToolPresetDocument:
        raw = value["function_tool_bindings"]
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or len(raw) > 32:
            raise ValueError("Captured tool bindings are invalid.")
        values["function_tool_bindings"] = p.SavedToolBindingSet(
            tuple(p.SavedToolBinding(item) for item in raw)
        )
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


def routing_profile_snapshot(event):
    """Check one immutable saved router snapshot, never current execution authority."""
    from branespace.kernel.domain.agents.presets.composition_presets import (
        validate_command_origin,
        validate_preset_revision,
    )
    from branespace.kernel.domain.agents.presets.routing_presets import (
        ROUTING_PROFILE_EVENT_PREFIX,
        ROUTING_PROFILE_EVENT_SOURCE,
        ROUTING_PROFILE_FAMILY,
        RoutingProfileRecord,
    )
    from branespace.kernel.domain.substrate.json_values import to_json_compatible

    if (
        event is None
        or event.source != ROUTING_PROFILE_EVENT_SOURCE
        or event.event_type
        not in {ROUTING_PROFILE_EVENT_PREFIX + "created", ROUTING_PROFILE_EVENT_PREFIX + "replaced"}
    ):
        raise ValueError("Captured router snapshot is unavailable.")
    value = to_json_compatible(event.payload)
    if (
        set(value) != {"family", "profile_id", "previous_revision", "command_origin", "record"}
        or value["family"] != ROUTING_PROFILE_FAMILY
    ):
        raise ValueError("Captured router snapshot fields are invalid.")
    validate_command_origin(value["command_origin"])
    record = RoutingProfileRecord.from_payload(value["record"])
    if (
        record.profile_id != value["profile_id"]
        or record.status is not AgentRunCompositionPresetStatus.ACTIVE
    ):
        raise ValueError("Captured router identity is invalid.")
    if event.event_type.endswith("created"):
        if value["previous_revision"] is not None or record.created_at != record.updated_at:
            raise ValueError("Captured router creation is invalid.")
    elif validate_preset_revision(value["previous_revision"]) == record.revision:
        raise ValueError("Captured router replacement is invalid.")
    return record
