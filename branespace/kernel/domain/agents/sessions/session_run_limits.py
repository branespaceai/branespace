"""Captured ordinary-conversation limits; neither settings nor effect authority."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
    AgentRunSequentialResponseConstructionSelection,
    AgentRunSequentialResponseConstructionValidationError,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnValidationError,
    turn_event_payload,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.events import Event, validate_payload

_LIMIT_FIELDS = {"computer_allowance", "delegation_lifetime_seconds"}
_PROFILES = {
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
}


@dataclass(frozen=True, slots=True)
class SequentialConversationRunLimits:
    computer_allowance: int
    delegation_lifetime_seconds: int
    response_operators: tuple[str, ...] | None = None

    def __post_init__(self):
        for value in (self.computer_allowance, self.delegation_lifetime_seconds):
            if type(value) is not int or not 1 <= value <= MAX_EXACT_INTEGER:
                raise AgentSessionTurnValidationError("Conversation Run limits are invalid.")
        if self.response_operators is not None:
            try:
                selection = AgentRunSequentialResponseConstructionSelection(
                    {
                        "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
                        "schema_version": 1,
                        "operator_provider_ids": self.response_operators,
                    }
                )
            except AgentRunSequentialResponseConstructionValidationError:
                raise AgentSessionTurnValidationError(
                    "Conversation response filters are invalid."
                ) from None
            object.__setattr__(self, "response_operators", selection.operator_provider_ids)

    def payload(self):
        return {
            "computer_allowance": self.computer_allowance,
            "delegation_lifetime_seconds": self.delegation_lifetime_seconds,
        }

    def request_defaults(self):
        return {
            **self.payload(),
            "response_operators": (
                None if self.response_operators is None else list(self.response_operators)
            ),
        }


def captured_run_limits(value: object) -> SequentialConversationRunLimits:
    """Capture an explicit request without resolving routes or granting authority."""
    if not isinstance(value, Mapping) or set(value) != _LIMIT_FIELDS | {"response_operators"}:
        raise AgentSessionTurnValidationError("Conversation Run defaults are invalid.")
    return SequentialConversationRunLimits(
        computer_allowance=value["computer_allowance"],
        delegation_lifetime_seconds=value["delegation_lifetime_seconds"],
        response_operators=value["response_operators"],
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
        if run_limits.response_operators is not None:
            payload.update(schema_version=3, response_operators=list(run_limits.response_operators))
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
    fields = set(expected) | {"schema_version"}
    if version == 1 and set(payload) == fields:
        # Historical v1 events omitted the envelope. Only their decoder retains
        # this fixed interpretation; new requests capture explicit current policy.
        return SequentialConversationRunLimits(16, 1800)
    if version not in (2, 3) or set(payload) != fields | {"run_limits"} | (
        {"response_operators"} if version == 3 else set()
    ):
        raise AgentSessionTurnValidationError("Accepted conversation Run limits are invalid.")
    limits = payload["run_limits"]
    if not isinstance(limits, Mapping) or set(limits) != _LIMIT_FIELDS:
        raise AgentSessionTurnValidationError("Accepted conversation Run limits are invalid.")
    operators = payload.get("response_operators")
    if version == 3 and operators is None:
        raise AgentSessionTurnValidationError("Accepted conversation response filters are invalid.")
    return SequentialConversationRunLimits(**limits, response_operators=operators)
