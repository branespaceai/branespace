"""Closed v1 channel transport contracts, stewarded by Core Conversations.

The provider-specific settings JSON is bounded inert data, never a callback,
credential, recipient selector supplied by an inbound message, or authority.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractPackage,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
)
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_CONTRACT_STEWARD,
    CHANNEL_INSPECT_CAPABILITY,
    CHANNEL_RECEIVE_CAPABILITY,
    CHANNEL_SEND_CAPABILITY,
)
from branespace.kernel.domain.governance.remote_channels import require_identity
from branespace.kernel.domain.substrate.json_values import freeze_json_like


def _object(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _string(maximum=512):
    return {"type": "string", "minLength": 1, "maxLength": maximum}


_VERSION = {"type": "integer", "const": 1}
_DIRECTION = {"type": "string", "enum": ["incoming", "self"]}
_ROUTE = _object(
    account_id=_string(),
    chat_id=_string(),
    participant_id=_string(),
    direction=_DIRECTION,
    settings_json=_string(8192),
)
_DESTINATION = _object(
    account_id=_string(),
    chat_id=_string(),
    participant_id=_string(),
    direction=_DIRECTION,
    settings_json=_string(8192),
    label=_string(),
)
_COMMON = (
    "All calls require the dedicated Core channel owner and current registered high-risk "
    "capability grants. Generic invocation is forbidden. Registration is inert. Settings "
    "are canonical bounded provider-owned JSON with no credentials; the local operator "
    "selects them. No remote message may select settings, provider, account, chat or path. "
    "Account, chat, participant, direction and settings are exact immutable route facts. "
    "Provider evidence confers no user or agent authority. No implicit fallback, helper "
    "installation, login service, private framework injection or network listener is allowed."
)


def _package(name, request, response, semantics):
    return CapabilityContractPackage(
        name + ".v1",
        name,
        CapabilityContractSemanticProfile(
            name + ".semantics.v1",
            CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
            _COMMON + "\n\n" + semantics,
        ),
        CapabilityContractSchema(
            name + ".request.v1", CAPABILITY_CONTRACT_SCHEMA_LANGUAGE, request
        ),
        CapabilityContractSchema(
            name + ".response.v1", CAPABILITY_CONTRACT_SCHEMA_LANGUAGE, response
        ),
    )


CHANNEL_CONTRACTS = MappingProxyType(
    {
        CHANNEL_INSPECT_CAPABILITY: _package(
            CHANNEL_INSPECT_CAPABILITY,
            _object(schema_version=_VERSION, settings_json=_string(8192), direction=_DIRECTION),
            _object(
                schema_version=_VERSION,
                destinations={
                    "type": "array",
                    "items": _DESTINATION,
                    "minItems": 0,
                    "maxItems": 50,
                },
            ),
            "Inspection is explicitly local setup only. It returns at most 50 direct-text "
            "destinations with exact account and participant evidence; no message bodies. "
            "It may inspect the selected helper and chat metadata but may not send or listen.",
        ),
        CHANNEL_RECEIVE_CAPABILITY: _package(
            CHANNEL_RECEIVE_CAPABILITY,
            _object(schema_version=_VERSION, route=_ROUTE),
            _object(schema_version=_VERSION, state={"type": "string", "const": "stopped"}),
            "Receive requires a live channel.receive.context.v1 supplied by Core. The handler "
            "owns one subscription and offers ChannelIncomingText evidence only while the "
            "context is active. It starts at the current tail, never replays offline messages, "
            "checks exact account and direct-chat membership before offering, rejects old or "
            "future messages, groups, attachments, reactions and identified forwards/quotes, "
            "and suppresses host echoes. Self-chat requires !brane and strips that prefix. "
            "Loss, overflow, identity drift or context revocation closes the helper and intake; "
            "no automatic restart. No message admission, model call or approval occurs here.",
        ),
        CHANNEL_SEND_CAPABILITY: _package(
            CHANNEL_SEND_CAPABILITY,
            _object(schema_version=_VERSION, route=_ROUTE, text=_string(16384)),
            _object(
                schema_version=_VERSION,
                state={
                    "type": "string",
                    "enum": ["accepted", "outcome_unknown"],
                },
            ),
            "Send requires a committed one-use Core dispatch intent and independently current "
            "output or approval-disclosure authority. The text is complete host-approved output "
            "or an exact review, at most 16384 UTF-8 bytes, prefixed [Branespace]. It sends once "
            "to the sealed direct route using the locally selected native transport, without "
            "falling back to another protocol or recipient. "
            "It never accepts a recipient from text. Accepted means native helper acceptance, "
            "not delivery. Any uncertain dispatch result remains outcome_unknown, never retried. "
            "The dedicated helper is closed after this call, on every outcome.",
        ),
    }
)
CHANNEL_CONTRACT_DIGESTS = MappingProxyType(
    {
        name: capability_contract_digest(steward_plugin_id=CHANNEL_CONTRACT_STEWARD, package=value)
        for name, value in CHANNEL_CONTRACTS.items()
    }
)
_BUDGET = CapabilityContractInstanceValidationBudget(
    max_depth=8,
    max_nodes=2000,
    max_string_utf8_bytes=600_000,
    max_array_items=50,
    max_integer_bits=64,
)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("invalid_channel_settings")
        result[key] = value
    return result


def channel_settings(value: str) -> Mapping:
    """Bound and snapshot canonical, shallow provider settings before use."""
    try:
        if type(value) is not str or len(value.encode("utf-8")) > 8192:
            raise ValueError
        decoded = json.loads(value, object_pairs_hook=_pairs)
        if type(decoded) is not dict or canonical_json_bytes(decoded).decode("utf-8") != value:
            raise ValueError
        # Provider settings are a closed provider-specific flat object. Nested
        # opaque structures cannot conceal another command or configuration tree.
        if len(decoded) > 32 or any(
            type(key) is not str or not key or len(key) > 64 or type(item) not in (str, int, bool)
            for key, item in decoded.items()
        ):
            raise ValueError
        return freeze_json_like(decoded)
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise ValueError("invalid_channel_settings") from None


def validate_channel_payload(name: str, value, *, response=False):
    """Closed bounded validation with content-free rejection diagnostics."""
    try:
        package = CHANNEL_CONTRACTS[name]
        schema = package.response_schema if response else package.request_schema
        validate_capability_contract_instance(schema, value, budget=_BUDGET)
        settings = []
        routes = []
        if response and name == CHANNEL_INSPECT_CAPABILITY:
            routes.extend(value["destinations"])
        elif not response and name != CHANNEL_INSPECT_CAPABILITY:
            routes.append(value["route"])
        elif not response:
            settings.append(value["settings_json"])
        for route in routes:
            for field in ("account_id", "chat_id", "participant_id"):
                require_identity(route[field])
            settings.append(route["settings_json"])
        for setting in settings:
            channel_settings(setting)
        if not response and name == CHANNEL_SEND_CAPABILITY:
            text = value["text"]
            if (
                not text.startswith("[Branespace] ")
                or "\0" in text
                or len(text.encode("utf-8")) > 16384
            ):
                raise ValueError
        return freeze_json_like(value)
    except Exception:
        raise ValueError("invalid_channel_contract_payload") from None
