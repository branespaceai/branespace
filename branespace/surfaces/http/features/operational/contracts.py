from typing import Protocol


class OperationalRequestConflict(Exception):
    """The selected failure revision or recovery request is no longer current."""


class OperationalUnavailable(Exception):
    """A complete operational projection or recovery service is unavailable."""


class OperationalNotFound(Exception):
    """The requested failure does not exist."""


class OperationalEndpoint(Protocol):
    def status(self, *, after: str = "", limit: int = 50) -> dict: ...

    def history(self, *, failure_id: str, after: str = "", limit: int = 50) -> dict: ...

    def recover(
        self,
        *,
        failure_id: str,
        action_id: str,
        expected_revision: int,
        request_id: str,
    ) -> dict: ...
