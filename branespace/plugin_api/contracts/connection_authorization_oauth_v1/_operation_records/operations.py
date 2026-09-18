"""Closed immutable authorization-attempt intent; no execution authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationOperationState,
)
from branespace.kernel.domain.substrate.connections import validate_connection_id

from .._protocol.profile import STANDARD_OAUTH_AUTHORIZATION_PROFILE
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)

OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID = "connection.authorization.oauth.record.v1"
OAUTH_OPERATION_RECORD_SCHEMA_ID = "connection.authorization.oauth.operation.v1"
OAUTH_OPERATION_RELATION = "connection.authorization.oauth.operation.authorization.v1"
OAUTH_AUTHORIZATION_RELATION = "connection.authorization.oauth.connection.v1"
OPERATION_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "operation_id",
        "authorization_id",
        "connection_id",
        "connection_binding_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "operation_kind",
        "predecessor_state",
        "expected_connection_revision",
        "expected_authorization_revision",
        "lease_generation",
        "owner_digest",
        "request_commitment_digest",
        "deadline_epoch_ms",
    )
)


def positive_integer(value, *, zero=False):
    if type(value) is not int or not int(not zero) <= value < 2**63:
        raise OAuthContractValidationError("oauth_authorization_integer_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthAuthorizationOperation:
    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload, maximum_bytes=8192), OPERATION_FIELDS)
        for key in ("operation_id", "authorization_id"):
            identity(value[key])
        validate_connection_id(value["connection_id"])
        for key in (
            "connection_binding_digest",
            "authorization_profile_digest",
            "owner_digest",
            "request_commitment_digest",
        ):
            digest(value[key])
        for key in ("expected_connection_revision", "lease_generation", "deadline_epoch_ms"):
            positive_integer(value[key])
        positive_integer(value["expected_authorization_revision"], zero=True)
        profile = STANDARD_OAUTH_AUTHORIZATION_PROFILE
        if (
            value["schema_id"] != OAUTH_OPERATION_RECORD_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["authorization_profile_id"] != profile.payload["schema_id"]
            or value["authorization_profile_digest"] != profile.digest
            or value["operation_id"] in (value["authorization_id"], value["connection_id"])
            or value["authorization_id"] == value["connection_id"]
            or type(value["predecessor_state"]) is not str
            or value["predecessor_state"]
            not in (
                "absent",
                "ready",
                "action_required",
                "disconnected",
                "revoked",
                "outcome_unknown",
            )
            or (value["operation_kind"] == "authorize" and value["predecessor_state"] != "absent")
            or (value["operation_kind"] == "refresh" and value["predecessor_state"] != "ready")
            or (
                value["operation_kind"] == "reconcile"
                and value["predecessor_state"] != "outcome_unknown"
            )
            or (
                value["expected_authorization_revision"] == 0
                and value["predecessor_state"] != "absent"
            )
        ):
            raise OAuthContractValidationError("oauth_operation_record_invalid")
        ExternalAuthorizationOperationState(value["operation_kind"])
        object.__setattr__(self, "payload", bounded_value(value, maximum_bytes=8192))

    @property
    def digest(self):
        return value_digest(OAUTH_OPERATION_RECORD_SCHEMA_ID, self.payload)
