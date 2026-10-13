from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.channel_setup.service import (
    ChannelSetupConflict,
    ChannelSetupService,
    ChannelSetupUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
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
        storage_provider: ConversationStorageProvider,
        presenter_registry: object,
        shell_origin: str | None,
    ) -> None:
        self._service = ChannelSetupService(
            storage_provider=storage_provider,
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


def compose_channel_services(
    *,
    home,
    roots,
    mounted,
    storage_provider,
    presenter_registry,
    shell_origin,
    lifecycle_admission,
    database_is_current,
):
    """Compose the local channel host and its setup surface with one retained store."""
    from branespace.app.services.governance.remote_channels.supervisor import ChannelHostSupervisor

    supervisor = (
        ChannelHostSupervisor(
            home=home,
            roots=roots,
            mounted=mounted,
            storage_provider=storage_provider,
            lifecycle_admission=lifecycle_admission,
        )
        if database_is_current
        else None
    )
    endpoint = AppChannelSetupEndpoint(
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        supervisor=supervisor,
        storage_provider=storage_provider,
        presenter_registry=presenter_registry,
        shell_origin=shell_origin,
    )
    return supervisor, endpoint
