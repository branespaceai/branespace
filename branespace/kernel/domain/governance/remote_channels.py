"""Exact remote decisions. A control code is correlation, never a grant."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible

REMOTE_CHANNEL_COMMAND_ORIGIN = "remote.channel"
APPROVAL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_APPROVAL_SECONDS = 300
MAX_APPROVAL_ATTEMPTS = 5
MAX_REVIEW_UTF8_BYTES = 12_000
_CODE = re.compile(r"[A-HJ-NP-Z2-9]{8}\Z")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


class RemoteChannelUnavailable(RuntimeError):
    """A content-free refusal, with no effect or retry implication."""


def require_identity(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > 512
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError("invalid_remote_identity")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError("invalid_remote_identity") from None
    return value


def text_commitment(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True, repr=False)
class RemoteRouteBinding:
    route_id: str
    revision: int
    host_generation: str
    provider_id: str
    runtime_revision: str
    account_id: str
    chat_id: str
    participant_id: str
    session_id: str
    profile_id: str
    profile_revision: str

    def __post_init__(self):
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("invalid_remote_revision")
        for name in self.__dataclass_fields__:
            if name != "revision":
                require_identity(getattr(self, name))

    @property
    def actor_id(self) -> str:
        # Handles never enter actor diagnostics or prompts.
        return "remote.channel:" + text_commitment(self.route_id)[7:]

    def approval_context(self, turn_id: str) -> dict:
        require_identity(turn_id)
        return {
            "route_id": self.route_id,
            "route_revision": self.revision,
            "host_generation": self.host_generation,
            "conversation_id": self.session_id,
            "turn_id": turn_id,
            "route_commitment": text_commitment(
                canonical_json_bytes(
                    {name: getattr(self, name) for name in self.__dataclass_fields__}
                ).decode("utf-8")
            ),
        }


def require_remote_approval_context(value: object) -> None:
    """Validate the content-free route commitment, never confer its authority."""
    if not isinstance(value, Mapping) or set(value) != {
        "route_id",
        "route_revision",
        "host_generation",
        "conversation_id",
        "turn_id",
        "route_commitment",
    }:
        raise ValueError("invalid_remote_approval_context")
    if type(value["route_revision"]) is not int or value["route_revision"] < 1:
        raise ValueError("invalid_remote_approval_context")
    for name in ("route_id", "host_generation", "conversation_id", "turn_id"):
        require_identity(value[name])
    if type(value["route_commitment"]) is not str or not _DIGEST.fullmatch(
        value["route_commitment"]
    ):
        raise ValueError("invalid_remote_approval_context")


@dataclass(frozen=True, slots=True, repr=False)
class RemoteActionBinding:
    route: RemoteRouteBinding
    turn_id: str
    run_id: str
    operation_id: str
    review_commitment: str

    def __post_init__(self):
        if type(self.route) is not RemoteRouteBinding:
            raise ValueError("invalid_remote_route")
        for value in (self.turn_id, self.run_id, self.operation_id):
            require_identity(value)
        if type(self.review_commitment) is not str or not _DIGEST.fullmatch(self.review_commitment):
            raise ValueError("invalid_remote_commitment")


@dataclass(frozen=True, slots=True, repr=False)
class RemoteControl:
    kind: str
    value: str


def parse_remote_input(text: str) -> RemoteControl:
    """The transport removes its self-chat prefix before this exact host parser."""
    if type(text) is not str or not text or len(text.encode("utf-8")) > 16_384 or "\0" in text:
        raise ValueError("invalid_remote_text")
    if not text.startswith("/"):
        return RemoteControl("message", text)
    verb, separator, value = text[1:].partition(" ")
    if verb in ("approve", "deny"):
        if not separator or not _CODE.fullmatch(value):
            raise ValueError("invalid_remote_decision")
        return RemoteControl(verb, value)
    if verb in ("status", "cancel", "new") and not separator:
        return RemoteControl(verb, "")
    raise ValueError("invalid_remote_control")


CHANNEL_EVENT_SOURCE = "kernel.remote_channels"
CHANNEL_EVENT_TYPE = "kernel.remote_channel.recorded"
CHANNEL_CONTROL_EVENT_TYPE = "kernel.remote_channel.control_received"
CHANNEL_LOCAL_ACTOR = "local.node.operator"
CHANNEL_ROUTE_STATES = frozenset(("inactive", "enabled", "paused", "revoked"))


@dataclass(frozen=True, slots=True, repr=False)
class ChannelHostPolicy:
    """Locally reviewed host execution limits, separate from provider settings."""

    computer_predicates: tuple[Mapping, ...]
    computer_allowance: int
    lifetime_seconds: int

    def __post_init__(self):
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
            _validate_computer_predicates,
        )

        if (
            not isinstance(self.computer_predicates, Sequence)
            or isinstance(self.computer_predicates, str | bytes)
            or not 1 <= len(self.computer_predicates) <= 16
        ):
            raise ValueError("invalid_channel_host_policy")
        predicates = _validate_computer_predicates(
            [to_json_compatible(item) for item in self.computer_predicates]
        )
        if any(p["approval_requirement"] != "per_operation" for p in predicates) or any(
            type(value) is not int or not 1 <= value <= 86_400
            for value in (self.computer_allowance, self.lifetime_seconds)
        ):
            raise ValueError("invalid_channel_host_policy")
        object.__setattr__(
            self, "computer_predicates", tuple(freeze_json_like(p) for p in predicates)
        )

    def payload(self):
        return {
            "schema_version": 1,
            "computer_predicates": [to_json_compatible(item) for item in self.computer_predicates],
            "computer_allowance": self.computer_allowance,
            "lifetime_seconds": self.lifetime_seconds,
        }

    @classmethod
    def from_payload(cls, value):
        if (
            not isinstance(value, Mapping)
            or set(value)
            != {"schema_version", "computer_predicates", "computer_allowance", "lifetime_seconds"}
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
        ):
            raise ValueError("invalid_channel_host_policy")
        return cls(
            value["computer_predicates"], value["computer_allowance"], value["lifetime_seconds"]
        )


@dataclass(frozen=True, slots=True, repr=False)
class ChannelRouteConfiguration:
    """Locally reviewed exact configuration; no grants are inferred from it."""

    route_id: str
    provider_id: str
    plugin_id: str
    runtime_revision: str
    account_id: str
    chat_id: str
    participant_id: str
    session_id: str
    profile_id: str
    profile_revision: str
    transport_settings: Mapping
    allow_submit: bool
    allow_review: bool
    allow_reply: bool
    direction: str = field(kw_only=True)
    host_policy: ChannelHostPolicy | None = field(default=None, kw_only=True)

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if name == "host_policy":
                if value is not None and type(value) is not ChannelHostPolicy:
                    object.__setattr__(self, name, ChannelHostPolicy.from_payload(value))
            elif name.startswith("allow_"):
                if type(value) is not bool:
                    raise ValueError("invalid_channel_authorization")
            elif name == "direction":
                if type(value) is not str or value not in ("incoming", "self"):
                    raise ValueError("invalid_channel_direction")
            elif name == "transport_settings":
                from branespace.kernel.domain.capabilities.contract_encoding import (
                    canonical_json_bytes,
                )

                frozen = freeze_json_like(value)
                if not isinstance(frozen, Mapping) or len(canonical_json_bytes(frozen)) > 8192:
                    raise ValueError("invalid_channel_transport_settings")
                object.__setattr__(self, name, frozen)
            else:
                require_identity(value)

    def payload(self) -> dict:
        result = {
            name: to_json_compatible(getattr(self, name))
            for name in self.__dataclass_fields__
            if name != "host_policy"
        }
        if self.host_policy is not None:
            result["host_policy"] = self.host_policy.payload()
        return result

    def binding(self, *, revision: int, host_generation: str) -> RemoteRouteBinding:
        return RemoteRouteBinding(
            self.route_id,
            revision,
            host_generation,
            self.provider_id,
            self.runtime_revision,
            self.account_id,
            self.chat_id,
            self.participant_id,
            self.session_id,
            self.profile_id,
            self.profile_revision,
        )


@dataclass(frozen=True, slots=True, repr=False)
class ChannelRoute:
    configuration: ChannelRouteConfiguration
    revision: int
    state: str
    source_event_id: str

    def __post_init__(self):
        if (
            type(self.configuration) is not ChannelRouteConfiguration
            or type(self.revision) is not int
            or self.revision < 1
            or type(self.state) is not str
            or self.state not in CHANNEL_ROUTE_STATES
        ):
            raise ValueError("invalid_channel_route")
        require_identity(self.source_event_id)


@dataclass(frozen=True, slots=True)
class ChannelDelivery:
    delivery_id: str
    route_id: str
    route_revision: int
    source_event_id: str
    content_commitment: str
    purpose: str
    chunk: int
    state: str
    event_id: str

    def __post_init__(self):
        for value in (self.delivery_id, self.route_id, self.source_event_id, self.event_id):
            require_identity(value)
        if (
            type(self.route_revision) is not int
            or self.route_revision < 1
            or type(self.chunk) is not int
            or not 0 <= self.chunk < 64
            or self.purpose not in ("answer", "approval", "status")
            or self.state not in ("dispatching", "accepted", "outcome_unknown")
            or type(self.content_commitment) is not str
            or not _DIGEST.fullmatch(self.content_commitment)
        ):
            raise ValueError("invalid_channel_delivery")


@dataclass(frozen=True, slots=True)
class ChannelDispatchIntent:
    delivery: ChannelDelivery
    fresh: bool
