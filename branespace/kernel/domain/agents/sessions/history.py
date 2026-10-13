"""A bounded terminal-turn candidate shared by concrete history projections."""

from dataclasses import dataclass

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState


@dataclass(frozen=True, slots=True)
class ConversationHistoryTurnCandidate:
    turn_id: str
    accepted_event_sequence: int
    submitted_message_id: str
    submitted_content_object_id: str
    output_message_id: str | None
    output_content_object_id: str | None
    state: AgentSessionTurnState = AgentSessionTurnState.COMPLETED


@dataclass(frozen=True, slots=True)
class PrivateHistoryTurn:
    turn_id: str
    accepted_event_sequence: int
    state: str
    submitted_message_id: str
    submitted_text_blocks: tuple[str, ...]
    output_message_id: str | None
    output_text_blocks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PrivateConversationHistory:
    conversation_id: str
    turns: tuple[PrivateHistoryTurn, ...]
    truncated: bool
    next_before_sequence: int | None
