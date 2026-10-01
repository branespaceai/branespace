"""Transport-neutral endpoint contract; no execution or provider access."""

from collections.abc import Mapping
from typing import Any, Protocol


class AgentDebuggerRejected(Exception):
    """The requested selector or trusted local access was rejected."""


class AgentDebuggerUnavailable(Exception):
    """Exact diagnostic ownership or required facts are unavailable."""


class AgentDebuggerNotFound(Exception):
    """The selected Profile or exact model Move was not found."""


class AgentDebuggerStale(Exception):
    """The selected Profile revision is no longer current."""


class AgentDebuggerEndpoint(Protocol):
    def inspect_profile(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> Mapping[str, Any]: ...

    def inspect_request(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        move_id: str,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> Mapping[str, Any]: ...

    def set_capture(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        enabled: bool,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> Mapping[str, Any]: ...

    def clear_capture(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> Mapping[str, Any]: ...
