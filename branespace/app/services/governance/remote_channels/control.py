"""Exact-session controls, committed with the original cancellation owner."""

from datetime import UTC, datetime

from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_RECEIVE_CAPABILITY,
    ChannelIncomingText,
    require_channel_message,
)
from branespace.kernel.domain.governance.remote_channels import (
    RemoteChannelUnavailable,
    parse_remote_input,
    text_commitment,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import TransactionScope

from .commands import _ChannelRouteTransport
from .dtos import _GUARD
from .queries import _authority_from_session, _channel_records


class _ChannelTurnAdmission:
    """Host-owned intake for one ordinary message; never a generic command credential."""

    def __init__(self, transport, message, *, guard):
        from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText

        from .commands import _ChannelRouteTransport

        if (
            guard is not _GUARD
            or type(transport) is not _ChannelRouteTransport
            or type(message) is not ChannelIncomingText
            or parse_remote_input(message.text).kind != "message"
        ):
            raise RemoteChannelUnavailable("channel_turn_unavailable")
        self.transport, self.message = transport, message
        self.binding = transport.binding
        self.idempotency_key = (
            "channel-" + text_commitment(self.binding.route_id + ":" + message.external_id)[7:]
        )
        self.authority_scope = self.binding.actor_id + ":" + str(self.binding.revision)
        self.require_current()

    def require_current(self):
        from branespace.kernel.domain.governance.channel_transport import (
            CHANNEL_SEND_CAPABILITY,
            require_channel_message,
        )

        if not self.transport.receiver.active:
            raise RemoteChannelUnavailable("channel_turn_unavailable")
        self.transport.require_current(CHANNEL_SEND_CAPABILITY)
        require_channel_message(
            self.message,
            self.binding,
            direction=self.transport.route.configuration.direction,
            not_before=self.transport.receiver._enabled_at,
            now=datetime.now(UTC),
        )

    def require_selection(self, *, home, session_id, preset_id, preset_revision, text_blocks):
        self.require_current()
        if (
            home != self.transport.calls.home
            or session_id != self.binding.session_id
            or (preset_id, preset_revision)
            != (self.binding.profile_id, self.binding.profile_revision)
            or tuple(text_blocks) != (self.message.text,)
        ):
            raise RemoteChannelUnavailable("channel_turn_selection_unavailable")

    def require_in_session(self, storage, scope):
        self.require_current()
        storage.require_participants(scope)
        authority = _authority_from_session(storage)
        route = authority.require_active(self.binding.route_id, self.binding.revision)
        if (
            not route.configuration.allow_submit
            or route.configuration.binding(
                revision=route.revision, host_generation=self.binding.host_generation
            )
            != self.binding
        ):
            raise RemoteChannelUnavailable("channel_turn_unavailable")
        return authority

    def record_in_session(self, storage, scope, *, now, result_event_id):
        authority = self.require_in_session(storage, scope)
        authority.record_admission(
            self.binding,
            self.message,
            not_before=self.transport.receiver._enabled_at,
            now=now,
            result_event_id=result_event_id,
            scope=scope,
        )
        self.transport.receive_admitted(storage, authority, self.message, scope)

    def __repr__(self):
        return "<private remote turn intake>"

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_turn_not_serializable")


class _ChannelControlAdmission:
    def __init__(self, transport, message):
        if (
            type(transport) is not _ChannelRouteTransport
            or type(message) is not ChannelIncomingText
        ):
            raise RemoteChannelUnavailable("channel_control_unavailable")
        self.transport, self.message, self.binding = transport, message, transport.binding
        self.control = parse_remote_input(message.text)
        self.idempotency_key = (
            "channel-" + text_commitment(self.binding.route_id + ":" + message.external_id)[7:]
        )
        self.authority_scope = self.binding.actor_id + ":" + str(self.binding.revision)
        self.require_current()

    def require_current(self):
        self.transport.require_current(CHANNEL_RECEIVE_CAPABILITY)
        require_channel_message(
            self.message,
            self.binding,
            direction=self.transport.route.configuration.direction,
            not_before=self.transport.receiver._enabled_at,
            now=datetime.now(UTC),
        )

    def record_in_session(
        self, storage: ConversationStorageSession, scope: TransactionScope, *, rejection=None
    ):
        storage.require_participants(scope)
        return self.record_with_authority(
            _authority_from_session(storage), scope, rejection=rejection
        )

    def record_with_authority(self, authority, scope, *, rejection=None):
        self.require_current()
        authority.transactions.require_active(scope)
        if (
            authority.require_active(self.binding.route_id, self.binding.revision)
            != self.transport.route
        ):
            raise RemoteChannelUnavailable("channel_control_unavailable")
        result = authority.record_control(
            self.binding,
            self.message,
            action=None,
            not_before=self.transport.receiver._enabled_at,
            now=datetime.now(UTC),
            scope=scope,
            rejection=rejection,
        )
        self.transport.receive_admitted(authority.transactions, authority, self.message, scope)
        return result

    def require_cancel(
        self, *, home, session_id, origin, actor_id, authority_scope, idempotency_key
    ):
        self.require_current()
        if (
            self.control.kind != "cancel"
            or home != self.transport.calls.home
            or session_id != self.binding.session_id
            or origin != "remote.channel"
            or actor_id != self.binding.actor_id
            or authority_scope != self.authority_scope
            or idempotency_key != self.idempotency_key
        ):
            raise RemoteChannelUnavailable("channel_cancellation_unavailable")

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_control_not_serializable")


def record_channel_notice(transport, message, *, rejection=None):
    control = _ChannelControlAdmission(transport, message)
    with (
        _channel_records(transport.calls._storage_provider, readonly=False) as (authority, tx),
        tx.transaction() as scope,
    ):
        return control.record_with_authority(authority, scope, rejection=rejection)


def cancel_channel_turn(transport, message, *, turn_id):
    from branespace.app.services.agents.sessions.lifecycle.turn_state import cancel_turn

    control = _ChannelControlAdmission(transport, message)
    return cancel_turn(
        app_home=transport.calls.home,
        clock=lambda: datetime.now(UTC),
        session_id=control.binding.session_id,
        turn_id=turn_id,
        authority_scope=control.authority_scope,
        idempotency_key=control.idempotency_key,
        actor_id=control.binding.actor_id,
        origin="remote.channel",
        _remote_control=control,
        storage_provider=transport.calls._storage_provider,
    )


def new_channel_session(transport, message):
    from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session

    control = _ChannelControlAdmission(transport, message)
    return create_session(
        app_home=transport.calls.home,
        clock=lambda: datetime.now(UTC),
        authority_scope=control.authority_scope,
        idempotency_key=control.idempotency_key,
        actor_id=control.binding.actor_id,
        origin="remote.channel",
        _remote_control=control,
        storage_provider=transport.calls._storage_provider,
    )
