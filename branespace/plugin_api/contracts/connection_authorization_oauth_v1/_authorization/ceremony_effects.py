"""Closed pending-attempt and one-shot browser/exchange metadata; no protocol secrets."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest

from .._discovery.metadata_effects import (
    INVOCATION_FIELDS,
    INVOCATION_SCHEMA_ID,
    SEAL_EXCLUDED,
    validate_operator_effect,
)
from .._operation_records.operations import positive_integer
from .._protocol.effects import (
    OAUTH_BROWSER_LAUNCH,
    OAUTH_CODE_EXCHANGE,
    OAuthBrowserLaunchRequest,
    OAuthCodeExchangeRequest,
)
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)
from .ceremony_approvals import OAuthCeremonyApproval

PENDING_SCHEMA_ID = "connection.authorization.oauth.pending_attempt.v1"
PARAMETERS_SCHEMA_ID = "connection.authorization.oauth.authorization_parameters.v1"
_PENDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "operation_id",
        "authorization_id",
        "lease_generation",
        "generation",
        "bundle_revision",
        "approval_id",
        "approval_record_digest",
        "network_binding_digest",
        "resource_indicator_digest",
        "resource_endpoint_binding_digest",
        "state_digest",
        "pkce_challenge_digest",
        "authorization_parameters_digest",
        "issued_at_epoch_ms",
        "deadline_epoch_ms",
    )
)
_SCOPE_FIELDS = frozenset(
    (
        "operation_id",
        "authorization_id",
        "lease_generation",
        "approval_id",
        "approval_record_digest",
        "pending_record_digest",
        "state_digest",
        "authorization_parameters_digest",
        "network_binding_digest",
        "resource_indicator_digest",
        "resource_endpoint_binding_digest",
        "registration_selection_digest",
        "registration_record_digest",
        "adapter_selection_digest",
        "issuer_selection_digest",
        "authorization_server_candidates_digest",
        "protected_resource_metadata_digest",
        "authorization_server_metadata_digest",
        "requested_scopes_digest",
        "bearer_response_guard_digest",
        "destination_digest",
        "callback_digest",
    )
)
_EXCHANGE_SCOPE_FIELDS = _SCOPE_FIELDS | {"network_policy_id", "network_policy_digest"}


def _invalid():
    raise OAuthContractValidationError("oauth_ceremony_effect_invalid")


def authorization_parameters_digest(value):
    return value_digest(
        PARAMETERS_SCHEMA_ID,
        {
            k: value[k]
            for k in (
                "network_binding_digest",
                "approval_record_digest",
                "resource_indicator_digest",
                "state_digest",
                "pkce_challenge_digest",
            )
        },
    )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthPendingAttempt:
    payload: object

    def __post_init__(self):
        v = record(bounded_value(self.payload, maximum_bytes=8192), _PENDING_FIELDS)
        for k in ("operation_id", "authorization_id", "approval_id"):
            identity(v[k])
        for k in (
            "lease_generation",
            "generation",
            "bundle_revision",
            "issued_at_epoch_ms",
            "deadline_epoch_ms",
        ):
            positive_integer(v[k])
        for k in _PENDING_FIELDS:
            if k.endswith("_digest"):
                digest(v[k])
        if (
            v["schema_id"] != PENDING_SCHEMA_ID
            or type(v["schema_version"]) is not int
            or v["schema_version"] != 1
            or not 0 < v["deadline_epoch_ms"] - v["issued_at_epoch_ms"] <= 600000
            or v["authorization_parameters_digest"] != authorization_parameters_digest(v)
        ):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=8192))

    @property
    def digest(self):
        return value_digest(PENDING_SCHEMA_ID, self.payload)

    def require_parents(self, operation, approval):
        if type(approval) is not OAuthCeremonyApproval:
            _invalid()
        v, o, a, p = (
            self.payload,
            operation.record.payload,
            approval.payload,
            approval.payload["parents"],
        )
        if (
            a["state"] != "consumed"
            or v["bundle_revision"] != o["lease_generation"]
            or any(v[k] != o[k] for k in ("operation_id", "authorization_id", "lease_generation"))
            or v["approval_id"] != a["approval_id"]
            or v["approval_record_digest"] != approval.digest
            or any(
                v[k] != p[k]
                for k in (
                    "network_binding_digest",
                    "resource_indicator_digest",
                    "resource_endpoint_binding_digest",
                )
            )
            or not a["issued_at_epoch_ms"] <= v["issued_at_epoch_ms"] < a["deadline_epoch_ms"]
            or v["deadline_epoch_ms"] > o["deadline_epoch_ms"]
        ):
            _invalid()


def ceremony_scope(*, kind, operation, approval, pending):
    if kind not in ("browser_launch", "code_exchange") or type(pending) is not OAuthPendingAttempt:
        _invalid()
    pending.require_parents(operation, approval)
    o, a, p, v = (
        operation.record.payload,
        approval.payload,
        approval.payload["parents"],
        pending.payload,
    )
    n = p["network_binding"]
    result = {
        **{k: o[k] for k in ("operation_id", "authorization_id", "lease_generation")},
        "approval_id": a["approval_id"],
        "approval_record_digest": approval.digest,
        "pending_record_digest": pending.digest,
        "state_digest": v["state_digest"],
        "authorization_parameters_digest": v["authorization_parameters_digest"],
        **{
            k: p[k]
            for k in (
                "network_binding_digest",
                "resource_indicator_digest",
                "resource_endpoint_binding_digest",
                "registration_selection_digest",
                "registration_record_digest",
                "adapter_selection_digest",
                "issuer_selection_digest",
                "bearer_response_guard_digest",
            )
        },
        **{
            k: n[k]
            for k in (
                "authorization_server_candidates_digest",
                "protected_resource_metadata_digest",
                "authorization_server_metadata_digest",
            )
        },
        "requested_scopes_digest": value_digest(
            "connection.authorization.oauth.scopes.v1", p["requested_scopes"]
        ),
        "destination_digest": value_digest(
            "connection.authorization.oauth.endpoint.v1",
            n["endpoints"][
                "authorization_endpoint" if kind == "browser_launch" else "token_endpoint"
            ],
        ),
        "callback_digest": value_digest(
            "connection.authorization.oauth.endpoint.v1", n["endpoints"]["callback"]
        ),
    }
    if kind == "code_exchange":
        result |= {
            "network_policy_id": n["network_policy_id"],
            "network_policy_digest": n["token_policy_digest"],
        }
    return result


def ceremony_operation_seal(value):
    return value_digest(
        value["operation_seal_schema_id"], {k: value[k] for k in INVOCATION_FIELDS - SEAL_EXCLUDED}
    )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthCeremonyEffect:
    payload: object

    def __post_init__(self):
        raw = record(bounded_value(self.payload, maximum_bytes=16384), INVOCATION_FIELDS)
        package = next(
            (
                p
                for p in (OAUTH_BROWSER_LAUNCH, OAUTH_CODE_EXCHANGE)
                if p.capability_name == raw["capability_name"]
            ),
            None,
        )
        if package is None:
            _invalid()
        prefix = "connection.authorization.oauth." + package.effect_kind
        v = validate_operator_effect(
            raw,
            package=package,
            scope_schema_id=prefix + ".scope.v1",
            seal_schema_id=prefix + ".operation_seal.v1",
        )
        fields = _SCOPE_FIELDS if package is OAUTH_BROWSER_LAUNCH else _EXCHANGE_SCOPE_FIELDS
        s = record(v["authority_scope"], fields)
        identity(s["approval_id"])
        for k in fields:
            if k.endswith("_digest"):
                digest(s[k])
        if (
            any(
                s[k] != v[k] or type(s[k]) is not type(v[k])
                for k in ("operation_id", "authorization_id", "lease_generation")
            )
            or (
                package is OAUTH_CODE_EXCHANGE
                and s["network_policy_id"] != "oauth_public_strict.v1"
            )
            or scoped_authority_scope_digest(s) != v["authority_scope_digest"]
            or ceremony_operation_seal(v) != v["operation_seal_digest"]
        ):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=16384))
        _ = self.request

    @property
    def digest(self):
        return value_digest(INVOCATION_SCHEMA_ID, self.payload)

    @property
    def kind(self):
        return (
            "browser_launch"
            if self.payload["capability_name"] == OAUTH_BROWSER_LAUNCH.capability_name
            else "code_exchange"
        )

    @property
    def request(self):
        cls = (
            OAuthBrowserLaunchRequest if self.kind == "browser_launch" else OAuthCodeExchangeRequest
        )
        return cls(
            {
                "schema_version": 1,
                "effect_kind": self.kind,
                **{
                    k: self.payload[k]
                    for k in (
                        "operation_id",
                        "authority_scope_digest",
                        "operation_seal_digest",
                        "deadline_epoch_ms",
                        "nonce",
                    )
                },
            }
        )

    def require_parents(self, operation, approval, pending):
        v = self.payload
        if (
            operation.state.stage
            != ("pending_callback" if self.kind == "browser_launch" else "exchanging")
            or operation.state.revision != v["operation_revision"]
            or v["initiator"]["origin"] != approval.payload["presenter_origin"]
            or not pending.payload["issued_at_epoch_ms"]
            < v["deadline_epoch_ms"]
            <= pending.payload["deadline_epoch_ms"]
            or v["authority_scope"]
            != ceremony_scope(
                kind=self.kind, operation=operation, approval=approval, pending=pending
            )
        ):
            _invalid()
