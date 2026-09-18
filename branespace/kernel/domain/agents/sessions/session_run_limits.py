"""Captured ordinary-conversation limits; neither settings nor effect authority."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnValidationError,
    turn_event_payload,
)
from branespace.kernel.domain.substrate.events import Event, validate_payload

_LIMIT_FIELDS = {"computer_allowance", "delegation_lifetime_seconds"}
_PROFILES = {
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
}


@dataclass(frozen=True, slots=True)
class SequentialConversationRunLimits:
    computer_allowance: int = 16
    delegation_lifetime_seconds: int = 1800

    def __post_init__(self):
        for value, maximum in (
            (self.computer_allowance, 16),
            (self.delegation_lifetime_seconds, 3600),
        ):
            if type(value) is not int or not 1 <= value <= maximum:
                raise AgentSessionTurnValidationError("Conversation Run limits are invalid.")

    def payload(self):
        return {
            "computer_allowance": self.computer_allowance,
            "delegation_lifetime_seconds": self.delegation_lifetime_seconds,
        }

    def request_defaults(self):
        return {**self.payload(), "response_operators": None}


def captured_run_limits(value: object) -> SequentialConversationRunLimits:
    """Validate an explicitly supplied request, rejecting unsupported construction."""
    if not isinstance(value, Mapping) or set(value) != _LIMIT_FIELDS | {"response_operators"}:
        raise AgentSessionTurnValidationError("Conversation Run defaults are invalid.")
    if value["response_operators"] is not None:
        raise AgentSessionTurnValidationError(
            "Response filters are unavailable for this Agent Profile. "
            "Disable response filters before sending."
        )
    return SequentialConversationRunLimits(
        computer_allowance=value["computer_allowance"],
        delegation_lifetime_seconds=value["delegation_lifetime_seconds"],
    )


def accepted_turn_event_payload(value, *, run_limits=None):
    payload = dict(turn_event_payload(value))
    if run_limits is not None:
        if (
            type(run_limits) is not SequentialConversationRunLimits
            or payload.get("execution_profile") not in _PROFILES
        ):
            raise AgentSessionTurnValidationError("Captured Run limits require an Agent turn.")
        payload.update(schema_version=2, run_limits=run_limits.payload())
        validate_payload(payload)
    return payload


def run_limits_from_accepted_event(
    event: Event | None, *, claimed: AgentSessionTurnRecord
) -> SequentialConversationRunLimits:
    """Read one exact accepted fact; historical omission has fixed semantics."""
    if (
        event is None
        or event.id != claimed.accepted_event_id
        or event.sequence != claimed.accepted_event_sequence
        or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or event.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
        or claimed.execution_profile not in _PROFILES
    ):
        raise AgentSessionTurnValidationError("Accepted conversation Run limits are unavailable.")
    payload = event.payload
    expected = {
        "turn_id": claimed.turn_id,
        "conversation_id": claimed.conversation_id,
        "submitted_message_id": claimed.submitted_message_id,
        "submitted_content_object_id": claimed.submitted_content_object_id,
        "execution_profile": claimed.execution_profile,
        "preset_id": claimed.selection.preset_id,
        "preset_revision": claimed.selection.preset_revision,
        "agent_provider_id": claimed.selection.agent_provider_id,
        "agent_provider_plugin_id": claimed.selection.agent_provider_plugin_id,
        "conversation_authority_agent_provider_id": (
            claimed.conversation_authority_agent_provider_id
        ),
        "conversation_authority_agent_provider_plugin_id": (
            claimed.conversation_authority_agent_provider_plugin_id
        ),
        "web_presenter_session_id": claimed.web_presenter_session_id,
        "model_provider_id": claimed.selection.model_provider_id,
        "model_provider_plugin_id": claimed.selection.model_provider_plugin_id,
        "model_id": claimed.selection.model_id,
        "attachments": tuple(
            {
                "position": item.position,
                "artifact_id": item.artifact_id,
                "artifact_version_id": item.artifact_version_id,
                "content_object_id": item.content_object_id,
                "display_name": item.display_name,
                "media_type": item.media_type,
                "size_bytes": item.size_bytes,
            }
            for item in claimed.attachments
        ),
        "attachment_egress_confirmed": claimed.attachment_egress_confirmed,
        "command_origin": claimed.command_origin,
    }
    if any(payload.get(key) != value for key, value in expected.items()):
        raise AgentSessionTurnValidationError("Accepted conversation selection is inconsistent.")
    version = payload.get("schema_version")
    if type(version) is not int:
        raise AgentSessionTurnValidationError("Accepted conversation event version is invalid.")
    if version == 1 and "run_limits" not in payload:
        return SequentialConversationRunLimits()
    if version != 2 or set(payload) != set(expected) | {"schema_version", "run_limits"}:
        raise AgentSessionTurnValidationError("Accepted conversation Run limits are invalid.")
    limits = payload["run_limits"]
    if not isinstance(limits, Mapping) or set(limits) != _LIMIT_FIELDS:
        raise AgentSessionTurnValidationError("Accepted conversation Run limits are invalid.")
    return SequentialConversationRunLimits(**limits)
