"""Fixed operator admission to the launch owner's private restart mechanism."""

from collections.abc import Callable
from dataclasses import dataclass

from branespace.kernel.domain.governance.commands import (
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.services.commands import CommandPolicy

_POLICY = CommandPolicy(
    descriptors=(CommandDescriptor("shell.runtime.restart", (LOCAL_HTTP_COMMAND_ORIGIN,)),)
)


@dataclass(frozen=True)
class AppRuntimeRestartCommand:
    generation_id: str
    requester: Callable[[], bool] | None

    def admit(self, *, expected_generation_id: str, command_origin: str) -> str:
        _POLICY.require_allowed(CommandRequest("shell.runtime.restart", command_origin))
        if self.requester is None:
            return "unavailable"
        if expected_generation_id != self.generation_id:
            return "stale_generation"
        return "accepted"

    def request_after_response(self) -> bool:
        return self.requester() if self.requester is not None else False
