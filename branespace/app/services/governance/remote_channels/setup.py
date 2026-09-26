"""Local pairing and Profile grant review; never channel-issued authority."""

from threading import current_thread
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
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
from .queries import _channel_records


def channel_provider_calls(*, home, roots, mounted, plugin_id):
    return _ChannelProviderCalls(
        home=home,
        roots=roots,
        mounted=mounted,
        plugin_id=plugin_id,
        _guard=_GUARD,
    )


def inspect_channel_destinations(calls, *, settings, direction):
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
        command_origin="local.cli",
        require_authority=lambda: True,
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
):
    """Reinspect the exact locally reviewed destination before creating an inactive route."""
    import json

    selected = to_json_compatible(destination)
    settings = json.loads(selected["settings_json"])
    candidates = inspect_channel_destinations(
        calls,
        settings=inspection_settings,
        direction=selected["direction"],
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
    provider = calls.require_current(CHANNEL_RECEIVE_CAPABILITY)
    sessions = AgentSessionService(app_home=calls.home, plugin_source_roots=calls.roots)
    session = sessions.create_session(
        command_origin="local.cli",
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
    )
    with _channel_records(calls.home) as (authority, tx), tx.transaction() as scope:
        return authority.create_route(config, actor_id="local.node.operator", scope=scope)


class _ChannelGrantReview:
    """Local, exact-route policy preview. No message, presenter session or Run custody."""

    presenter_id = REMOTE_RUN_PRESENTER_ID
    approval_method = REMOTE_RUN_APPROVAL_METHOD

    def __init__(self, calls, route_id):
        if type(calls) is not _ChannelProviderCalls:
            raise RemoteChannelUnavailable("channel_grant_review_unavailable")
        self.calls, self.home = calls, calls.home
        self.host_generation = calls.mounted.computer_resources.host_generation_id
        self._thread = current_thread()
        with _channel_records(self.home) as (authority, _):
            self.route = authority.route(route_id)
        self.actor_id = self.route.configuration.binding(
            revision=self.route.revision,
            host_generation=self.host_generation,
        ).actor_id
        self.require_current()

    def require_current(self):
        if current_thread() is not self._thread:
            raise RemoteChannelUnavailable("channel_grant_review_unavailable")
        config = self.route.configuration
        provider = self.calls.require_current(
            CHANNEL_RECEIVE_CAPABILITY,
            runtime_revision=config.runtime_revision,
        )
        with _channel_records(self.home) as (authority, _):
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
