"""Closed selectors for canonical context-operation candidate acquisition."""

from branespace.kernel.domain.model_context.budgets import ModelContextTarget
from branespace.kernel.domain.substrate.events import require_non_empty


def context_operation_parameters(
    *, conversation_id, model_target, compaction_provider_id, compaction_revision,
    profile_revision, before_sequence=None, limit=100,
):
    if type(model_target) is not ModelContextTarget:
        raise ValueError("context model target is invalid")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("context candidate limit is invalid")
    if before_sequence is not None and (
        type(before_sequence) is not int or not 1 <= before_sequence < 2**63
    ):
        raise ValueError("context candidate cursor is invalid")
    if compaction_revision is not None:
        require_non_empty("compaction_revision", compaction_revision)
    return {
        "context_conversation": require_non_empty("conversation_id", conversation_id),
        "context_provider": model_target.provider_id,
        "context_connection": model_target.connection_id,
        "context_model": model_target.model_id,
        "context_revision": model_target.revision,
        "context_compactor": require_non_empty("compaction_provider_id", compaction_provider_id),
        "context_compaction_revision": compaction_revision,
        "context_profile": require_non_empty("profile_revision", profile_revision),
        "context_before": before_sequence,
        "context_limit": limit,
    }
