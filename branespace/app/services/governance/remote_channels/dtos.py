"""Private route-bound remote approval custody values."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from branespace.kernel.domain.governance.remote_channels import (
    RemoteActionBinding,
    RemoteChannelUnavailable,
    parse_remote_input,
    require_identity,
    text_commitment,
)

_GUARD = object()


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

    def require_in_transaction(self, connection, transactions, scope):
        from .queries import _channel_authority

        self.require_current()
        transactions.require_active_for_connection(scope, connection=connection)
        authority = _channel_authority(connection, transactions)
        route = authority.require_active(self.binding.route_id, self.binding.revision)
        if (
            not route.configuration.allow_submit
            or route.configuration.binding(
                revision=route.revision,
                host_generation=self.binding.host_generation,
            )
            != self.binding
        ):
            raise RemoteChannelUnavailable("channel_turn_unavailable")
        return authority

    def record(self, connection, transactions, scope, *, now, result_event_id):
        authority = self.require_in_transaction(connection, transactions, scope)
        authority.record_admission(
            self.binding, self.message, not_before=self.transport.receiver._enabled_at,
            now=now, result_event_id=result_event_id, scope=scope,
        )
        self.transport.receive_admitted(connection, authority, self.message, scope)

    def __repr__(self):
        return "<private remote turn intake>"

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_turn_not_serializable")


@dataclass(frozen=True, slots=True, repr=False)
class _ChannelInvocationPreparation:
    app_home: Path
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str
    command_allowed: bool = True
    command_reason: str = "dedicated channel owner admitted"


class _ChannelDispatchCustody:
    """One attempt, minted only after the route owner's acknowledged commit."""

    __slots__ = ("_provider", "_payload_digest", "_claimed", "_lock")

    def __init__(self, provider, payload_digest, *, guard):
        if guard is not _GUARD:
            raise RemoteChannelUnavailable("channel_dispatch_unavailable")
        self._provider = provider
        self._payload_digest = payload_digest
        self._claimed = False
        self._lock = Lock()

    def claim(self, provider, payload_digest):
        with self._lock:
            if (
                self._claimed
                or self._provider != provider
                or self._payload_digest != payload_digest
            ):
                raise RemoteChannelUnavailable("channel_dispatch_unavailable")
            self._claimed = True

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_dispatch_not_serializable")

    def __repr__(self):
        return "<private one-use channel dispatch>"


@dataclass(slots=True, repr=False)
class _Pending:
    binding: RemoteActionBinding
    code: str
    deadline: float
    ready: bool = False
    failed_attempts: int = 0
    candidate: str | None = None
    message_id: str | None = None
    consumed: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class RemoteApprovalDecision:
    binding: RemoteActionBinding
    decision: str
    message_id: str
    message_commitment: str
    _guard: object = field(repr=False)

    def __post_init__(self):
        if (
            self._guard is not _GUARD
            or type(self.binding) is not RemoteActionBinding
            or type(self.decision) is not str
            or self.decision not in ("approve", "deny")
        ):
            raise RemoteChannelUnavailable("remote_decision_unavailable")
        require_identity(self.message_id)
