from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol


class ChannelSetupEndpointInvalid(ValueError):
    pass


class ChannelSetupEndpointConflict(RuntimeError):
    pass


class ChannelSetupEndpointUnavailable(RuntimeError):
    pass


class ChannelSetupEndpoint(Protocol):
    def catalog(self) -> Mapping[str, object]: ...

    def command(
        self,
        *,
        operation: str,
        action_id: str,
        plugin_id: str | None,
        route_id: str | None,
        payload: Mapping[str, object],
        authority_scope: str,
        presenter_session_id: str,
        request_origin: str,
    ) -> Mapping[str, object]: ...
