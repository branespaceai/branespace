"""Native Agent preset records for the four server adapters."""

from dataclasses import fields

from branespace.data_layer.common.sequential.preset_fields import (
    binding_mismatch,
    document_arguments,
    preset_record,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetRecord,
    AgentRunCompositionPresetStatus,
    AgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunFunctionToolPresetDocument,
    sequential_preset_family,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.resource_selections import ComputerSelectionId
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json


def document_types():
    """Keep each adapter’s historical and current constructor map independent."""
    return {
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY: SequentialAgentRunCompositionPresetDocument,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2: SequentialAgentRunCompositionPresetDocumentV2,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3: SequentialAgentRunCompositionPresetDocumentV3,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4: SequentialAgentRunCompositionPresetDocumentV4,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5: SequentialAgentRunCompositionPresetDocumentV5,
        SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY: SequentialAgentRunFunctionToolPresetDocument,
    }


def _active(preset_id, document, revision, created_at, updated_at):
    return SequentialAgentRunCompositionPresetRecord(
        preset_id,
        document,
        revision,
        AgentRunCompositionPresetStatus.ACTIVE,
        created_at,
        updated_at,
    )


def deleted_record(preset_id, current, revision, timestamp):
    return SequentialAgentRunCompositionPresetRecord(
        preset_id,
        current.document,
        revision,
        AgentRunCompositionPresetStatus.DELETED,
        current.created_at,
        timestamp,
        timestamp,
    )


def require_default_record(preset, preset_revision):
    if (
        preset.status is not AgentRunCompositionPresetStatus.ACTIVE
        or preset.revision != preset_revision
    ):
        raise SequentialAgentRunCompositionPresetValidationError(
            "Default sequential preset is not current and active."
        )


def projection_from_row(store, row, constructors, binding_rows):
    constructor = constructors.get(row["family"])
    if constructor is None:
        raise SequentialAgentRunCompositionPresetValidationError(
            "Stored sequential preset family is invalid."
        )
    values = document_arguments(row, fields(constructor))
    if constructor in {
        SequentialAgentRunCompositionPresetDocumentV5,
        SequentialAgentRunFunctionToolPresetDocument,
    }:
        values["computer_selection_id"] = ComputerSelectionId(row["computer_selection_id"])
    if constructor is SequentialAgentRunFunctionToolPresetDocument:
        values["function_tool_bindings"] = store._bindings(row, binding_rows=binding_rows)
        values["execution_profile"] = row["function_tool_execution_profile"]
    return preset_record(row, constructor, values, SequentialAgentRunCompositionPresetRecord)


def binding_set(row, children):
    bindings = []
    for child in children:
        binding = SavedToolBinding(
            parse_bounded_json(child["binding_json"], maximum_bytes=65_536, require_canonical=True)
        )
        if binding_mismatch(row, child, binding):
            raise SequentialAgentRunCompositionPresetValidationError(
                "Stored function tool binding is invalid."
            )
        bindings.append(binding)
    result = SavedToolBindingSet(tuple(bindings))
    if result.digest != row["function_tool_binding_set_digest"]:
        raise SequentialAgentRunCompositionPresetValidationError(
            "Stored function tool binding set is invalid."
        )
    return result


def required_projection(store, preset_id):
    record = store._get_projection(preset_id)
    if record is None or (
        store._legacy_only
        and sequential_preset_family(record.document)
        == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
    ):
        raise SequentialAgentRunCompositionPresetValidationError(
            "Sequential preset projection is unavailable in this view."
        )
    return record


def require_same_family(current, document):
    if sequential_preset_family(current.document) != sequential_preset_family(document):
        raise SequentialAgentRunCompositionPresetValidationError(
            "Sequential preset family cannot change during replace."
        )


def require_family_change(current, expected_revision, document):
    if current.revision != expected_revision or sequential_preset_family(
        current.document
    ) == sequential_preset_family(document):
        raise SequentialAgentRunCompositionPresetValidationError(
            "Sequential preset family revision changed."
        )


def binding_parameters(record, binding):
    return {
        "preset_id": record.preset_id,
        "preset_revision": record.revision,
        "preset_family": SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
        **{key: binding.payload[key] for key in ("ordinal", "binding_id", "source_class")},
        "binding_digest": binding.digest,
        "binding_json": canonical_json_bytes(binding.payload).decode("utf-8"),
    }


def document_values(document):
    values = {field.name: getattr(document, field.name) for field in fields(document)}
    values["family"] = sequential_preset_family(document)
    values["memory_mode"] = document.memory_mode.value
    if "computer_selection_id" in values:
        values["computer_selection_id"] = values["computer_selection_id"].value
    if type(document) is SequentialAgentRunFunctionToolPresetDocument:
        values["function_tool_binding_set_digest"] = document.function_tool_bindings.digest
        values["function_tool_execution_profile"] = document.execution_profile
    return values


def active_model_record(preset_id, document, revision, created_at, updated_at):
    return AgentRunCompositionPresetRecord(
        preset_id,
        document,
        revision,
        AgentRunCompositionPresetStatus.ACTIVE,
        created_at,
        updated_at,
    )


def require_model_limit(value):
    if type(value) is not int or not 1 <= value <= 101:
        raise AgentRunCompositionPresetValidationError("Limit must be between 1 and 101.")


def require_model_default(current, value):
    if (
        current.status is not AgentRunCompositionPresetStatus.ACTIVE
        or current.revision != value.preset_revision
    ):
        raise AgentRunCompositionPresetValidationError(
            "Default composition preset is not current and active."
        )


def require_active_model_default(current):
    if current.status is not AgentRunCompositionPresetStatus.ACTIVE:
        raise AgentRunCompositionPresetValidationError("Default references a deleted preset.")
