"""Closed transport-neutral text channel values; all provider results are evidence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from branespace.kernel.domain.governance.remote_channels import (
    RemoteChannelUnavailable,
    RemoteRouteBinding,
    require_identity,
)

CHANNEL_INSPECT_CAPABILITY = "channel.inspect"
CHANNEL_RECEIVE_CAPABILITY = "channel.receive_text"
CHANNEL_SEND_CAPABILITY = "channel.send_text"
CHANNEL_TRANSPORT_CAPABILITIES = frozenset(
    (
        CHANNEL_INSPECT_CAPABILITY,
        CHANNEL_RECEIVE_CAPABILITY,
        CHANNEL_SEND_CAPABILITY,
    )
)
CHANNEL_CONTRACT_STEWARD = "ai.branespace.core.conversations"
CHANNEL_RECEIVER_CONTEXT_ID = "channel.receive.context.v1"


@dataclass(frozen=True, slots=True, repr=False)
class ChannelIncomingText:
    external_id: str
    account_id: str
    chat_id: str
    participant_id: str
    direction: str
    created_at: str
    text: str

    def __post_init__(self):
        for name in ("external_id", "account_id", "chat_id", "participant_id"):
            require_identity(getattr(self, name))
        if type(self.direction) is not str or self.direction not in ("incoming", "self"):
            raise ValueError("invalid_channel_direction")
        if type(self.created_at) is not str or len(self.created_at) > 64:
            raise ValueError("invalid_channel_timestamp")
        if datetime.fromisoformat(self.created_at).utcoffset() is None:
            raise ValueError("invalid_channel_timestamp")
        if (
            type(self.text) is not str
            or not self.text
            or "\0" in self.text
            or len(self.text.encode("utf-8")) > 16_384
        ):
            raise ValueError("invalid_channel_text")


def require_channel_message(message, binding, *, direction, not_before, now):
    """Recheck bounded evidence at queue admission and the original owner's CAS."""
    if type(message) is not ChannelIncomingText or type(binding) is not RemoteRouteBinding:
        raise RemoteChannelUnavailable("channel_message_unavailable")
    if (message.account_id, message.chat_id, message.participant_id, message.direction) != (
        binding.account_id,
        binding.chat_id,
        binding.participant_id,
        direction,
    ):
        raise RemoteChannelUnavailable("channel_message_route_mismatch")
    if (
        type(not_before) is not datetime
        or type(now) is not datetime
        or not_before.utcoffset() is None
        or now.utcoffset() is None
        or now < not_before
    ):
        raise RemoteChannelUnavailable("channel_clock_unavailable")
    created = datetime.fromisoformat(message.created_at)
    if created < not_before or not -30 <= (now - created).total_seconds() <= 120:
        raise RemoteChannelUnavailable("channel_message_not_fresh")
