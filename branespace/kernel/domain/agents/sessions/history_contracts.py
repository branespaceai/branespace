"""Closed historical and current conversation-text disclosure policies."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT = 20
AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT = 21
AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT = 10
AGENT_SESSION_HISTORY_SELECTED_MESSAGE_LIMIT = 20
AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT = 4 * 1024 * 1024
AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT = 8 * 1024 * 1024
AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT = 12_000
LEGACY_SELECTION_CONTRACT = {
    "schema_version": 1,
    "candidate_earlier_turn_limit": AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT,
    "candidate_fetch_limit": AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    "selected_earlier_turn_limit": AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT,
    "selected_earlier_message_limit": AGENT_SESSION_HISTORY_SELECTED_MESSAGE_LIMIT,
    "content_object_byte_limit": AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT,
    "aggregate_object_byte_limit": AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
    "aggregate_text_character_limit": AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
    "selection_policy": "newest_whole_completed_pairs_stop_first_overflow_v1",
}
LEGACY_SELECTION_DIGEST = (
    "sha256:"
    + hashlib.sha256(
        json.dumps(
            LEGACY_SELECTION_CONTRACT,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
)

LEGACY_SELECTION_SCHEMA_ID = "conversation.turn.context_selection.v1"

AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID = "conversation.turn.context_selection.v2"
AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION = 2
CONVERSATION_HISTORY_DISCLOSURE_CLASS = (
    "terminal_submitted_text_completed_outputs_and_selected_artifacts"
)
LEGACY_DISCLOSURE_CLASS = "completed_conversation_text_and_selected_artifacts"
AGENT_SESSION_HISTORY_LIMIT_CONTRACT = {
    **LEGACY_SELECTION_CONTRACT,
    "schema_version": 2,
    "selection_policy": "newest_whole_terminal_turns_stop_first_overflow_v2",
    "submitted_text_states": ["completed", "failed", "cancelled"],
    "generated_text_states": ["completed"],
}
AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST = (
    "sha256:"
    + hashlib.sha256(
        json.dumps(
            AGENT_SESSION_HISTORY_LIMIT_CONTRACT,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
)


def valid_history_disclosure(classification: Any, selection: Mapping[str, Any]) -> bool:
    """Admit exact historical/current contracts, never mix their authority."""
    return (classification, selection.get("schema_id"), selection.get("digest")) in (
        (LEGACY_DISCLOSURE_CLASS, LEGACY_SELECTION_SCHEMA_ID, LEGACY_SELECTION_DIGEST),
        (
            CONVERSATION_HISTORY_DISCLOSURE_CLASS,
            AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
            AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
        ),
    )
