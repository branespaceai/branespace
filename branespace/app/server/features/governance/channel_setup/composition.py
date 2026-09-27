from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.channel_setup.service import (
    ChannelSetupConflict,
    ChannelSetupService,
    ChannelSetupUnavailable,
)
from branespace.surfaces.http.features.governance.channel_setup.contracts import (
    ChannelSetupEndpointConflict,
    ChannelSetupEndpointInvalid,
    ChannelSetupEndpointUnavailable,
)


class AppChannelSetupEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        supervisor: object,
        presenter_registry: object,
        shell_origin: str | None,
    ) -> None:
        self._service = ChannelSetupService(
            home=app_home,
            roots=tuple(plugin_source_roots),
            mounted=mounted_runtime,
            supervisor=supervisor,
            presenter_registry=presenter_registry,
            shell_origin=shell_origin,
        )

    def catalog(self) -> Mapping[str, object]:
        try:
            return self._service.catalog()
        except ChannelSetupUnavailable:
            raise ChannelSetupEndpointUnavailable from None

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
    ) -> Mapping[str, object]:
        try:
            return self._service.command(
                operation=operation,
                action_id=action_id,
                plugin_id=plugin_id,
                route_id=route_id,
                payload=payload,
                authority_scope=authority_scope,
                presenter_session_id=presenter_session_id,
                request_origin=request_origin,
            )
        except ChannelSetupConflict:
            raise ChannelSetupEndpointConflict from None
        except ChannelSetupUnavailable:
            raise ChannelSetupEndpointUnavailable from None
        except ValueError:
            raise ChannelSetupEndpointInvalid from None
