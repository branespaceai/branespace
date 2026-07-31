from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.governance.commands import (
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
)


class CommandPolicyConfigurationError(ValueError):
    """Raised when command policy descriptors are invalid."""


class CommandPolicyDenied(PermissionError):
    """Raised when a command request is denied by policy."""


class CommandPolicy:
    def __init__(self, *, descriptors: Iterable[CommandDescriptor] = ()) -> None:
        self._descriptors_by_name: dict[str, CommandDescriptor] = {}
        for descriptor in descriptors:
            if descriptor.name in self._descriptors_by_name:
                raise CommandPolicyConfigurationError(
                    f"duplicate command descriptor: {descriptor.name}."
                )
            self._descriptors_by_name[descriptor.name] = descriptor

    def decide(self, request: CommandRequest) -> CommandDecision:
        descriptor = self._descriptors_by_name.get(request.command_name)
        if descriptor is None:
            return CommandDecision(
                command_name=request.command_name,
                origin=request.origin,
                allowed=False,
                reason=f"unknown command: {request.command_name}.",
            )

        if request.origin not in descriptor.allowed_origins:
            return CommandDecision(
                command_name=request.command_name,
                origin=request.origin,
                allowed=False,
                reason=(
                    f"command {request.command_name} is not allowed from origin {request.origin}."
                ),
            )

        return CommandDecision(
            command_name=request.command_name,
            origin=request.origin,
            allowed=True,
            reason="command origin allowed.",
        )

    def require_allowed(self, request: CommandRequest) -> CommandDecision:
        decision = self.decide(request)
        if not decision.allowed:
            raise CommandPolicyDenied(decision.reason)
        return decision
