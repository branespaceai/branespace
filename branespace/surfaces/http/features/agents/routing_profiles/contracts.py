"""Transport-facing routing Profile failures."""

from typing import Protocol


class RoutingProfileRejected(RuntimeError):
    def __init__(self, code: str | None = None):
        self.code = (
            code
            if type(code) is str
            and code in {"routing_profile_router_changed", "routing_profile_revision_changed"}
            else None
        )
        super().__init__("Routing Profile or review changed.")


class RoutingProfileNotFound(RuntimeError):
    pass


class RoutingProfileUnavailable(RuntimeError):
    pass


class RoutingProfileOutcomeUnknown(RoutingProfileUnavailable):
    pass


class RoutingProfilesEndpoint(Protocol):
    """Authenticated configuration controls; all provider execution lives elsewhere."""

    def require_surface(
        self,
        *,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
        mutation: bool = False,
    ) -> None: ...

    def get(
        self,
        *,
        profile_id: str,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> dict: ...

    def list_profiles(
        self,
        *,
        limit: int,
        after_profile_id: str | None,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> dict: ...

    def choices(
        self, *, authority_scope: str, shell_origin: str | None, presenter_session_id: str
    ) -> dict: ...

    def mutate(
        self,
        *,
        operation: str,
        authority_scope: str,
        shell_origin: str,
        presenter_session_id: str,
        **values,
    ) -> dict: ...

    def availability(
        self,
        *,
        profile_id: str,
        expected_revision: str,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> dict: ...

    def review(
        self,
        *,
        profile_id: str,
        expected_revision: str,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> dict: ...

    def authorize(
        self,
        *,
        profile_id: str,
        expected_revision: str,
        authority_scope: str,
        shell_origin: str,
        presenter_session_id: str,
        **values,
    ) -> dict: ...

    def close(self) -> None: ...
