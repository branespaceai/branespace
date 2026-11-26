from typing import Protocol

from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable


class OperationalRequestConflict(Exception):
    """The selected failure revision or recovery request is no longer current."""


class OperationalUnavailable(OperationalStatusUnavailable):
    """A complete operational projection or recovery service is unavailable."""

    def __init__(self, message="", *, reason="operational_status_unavailable"):
        super().__init__(message)
        # Only these host-owned facts may cross the HTTP boundary, never prose.
        self.reason = (
            reason
            if type(reason) is str
            and reason
            in {
                "operational_reporting_incomplete",
                "operational_startup_check_failed",
                "operational_reporting_pending",
            }
            else "operational_status_unavailable"
        )


class OperationalNotFound(Exception):
    """The requested failure does not exist."""


class OperationalEndpoint(Protocol):
    def status(self, *, after: str = "", limit: int = 50) -> dict: ...

    def acknowledge_reporting_gap(self, *, gap_id: str, history_digest: str) -> dict: ...

    def history(self, *, failure_id: str, after: str = "", limit: int = 50) -> dict: ...

    def recover(
        self,
        *,
        failure_id: str,
        action_id: str,
        expected_revision: int,
        request_id: str,
    ) -> dict: ...
