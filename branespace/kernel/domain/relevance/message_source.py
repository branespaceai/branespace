"""Immutable Core message coordinates for replaceable relevance-source storage."""

from dataclasses import dataclass

MESSAGE_SOURCE_PLUGIN_ID = "ai.branespace.core.conversations"
MESSAGE_SOURCE_AUTHORITY_ID = MESSAGE_SOURCE_PLUGIN_ID + "/local"
MESSAGE_SOURCE_CORPUS_ID = "core.conversation.messages"
MAX_MESSAGE_SOURCE_PAGE = 256


@dataclass(frozen=True, slots=True)
class MessageRelevanceSource:
    message_id: str
    conversation_id: str
    turn_id: str
    content_object_id: str
    role: str
    eligible: bool
    source_event_sequence: int
    changed_event_sequence: int

    @property
    def reference(self) -> dict[str, str]:
        return {
            "authority_id": MESSAGE_SOURCE_AUTHORITY_ID,
            "brane_type_id": "core.message",
            "brane_id": self.message_id,
            "version_brane_type_id": "core.message",
            "version_brane_id": self.message_id,
        }


@dataclass(frozen=True, slots=True)
class MessageRelevanceChange:
    corpus_revision: int
    event_sequence: int
    source: MessageRelevanceSource
