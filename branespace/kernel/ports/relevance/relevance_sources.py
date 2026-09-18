"""Bounded source reads supplied by the host for one sealed relevance query."""

from typing import Any, Protocol


class RelevanceQuerySourceReader(Protocol):
    def read_focus_page(
        self, *, after: str = "", limit: int = 128, include_text: bool = False
    ) -> dict[str, Any]: ...

    def read_feedback_page(self, *, after: str = "", limit: int = 256) -> dict[str, Any]: ...

    def embed_focus_page(self, *, after: str = "", limit: int = 16) -> dict[str, Any]: ...
