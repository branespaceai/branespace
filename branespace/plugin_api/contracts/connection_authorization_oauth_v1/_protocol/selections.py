"""Immutable, explicitly selected client metadata; construction grants no authority."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agent_tools.declarations.facets import AgentToolRemoteSourceBinding
from branespace.kernel.domain.substrate.connections import validate_connection_id

from .effects import OAUTH_AUTHORIZATION_PROFILE_ID
from .registration import _identifier
from .values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)

OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID = (
    "connection.authorization.oauth.client_registration_selection.v1"
)
OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION = (
    "connection.authorization.oauth.client_registration_selection.registration.v1"
)
_SLOT_ID = "connection.authorization.oauth.client_registration_selection.slot.v1"
_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "selection_id",
        "revision",
        "slot_digest",
        "consumer_class",
        "consumer_binding",
        "connection_id",
        "connection_revision",
        "connection_binding_digest",
        "connection_type_id",
        "connection_type_declaration_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "registration_id",
        "registration_record_digest",
        "presenter_origin",
        "presenter_session_id",
        "options_snapshot_id",
        "options_snapshot_digest",
        "option_id",
        "option_expires_at_epoch_ms",
        "nonce",
    )
)
_TYPED_PARENT = frozenset(
    (
        "capability_name",
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "typed_contract_policy_digest",
        "protected_resource_compatibility_facet_digest",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_registration_selection_invalid")


def _slot(value):
    base = {"consumer_class": value["consumer_class"], "connection_id": value["connection_id"]}
    if value["consumer_class"] == "remote_mcp":
        parent = record(
            value["consumer_binding"], ("remote_source_binding", "remote_source_binding_digest")
        )
        source = AgentToolRemoteSourceBinding(parent["remote_source_binding"])
        if (
            source.digest != parent["remote_source_binding_digest"]
            or source.payload["authentication_class"] != "oauth_bearer"
            or any(
                source.payload[name] != value[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            )
        ):
            _invalid()
        return base | {"source_id": source.payload["source_id"]}
    if value["consumer_class"] == "typed_capability":
        parent = record(value["consumer_binding"], _TYPED_PARENT)
        for name, item in parent.items():
            if name.endswith("digest") or name == "runtime_artifact_revision":
                digest(item)
            else:
                _identifier(item)
        return base | {
            "provider_plugin_id": parent["provider_plugin_id"],
            "provider_id": parent["provider_id"],
        }
    _invalid()


def registration_selection_slot(value):
    """The same closed consumer identity used by the immutable selection record."""
    return value_digest(
        "connection.authorization.oauth.client_registration_selection.slot.v1", _slot(value)
    )


def consumer_binding_digest(value):
    """Preserve remote-source commitments; typed consumers commit their closed parent."""
    _slot(value)
    if value["consumer_class"] == "remote_mcp":
        return value["consumer_binding"]["remote_source_binding_digest"]
    return value_digest(
        "connection.authorization.oauth.typed_consumer_binding.v1", value["consumer_binding"]
    )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthClientRegistrationSelection:
    """One immutable choice; its slot's current pointer and live parents are checked separately."""

    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload, maximum_bytes=32768), _FIELDS)
        if (
            value["schema_id"] != OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["authorization_profile_id"] != OAUTH_AUTHORIZATION_PROFILE_ID
        ):
            _invalid()
        for name in ("selection_id", "registration_id", "options_snapshot_id", "option_id"):
            identity(value[name])
        for name in ("revision", "connection_revision", "option_expires_at_epoch_ms"):
            if type(value[name]) is not int or not 1 <= value[name] < 2**63:
                _invalid()
        for name in (
            "slot_digest",
            "connection_binding_digest",
            "connection_type_declaration_digest",
            "authorization_profile_digest",
            "registration_record_digest",
            "options_snapshot_digest",
        ):
            digest(value[name])
        _identifier(value["connection_type_id"])
        validate_connection_id(value["connection_id"])
        if value["presenter_origin"] == "local.cli":
            if value["presenter_session_id"] is not None:
                _invalid()
        elif value["presenter_origin"] == "local.http":
            identity(value["presenter_session_id"])
        else:
            _invalid()
        if type(value["nonce"]) is not str or re.fullmatch(r"[0-9a-f]{64}", value["nonce"]) is None:
            _invalid()
        if value["slot_digest"] != value_digest(_SLOT_ID, _slot(value)):
            _invalid()
        object.__setattr__(self, "payload", bounded_value(value, maximum_bytes=32768))

    @property
    def digest(self):
        return value_digest(OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID, self.payload)
