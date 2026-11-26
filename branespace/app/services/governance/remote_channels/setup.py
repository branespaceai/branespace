"""Local pairing and Profile grant review; never channel-issued authority."""

from contextlib import nullcontext
from threading import current_thread
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
    REMOTE_RUN_APPROVAL_METHOD,
    REMOTE_RUN_PRESENTER_ID,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_INSPECT_CAPABILITY,
    CHANNEL_RECEIVE_CAPABILITY,
)
from branespace.kernel.domain.governance.remote_channels import (
    ChannelRouteConfiguration,
    RemoteChannelUnavailable,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .commands import _ChannelProviderCalls
from .dtos import _GUARD
from .queries import _authority_from_session, _channel_provider, _channel_records


def channel_provider_calls(*, home, roots, mounted, plugin_id):
    return _ChannelProviderCalls(
        home=home,
        roots=roots,
        mounted=mounted,
        plugin_id=plugin_id,
        _guard=_GUARD,
    )


def inspect_channel_destinations(
    calls, *, settings, direction, command_origin="local.cli", require_authority=None
):
    """Caller is the local setup surface, with an existing inspect capability grant."""
    if type(calls) is not _ChannelProviderCalls:
        raise RemoteChannelUnavailable("channel_setup_unavailable")
    return calls.invoke(
        CHANNEL_INSPECT_CAPABILITY,
        {
            "schema_version": 1,
            "settings_json": canonical_json_bytes(settings).decode(),
            "direction": direction,
        },
        command_origin=command_origin,
        require_authority=require_authority or (lambda: True),
    )["destinations"]


def pair_channel(
    calls,
    *,
    destination,
    inspection_settings,
    profile_id,
    profile_revision,
    allow_submit,
    allow_reply,
    allow_review,
    remote_catalog=None,
    command_origin="local.cli",
    host_policy=None,
    require_authority=None,
):
    """Reinspect the exact locally reviewed destination before creating an inactive route."""
    import json

    selected = to_json_compatible(destination)
    settings = json.loads(selected["settings_json"])
    candidates = inspect_channel_destinations(
        calls,
        settings=inspection_settings,
        direction=selected["direction"],
        command_origin=command_origin,
        require_authority=require_authority,
    )
    if sum(to_json_compatible(item) == selected for item in candidates) != 1:
        raise RemoteChannelUnavailable("channel_pairing_destination_changed")
    profile = prepare_function_tool_profile(
        home=calls.home,
        plugin_source_roots=calls.roots,
        mounted_runtime=calls.mounted,
        preset_id=profile_id,
        expected_revision=profile_revision,
        remote_catalog=remote_catalog,
    )
    provider = _channel_provider(calls.runtime, calls.plugin_id, CHANNEL_RECEIVE_CAPABILITY)
    sessions = AgentSessionService(
        app_home=calls.home,
        plugin_source_roots=calls.roots,
        storage_provider=calls._storage_provider,
    )
    if require_authority is not None and require_authority() is not True:
        raise RemoteChannelUnavailable("channel_setup_authority_unavailable")
    session = sessions.create_session(
        command_origin=command_origin,
        authority_scope=f"app_home:{calls.home}",
        idempotency_key=str(uuid4()),
    ).session
    config = ChannelRouteConfiguration(
        str(uuid4()),
        provider.provider_id,
        calls.plugin_id,
        provider.runtime_artifact_revision,
        selected["account_id"],
        selected["chat_id"],
        selected["participant_id"],
        session.session_id,
        profile.record.preset_id,
        profile.record.revision,
        settings,
        allow_submit=allow_submit,
        allow_review=allow_review,
        allow_reply=allow_reply,
        direction=selected["direction"],
        host_policy=host_policy,
    )
    if require_authority is not None and require_authority() is not True:
        raise RemoteChannelUnavailable("channel_setup_authority_unavailable")
    with (
        _channel_records(calls._storage_provider, readonly=False) as (authority, tx),
        tx.transaction() as scope,
    ):
        return authority.create_route(config, actor_id="local.node.operator", scope=scope)


class _ChannelGrantReview:
    """Local, exact-route policy preview. No message, presenter session or Run custody."""

    presenter_id = REMOTE_RUN_PRESENTER_ID
    approval_method = REMOTE_RUN_APPROVAL_METHOD

    def __init__(self, calls, route_id, *, command_origin="local.cli", surface=None):
        if type(calls) is not _ChannelProviderCalls:
            raise RemoteChannelUnavailable("channel_grant_review_unavailable")
        self.calls, self.home = calls, calls.home
        if command_origin not in ("local.cli", "local.http") or (
            command_origin == "local.http" and surface is None
        ):
            raise RemoteChannelUnavailable("channel_grant_review_unavailable")
        self.command_origin, self.surface = command_origin, surface
        self.host_generation = calls.mounted.computer_resources.host_generation_id
        self._thread = current_thread()
        with _channel_records(self.calls._storage_provider) as (authority, _):
            self.route = authority.route(route_id)
        self.actor_id = self.route.configuration.binding(
            revision=self.route.revision,
            host_generation=self.host_generation,
        ).actor_id
        self.require_current()

    def require_current(self, *, storage_session=None, transaction_scope=None):
        if current_thread() is not self._thread:
            raise RemoteChannelUnavailable("channel_grant_review_unavailable")
        if self.command_origin == "local.http":
            from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
                _surface_authority_scope,
            )

            surface = self.surface
            _surface_authority_scope(surface, app_home=self.home)
            if (
                surface.command_origin != "local.http"
                or surface.presenter_registry is None
                or surface.presenter_session_id is None
                or surface.presenter_registry.resolve_active_successor(
                    presenter_session_id=surface.presenter_session_id,
                    shell_origin=surface.shell_origin,
                    actor_id="local.node.operator",
                    authority_scope=f"app_home:{self.home}",
                    host_generation_id=self.host_generation,
                )
                is None
            ):
                raise RemoteChannelUnavailable("channel_grant_review_unavailable")
        config = self.route.configuration
        with observe_runtime_publications(
            (self.calls.participant,),
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        ) as observed:
            self.calls.participant._require_current(
                runtime_snapshot=self.calls.runtime,
                home=self.home,
                plugin_source_roots=self.calls.roots,
                runtime_observation=observed,
            )
        provider = _channel_provider(
            self.calls.runtime,
            self.calls.plugin_id,
            CHANNEL_RECEIVE_CAPABILITY,
            runtime_revision=config.runtime_revision,
        )
        with (
            nullcontext((_authority_from_session(storage_session), storage_session))
            if storage_session is not None
            else _channel_records(self.calls._storage_provider)
        ) as (authority, _):
            if (
                authority.route(config.route_id) != self.route
                or self.route.state == "revoked"
                or provider.provider_id != config.provider_id
                or config.plugin_id != self.calls.plugin_id
                or self.host_generation != self.calls.mounted.computer_resources.host_generation_id
            ):
                raise RemoteChannelUnavailable("channel_grant_review_unavailable")

    def __repr__(self):
        return "<local channel Profile grant review>"

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_grant_review_not_serializable")
