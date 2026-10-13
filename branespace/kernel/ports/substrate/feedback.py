from typing import Protocol

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.feedback import FeedbackAssessment


class FeedbackUnavailable(RuntimeError):
    """The selected assessment history or private context cannot be read safely."""


class FeedbackStore(Protocol):
    def get(self, assessment_id: str) -> FeedbackAssessment | None: ...

    def receipt(self, command_id: str) -> FeedbackAssessment | None: ...

    def put(self, assessment: FeedbackAssessment) -> None: ...

    def for_context(
        self, *, actor_id: str, authority_id: str, brane_id: str, kind: str
    ) -> tuple[FeedbackAssessment, ...]: ...

    def context_revision(
        self, *, actor_id: str, authority_id: str, brane_id: str, kind: str
    ) -> int: ...

    def context_page(
        self,
        *,
        actor_id: str,
        authority_id: str,
        brane_id: str,
        kind: str,
        after: str = "",
        limit: int = 256,
    ) -> tuple[FeedbackAssessment, ...]: ...

    def rebuild(self, events: tuple[Event, ...]) -> None: ...
