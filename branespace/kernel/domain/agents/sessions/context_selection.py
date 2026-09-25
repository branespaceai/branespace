"""Versioned, metadata-only conversation selection and disclosure contracts.

V1 remains readable with its original completed-pair meaning. Current V2 adds
only submitted text from failed/cancelled turns; exact scope digests prevent
older grants from authorizing that broader disclosure.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
    LEGACY_SELECTION_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    _CONTEXT_SELECTION_EVENT_SEQUENCE_LIMIT,
    _CONTEXT_SELECTION_EXECUTION_PROFILES,
    _CONTEXT_SELECTION_PROVIDER_ID_PATTERN,
    AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT,
    AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
    MAX_SESSION_SELECTION_BYTES,
    AgentSessionTurnValidationError,
    validate_object_id,
    validate_uuid,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    context_selection_event_payload as legacy_context_selection_event_payload,
)
from branespace.kernel.domain.substrate.events import validate_payload

_CONTEXT_SELECTION_EVENT_KEYS = frozenset(
    {
        "schema_id",
        "schema_version",
        "turn_id",
        "conversation_id",
        "execution_profile",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "candidate_watermark",
        "hard_limit_digest",
        "truncated",
        "selected_turns",
    }
)
_CONTEXT_SELECTION_CALLER_REQUIRED_KEYS = _CONTEXT_SELECTION_EVENT_KEYS - {
    "schema_id",
    "schema_version",
}
_CONTEXT_SELECTION_TURN_KEYS = frozenset(
    {
        "position",
        "turn_id",
        "state",
        "accepted_event_sequence",
        "submitted_message_id",
        "submitted_content_object_id",
        "output_message_id",
        "output_content_object_id",
        "turn_object_bytes",
        "turn_text_characters",
    }
)


def context_selection_event_payload(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(value, Mapping) and value.get("schema_id") == LEGACY_SELECTION_SCHEMA_ID:
        return legacy_context_selection_event_payload(value)
    if not isinstance(value, Mapping):
        raise AgentSessionTurnValidationError("context selection event payload must be an object.")
    input_keys = frozenset(value.keys())
    if (
        any(type(key) is not str for key in input_keys)
        or not _CONTEXT_SELECTION_CALLER_REQUIRED_KEYS.issubset(input_keys)
        or not input_keys.issubset(_CONTEXT_SELECTION_EVENT_KEYS)
    ):
        raise AgentSessionTurnValidationError("context selection event payload fields are invalid.")
    if "schema_id" in value and (
        type(value["schema_id"]) is not str
        or value["schema_id"] != AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID
    ):
        raise AgentSessionTurnValidationError("context selection schema id is invalid.")
    if "schema_version" in value and (
        type(value["schema_version"]) is not int
        or value["schema_version"] != AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION
    ):
        raise AgentSessionTurnValidationError("context selection schema version is invalid.")

    payload = dict(value)
    payload["schema_id"] = AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID
    payload["schema_version"] = AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION
    for field_name in ("turn_id", "conversation_id"):
        if type(payload[field_name]) is not str:
            raise AgentSessionTurnValidationError(f"context selection {field_name} is invalid.")
        payload[field_name] = validate_uuid(
            f"context selection {field_name}",
            payload[field_name],
        )
    if (
        type(payload["execution_profile"]) is not str
        or payload["execution_profile"] not in _CONTEXT_SELECTION_EXECUTION_PROFILES
    ):
        raise AgentSessionTurnValidationError("context selection execution profile is invalid.")
    for field_name in ("agent_provider_id", "agent_provider_plugin_id"):
        provider_id = payload[field_name]
        if (
            type(provider_id) is not str
            or _CONTEXT_SELECTION_PROVIDER_ID_PATTERN.fullmatch(provider_id) is None
            or len(provider_id.encode("utf-8")) > MAX_SESSION_SELECTION_BYTES
        ):
            raise AgentSessionTurnValidationError(f"context selection {field_name} is invalid.")
    candidate_watermark = payload["candidate_watermark"]
    if (
        type(candidate_watermark) is not int
        or not 1 <= candidate_watermark <= _CONTEXT_SELECTION_EVENT_SEQUENCE_LIMIT
    ):
        raise AgentSessionTurnValidationError("context selection candidate watermark is invalid.")
    if (
        type(payload["hard_limit_digest"]) is not str
        or payload["hard_limit_digest"] != AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST
    ):
        raise AgentSessionTurnValidationError("context selection hard-limit digest is invalid.")
    if type(payload["truncated"]) is not bool:
        raise AgentSessionTurnValidationError("context selection truncated flag is invalid.")
    selected_turns = payload.get("selected_turns")
    if (
        type(selected_turns) is not list
        or len(selected_turns) > AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT
    ):
        raise AgentSessionTurnValidationError("context selection turns are invalid.")

    normalized_turns: list[Mapping[str, Any]] = []
    selected_turn_ids: set[str] = set()
    selected_message_ids: set[str] = set()
    previous_event_sequence = 0
    aggregate_object_bytes = 0
    aggregate_text_characters = 0
    for position, turn in enumerate(selected_turns, start=1):
        if not isinstance(turn, Mapping) or frozenset(turn.keys()) != (
            _CONTEXT_SELECTION_TURN_KEYS
        ):
            raise AgentSessionTurnValidationError("context selection turn fields are invalid.")
        normalized_turn = dict(turn)
        state = normalized_turn["state"]
        if type(state) is not str or state not in {"completed", "failed", "cancelled"}:
            raise AgentSessionTurnValidationError("context selection turn state is invalid.")
        completed = state == "completed"
        if not completed and any(
            normalized_turn[key] is not None
            for key in (
                "output_message_id",
                "output_content_object_id",
            )
        ):
            raise AgentSessionTurnValidationError("unfinished assistant context is forbidden.")
        if type(normalized_turn["position"]) is not int or (
            normalized_turn["position"] != position
        ):
            raise AgentSessionTurnValidationError("context selection turn positions are invalid.")
        if type(normalized_turn["turn_id"]) is not str:
            raise AgentSessionTurnValidationError("context selection turn turn_id is invalid.")
        selected_turn_id = validate_uuid(
            "context selection turn turn_id",
            normalized_turn["turn_id"],
        )
        if selected_turn_id == payload["turn_id"] or selected_turn_id in selected_turn_ids:
            raise AgentSessionTurnValidationError(
                "context selection turn turn identities are invalid."
            )
        selected_turn_ids.add(selected_turn_id)
        accepted_event_sequence = normalized_turn["accepted_event_sequence"]
        if (
            type(accepted_event_sequence) is not int
            or accepted_event_sequence <= previous_event_sequence
            or accepted_event_sequence >= candidate_watermark
            or accepted_event_sequence > _CONTEXT_SELECTION_EVENT_SEQUENCE_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection turn event sequence is invalid."
            )
        previous_event_sequence = accepted_event_sequence
        message_fields = (
            ("submitted_message_id", "output_message_id")
            if completed
            else ("submitted_message_id",)
        )
        for message_field in message_fields:
            if type(normalized_turn[message_field]) is not str:
                raise AgentSessionTurnValidationError(
                    f"context selection turn {message_field} is invalid."
                )
            message_id = validate_uuid(
                f"context selection turn {message_field}",
                normalized_turn[message_field],
            )
            if message_id in selected_message_ids:
                raise AgentSessionTurnValidationError(
                    "context selection turn message identities are invalid."
                )
            selected_message_ids.add(message_id)
        object_fields = (
            ("submitted_content_object_id", "output_content_object_id")
            if completed
            else ("submitted_content_object_id",)
        )
        for object_field in object_fields:
            if type(normalized_turn[object_field]) is not str:
                raise AgentSessionTurnValidationError(
                    f"context selection turn {object_field} is invalid."
                )
            normalized_turn[object_field] = validate_object_id(
                f"context selection turn {object_field}",
                normalized_turn[object_field],
            )
        turn_object_bytes = normalized_turn["turn_object_bytes"]
        if (
            type(turn_object_bytes) is not int
            or not 1 <= turn_object_bytes <= AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection turn object bytes are invalid."
            )
        turn_text_characters = normalized_turn["turn_text_characters"]
        if (
            type(turn_text_characters) is not int
            or not 1 <= turn_text_characters <= AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection turn text characters are invalid."
            )
        aggregate_object_bytes += turn_object_bytes
        aggregate_text_characters += turn_text_characters
        if (
            aggregate_object_bytes > AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT
            or aggregate_text_characters > AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection turn aggregates exceed the hard limits."
            )
        normalized_turns.append(normalized_turn)
    payload["selected_turns"] = normalized_turns
    try:
        validate_payload(payload)
    except Exception as exc:
        raise AgentSessionTurnValidationError(
            "context selection event payload is invalid."
        ) from exc
    return payload
