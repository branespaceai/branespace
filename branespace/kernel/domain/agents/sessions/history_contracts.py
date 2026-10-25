"""Conversation disclosure selection; model capacity is resolved per request.

The page size bounds one storage read, never the amount of admitted history.
Original source coverage is complete; only the selected compactor may derive a
smaller representation under the exact model budget.
"""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

CONVERSATION_HISTORY_PAGE_SIZE = 100
AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID = "conversation.turn.context_selection.v3"
AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION = 3
CONVERSATION_HISTORY_DISCLOSURE_CLASS = (
    "terminal_submitted_text_completed_outputs_and_selected_artifacts"
)
CONVERSATION_HISTORY_SELECTION_CONTRACT = {
    "schema_version": 3,
    "selection_policy": "complete_terminal_coverage_model_budget_compaction_v1",
    "submitted_text_states": ["completed", "failed", "cancelled"],
    "generated_text_states": ["completed"],
    "coverage": "ordered_exact_original_revisions",
    "derived_context": "profile_bound_compactor_and_independent_summary_authority",
    "capacity": "exact_native_request_effective_model_budget",
}
CONVERSATION_HISTORY_SELECTION_DIGEST = (
    "sha256:"
    + hashlib.sha256(
        json.dumps(
            CONVERSATION_HISTORY_SELECTION_CONTRACT,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
)


def valid_history_disclosure(classification: Any, selection: Mapping[str, Any]) -> bool:
    return (classification, selection.get("schema_id"), selection.get("digest")) == (
        CONVERSATION_HISTORY_DISCLOSURE_CLASS,
        AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
        CONVERSATION_HISTORY_SELECTION_DIGEST,
    )
