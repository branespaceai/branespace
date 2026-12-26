"""Native sequential profile records for the four server adapters."""

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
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
)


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
