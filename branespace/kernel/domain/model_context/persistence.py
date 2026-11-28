"""Derived context is a brane graph; canonical source bodies are never replaced."""

from dataclasses import replace

from .budgets import ContextBudgetError
from .compaction import CompactionPhase, CompactionProgress

CONTEXT_OPERATION_BRANE = "core.context.operation"
CONTEXT_SUMMARY_BRANE = "core.context.summary"
CONTEXT_GENERATION_BRANE = "core.context.generation"
CONVERSATION_CONTEXT_OPERATION = "core.conversation.context_operation"
OPERATION_CONTEXT_GENERATION = "core.context.operation_generation"
SUMMARY_INPUT = "core.context.summary_input"
SUMMARY_COVERAGE = "core.context.summary_coverage"
GENERATION_UNIT = "core.context.generation_unit"
SUMMARY_CONTENT = "core.context.summary_content"
SUMMARY_CONTENT_SCHEMA = "core.context.summary.text.v1"
CONTEXT_EVENT_SOURCE = "kernel.context"
CONTEXT_OPERATION_STARTED = "kernel.context.operation.started"
CONTEXT_OPERATION_STATUS = "kernel.context.operation.status"
CONTEXT_INPUT_RECORDED = "kernel.context.input.recorded"
CONTEXT_COVERAGE_RECORDED = "kernel.context.coverage.recorded"
CONTEXT_UNIT_RECORDED = "kernel.context.unit.recorded"
CONTEXT_GENERATION_PUBLISHED = "kernel.context.generation.published"
CONTEXT_GENERATION_USED = "kernel.context.generation.used"
GENERATION_MODEL_INPUT = "core.context.generation_model_input"
CONTEXT_TOOL_SOURCE_BRANE = "core.context.tool_source"
CONVERSATION_TOOL_SOURCE = "core.conversation.context_tool_source"
TOOL_SOURCE_CONTENT = "core.context.tool_source_content"
TOOL_SOURCE_FACT = "core.context.tool_source_fact"
TOOL_SOURCE_SCHEMA = "core.context.tool_exchange.v1"
CONTEXT_TOOL_SOURCE_RECORDED = "kernel.context.tool_source.recorded"

CONTEXT_TERMINAL_PHASES = frozenset(
    {"completed", "failed", "cancelled", "interrupted", "outcome_unknown"}
)


def context_operation_status(events, operation_id):
    """Replay complete canonical progress, retaining its event-sequence revision."""
    previous = None
    for event in events:
        if event.source != CONTEXT_EVENT_SOURCE or event.payload["operation_id"] != operation_id:
            raise ContextBudgetError("context operation status evidence invalid")
        progress = CompactionProgress(**dict(event.payload))
        if previous is not None and previous.phase.value in CONTEXT_TERMINAL_PHASES:
            raise ContextBudgetError("context operation has competing terminal facts")
        previous = replace(progress, revision=event.sequence)
    return previous


def context_progress_needs_append(previous, progress):
    """Completion belongs to publication; equal terminal reporting is idempotent."""
    if previous is not None and previous.phase.value in CONTEXT_TERMINAL_PHASES:
        if replace(previous, revision=None) == replace(progress, revision=None):
            return False
        raise ContextBudgetError("context operation is already terminal")
    if progress.phase is CompactionPhase.COMPLETED:
        raise ContextBudgetError("completion requires atomic generation publication")
    if (
        previous is not None
        and previous.phase in {CompactionPhase.COMPACTING, CompactionPhase.SELECTING}
        and progress.phase is CompactionPhase.MEASURING
    ):
        raise ContextBudgetError("context operation cannot move backwards")
    return True
