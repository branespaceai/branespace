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

from .commands import _ChannelRouteTransport
from .queries import _channel_authority, _channel_records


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

    def record(self, connection, transactions, scope, *, rejection=None):
        self.require_current()
        transactions.require_active_for_connection(scope, connection=connection)
        authority = _channel_authority(connection, transactions)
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
        self.transport.receive_admitted(connection, authority, self.message, scope)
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
    with _channel_records(transport.calls.home) as (authority, tx), tx.transaction() as scope:
        return control.record(tx._connection, tx, scope, rejection=rejection)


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
    )
