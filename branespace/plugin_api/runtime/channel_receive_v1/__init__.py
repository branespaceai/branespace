"""Inert value and protocol surface for one revocable text receiver."""

from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_RECEIVER_CONTEXT_ID,
    ChannelIncomingText,
)
from branespace.kernel.ports.governance.remote_channels import ChannelReceiveContext

__all__ = ("CHANNEL_RECEIVER_CONTEXT_ID", "ChannelIncomingText", "ChannelReceiveContext")
