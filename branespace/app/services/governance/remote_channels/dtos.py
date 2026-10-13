"""Private route-bound remote approval custody values."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from branespace.kernel.domain.governance.remote_channels import (
    RemoteActionBinding,
    RemoteChannelUnavailable,
    require_identity,
)

_GUARD = object()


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
