from typing import Protocol

from branespace.kernel.domain.substrate.feedback import FeedbackCommand


class FeedbackEndpoint(Protocol):
    def inspect(self, command: FeedbackCommand) -> dict: ...

    def record(self, command: FeedbackCommand) -> dict: ...
