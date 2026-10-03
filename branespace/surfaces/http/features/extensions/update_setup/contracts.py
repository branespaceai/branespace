from typing import Protocol


class UpdateSetupUnavailable(RuntimeError):
    """Current owner facts could not be safely inspected."""


class UpdateSetupEndpoint(Protocol):
    def inspect(self, **query) -> dict: ...
