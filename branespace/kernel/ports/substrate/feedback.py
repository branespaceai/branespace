from typing import Protocol

from branespace.kernel.domain.substrate.feedback import FeedbackAssessment


class FeedbackStore(Protocol):
    def get(self, assessment_id: str) -> FeedbackAssessment | None: ...

    def receipt(self, command_id: str) -> FeedbackAssessment | None: ...

    def put(self, assessment: FeedbackAssessment) -> None: ...

    def for_context(
        self, *, actor_id: str, authority_id: str, brane_id: str, kind: str
    ) -> tuple[FeedbackAssessment, ...]: ...
