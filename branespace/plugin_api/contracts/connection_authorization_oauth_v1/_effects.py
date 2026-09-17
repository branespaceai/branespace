"""The four frozen metadata-only packages from ADR-160; no dispatcher."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar

from branespace.kernel.domain.substrate.json_values import freeze_json_like

from ._values import (
    SIGNED_64_MAX,
    OAuthContractValidationError,
    digest,
    identity,
    record,
    value_digest,
)

OAUTH_STEWARD_PLUGIN_ID = "ai.branespace.core.connections"
OAUTH_AUTHORIZATION_PROFILE_ID = "connection.authorization.oauth.authorization_code_pkce.v1"

# Canonical pre-amendment events remain readable. These identities are never
# selected for a new dispatch: live admission seals the current package/manifest.
RECORDED_PRE_AMENDMENT_CONTRACTS = freeze_json_like(
    {
        "metadata": "sha256:2fe7a48b49bb38d78f3b5628c749a00bed958f0cbde44a99760771d43f615fb5",
        "browser_launch": "sha256:743069bcdced2f28e1062f0a0b220191ce35bb11224c9bc783ac3cd7346236f8",
        "code_exchange": "sha256:851bbe70948e128fa54824aa17408c6ede1cfee01e309d3b09f677ff9ba93452",
        "refresh": "sha256:1ca3194716cf173a57e1d5e049b708091c019c821740f8f26b2c0ac56d2c8a93",
    }
)


@dataclass(frozen=True, slots=True)
class OAuthEffectPackage:
    capability_name: str
    provider_id: str
    effect_kind: str
    risk_class: str
    contract_digest: str
    package: Mapping

    @property
    def contract_id(self):
        return self.package["contract_id"]


def _package(suffix, provider, effect, risk, contract_digest):
    capability = "connection.authorization.oauth." + suffix
    authority = (
        "sole manifest-declared ai.branespace.core.connections caller and exact five-field "
        "refresh-maintenance grant"
        if effect == "refresh"
        else "dedicated one-shot local-operator initiator under the exact phase-specific consumed approval"
    )
    document = (
        f"# {capability}.semantics.v1\n\n"
        f"- Effect: exactly one sealed {effect} effect, provided only by the fixed activated "
        "ai.branespace.core.connections provider under ADR-160.\n"
        f"- Authority: {authority}. Generic invocation and generic payload tracing reject this capability.\n"
        "- Custody: request and response contain only operation metadata and commitments. "
        "Bounded protocol material crosses nonserializable effect context, sealed transport, "
        "and one-use result sink only. No token, state, code, verifier, endpoint body, vault "
        "reference, client authentication, or private wrapper is serializable.\n"
        "- Protocol: exact prevalidated client registration and pure adapter, Authorization "
        "Code plus PKCE S256, one RFC 8707 resource, RFC 9207 response validation according "
        "to authenticated server metadata, and distinct strict public network policies. "
        "Metadata discovery uses the bounded MCP challenge and RFC 8414/OIDC sequence. "
        "Client identity setup has its own reviewed capability. No redirects or automatic "
        "replay of an external effect; expanded permissions require fresh consent.\n"
        "- Settlement: the sink privately validates one operation-affine result; its exact "
        "commitment must match the public response. Provider success cannot publish "
        "credentials. The host independently validates custody, eligible candidate fact, "
        "lease and pointer CAS; possible unresolved credential mutation remains "
        "outcome_unknown without retry."
    )

    def fixed_string(size):
        return {"type": "string", "minLength": size, "maxLength": size}

    def schema(role, properties):
        return {
            "schema_id": capability + "." + role + ".v1",
            "schema_language": "branespace.closed_json_schema.v1",
            "schema": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            },
        }

    return OAuthEffectPackage(
        capability,
        OAUTH_STEWARD_PLUGIN_ID + "." + provider,
        effect,
        risk,
        contract_digest,
        freeze_json_like(
            {
                "contract_id": capability + ".v1",
                "capability_name": capability,
                "semantic_profile": {
                    "profile_id": capability + ".semantics.v1",
                    "media_type": "text/markdown;charset=utf-8",
                    "document": document,
                },
                "request_schema": schema(
                    "request",
                    {
                        "schema_version": {"type": "integer", "const": 1},
                        "operation_id": fixed_string(36),
                        "effect_kind": {"type": "string", "enum": [effect]},
                        "authority_scope_digest": fixed_string(71),
                        "operation_seal_digest": fixed_string(71),
                        "deadline_epoch_ms": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": SIGNED_64_MAX,
                        },
                        "nonce": fixed_string(64),
                    },
                ),
                "response_schema": schema(
                    "response",
                    {
                        "schema_version": {"type": "integer", "const": 1},
                        "operation_id": fixed_string(36),
                        "outcome": {
                            "type": "string",
                            "enum": [
                                "succeeded",
                                "failed_no_effect",
                                "action_required",
                                "outcome_unknown",
                            ],
                        },
                        "private_result_commitment_digest": fixed_string(71),
                        "private_payload_serialized": {"type": "boolean", "const": False},
                    },
                ),
            }
        ),
    )


OAUTH_METADATA_READ = _package(
    "metadata.read",
    "oauth_metadata",
    "metadata",
    "high",
    "sha256:53b9770a699c276036c2f15ea451ec0f10b753dc35452ea6cda48435e2c5719b",
)
OAUTH_BROWSER_LAUNCH = _package(
    "browser.launch",
    "oauth_browser_launch",
    "browser_launch",
    "high",
    "sha256:cb765e31c9480b4741a79bd5f6c0df869cba47ed604f5758ca2497b39d39a709",
)
OAUTH_CODE_EXCHANGE = _package(
    "code.exchange",
    "oauth_code_exchange",
    "code_exchange",
    "critical",
    "sha256:094078a26ccbfb578334716c74f080d08b8a1c05bcdf47c0511756ceb0ebe6ee",
)
OAUTH_TOKEN_REFRESH = _package(
    "token.refresh",
    "oauth_token_refresh",
    "refresh",
    "critical",
    "sha256:63e2da8156ffa4a2528e44228a6214687076df46d1b8e798ea2cb063b2a08726",
)


@dataclass(frozen=True, slots=True, repr=False)
class _Request:
    payload: Mapping
    PACKAGE: ClassVar[OAuthEffectPackage]

    def __post_init__(self):
        item = record(
            self.payload,
            {
                "schema_version",
                "operation_id",
                "effect_kind",
                "authority_scope_digest",
                "operation_seal_digest",
                "deadline_epoch_ms",
                "nonce",
            },
        )
        if type(item["schema_version"]) is not int or item["schema_version"] != 1:
            raise OAuthContractValidationError("oauth_effect_request_invalid")
        if type(item["effect_kind"]) is not str or item["effect_kind"] != self.PACKAGE.effect_kind:
            raise OAuthContractValidationError("oauth_effect_request_invalid")
        identity(item["operation_id"])
        digest(item["authority_scope_digest"])
        digest(item["operation_seal_digest"])
        if (
            type(item["deadline_epoch_ms"]) is not int
            or not 1 <= item["deadline_epoch_ms"] <= SIGNED_64_MAX
        ):
            raise OAuthContractValidationError("oauth_effect_request_invalid")
        if type(item["nonce"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", item["nonce"]):
            raise OAuthContractValidationError("oauth_effect_request_invalid")
        object.__setattr__(self, "payload", freeze_json_like(item))

    @classmethod
    def from_payload(cls, value):
        return cls(value)

    @property
    def digest(self):
        return value_digest(self.PACKAGE.package["request_schema"]["schema_id"], self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class _Response:
    payload: Mapping
    PACKAGE: ClassVar[OAuthEffectPackage]

    def __post_init__(self):
        item = record(
            self.payload,
            {
                "schema_version",
                "operation_id",
                "outcome",
                "private_result_commitment_digest",
                "private_payload_serialized",
            },
        )
        if type(item["schema_version"]) is not int or item["schema_version"] != 1:
            raise OAuthContractValidationError("oauth_effect_response_invalid")
        identity(item["operation_id"])
        digest(item["private_result_commitment_digest"])
        if (
            type(item["outcome"]) is not str
            or item["outcome"]
            not in {"succeeded", "failed_no_effect", "action_required", "outcome_unknown"}
            or item["private_payload_serialized"] is not False
        ):
            raise OAuthContractValidationError("oauth_effect_response_invalid")
        object.__setattr__(self, "payload", freeze_json_like(item))

    @classmethod
    def from_payload(cls, value):
        return cls(value)

    @property
    def digest(self):
        return value_digest(self.PACKAGE.package["response_schema"]["schema_id"], self.payload)


class OAuthMetadataReadRequest(_Request):
    __slots__ = ()
    PACKAGE = OAUTH_METADATA_READ


class OAuthBrowserLaunchRequest(_Request):
    __slots__ = ()
    PACKAGE = OAUTH_BROWSER_LAUNCH


class OAuthCodeExchangeRequest(_Request):
    __slots__ = ()
    PACKAGE = OAUTH_CODE_EXCHANGE


class OAuthTokenRefreshRequest(_Request):
    __slots__ = ()
    PACKAGE = OAUTH_TOKEN_REFRESH


class OAuthMetadataReadResponse(_Response):
    __slots__ = ()
    PACKAGE = OAUTH_METADATA_READ


class OAuthBrowserLaunchResponse(_Response):
    __slots__ = ()
    PACKAGE = OAUTH_BROWSER_LAUNCH


class OAuthCodeExchangeResponse(_Response):
    __slots__ = ()
    PACKAGE = OAUTH_CODE_EXCHANGE


class OAuthTokenRefreshResponse(_Response):
    __slots__ = ()
    PACKAGE = OAUTH_TOKEN_REFRESH
