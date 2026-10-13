"""Bounded source reads supplied by the host for one sealed relevance query."""

from typing import Any, Protocol

from branespace.kernel.domain.relevance.message_source import (
    MessageRelevanceChange,
    MessageRelevanceSource,
)


class RelevanceMessageSourceStore(Protocol):
    """Core's rebuildable immutable-message projection, without ranking or content."""

    def current_revision(self) -> tuple[int, int]: ...

    def count(self) -> int: ...

    def growth_preserves_messages(self, *, after_revision: int, minimum_revision: int) -> bool: ...

    def get(self, message_id: str) -> MessageRelevanceSource | None: ...

    def focus_page(
        self, conversation_id: str, *, after: str = "", limit: int = 256
    ) -> tuple[MessageRelevanceSource, ...]: ...

    def focus_revision(self, conversation_id: str) -> tuple[int, int]: ...

    def list_changes(
        self, *, after_revision: int, through_revision: int, limit: int
    ) -> tuple[MessageRelevanceChange, ...]: ...


class RelevanceQuerySourceReader(Protocol):
    def read_focus_page(
        self, *, after: str = "", limit: int = 128, include_text: bool = False
    ) -> dict[str, Any]: ...

    def read_feedback_page(self, *, after: str = "", limit: int = 256) -> dict[str, Any]: ...

    def embed_focus_page(self, *, after: str = "", limit: int = 16) -> dict[str, Any]: ...
