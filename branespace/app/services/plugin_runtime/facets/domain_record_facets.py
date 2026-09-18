from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..loading.dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    require_non_empty,
)


@dataclass(frozen=True, slots=True)
class DomainRecordExternalAuthorityDescriptor:
    mode_id: str
    provider_id: str
    provider_plugin_id: str
    data_egress_class: str
    connection_type_id: str

    def __post_init__(self) -> None:
        for field_name in (
            "mode_id",
            "provider_id",
            "provider_plugin_id",
            "connection_type_id",
        ):
            object.__setattr__(
                self,
                field_name,
                require_non_empty(field_name, getattr(self, field_name)),
            )
        if self.data_egress_class != DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS:
            raise ValueError("external domain-record data egress class is unsupported.")


def typed_domain_record_external_authorities_from_context(
    context: Any,
) -> tuple[tuple[DomainRecordExternalAuthorityDescriptor, ...], str | None]:
    try:
        values = context.domain_record_external_authorities
    except AttributeError, TypeError, ValueError:
        return (), "external domain-record authority registration is malformed"
    if not isinstance(values, tuple):
        return (), "external domain-record authority registration is malformed"
    normalized: list[DomainRecordExternalAuthorityDescriptor] = []
    for value in values:
        if type(value) is not DomainRecordExternalAuthorityDescriptor:
            return (), "external domain-record authority registration is malformed"
        try:
            normalized.append(
                DomainRecordExternalAuthorityDescriptor(
                    mode_id=object.__getattribute__(value, "mode_id"),
                    provider_id=object.__getattribute__(value, "provider_id"),
                    provider_plugin_id=object.__getattribute__(value, "provider_plugin_id"),
                    data_egress_class=object.__getattribute__(value, "data_egress_class"),
                    connection_type_id=object.__getattribute__(value, "connection_type_id"),
                )
            )
        except AttributeError, TypeError, ValueError:
            return (), "external domain-record authority registration is malformed"
    identities = tuple((value.mode_id, value.provider_id) for value in normalized)
    if len(set(identities)) != len(identities):
        return (), "external domain-record authority registrations must be unique"
    return tuple(normalized), None


def validate_domain_record_external_authority_runtime_contract(
    activated: ActivatedPluginManifest,
    *,
    providers: tuple[ActiveCapabilityProviderDescriptor, ...],
    handlers: tuple[ProviderHandlerReference, ...],
    sidecars: tuple[ProviderContractSidecarResult, ...],
    authorities: tuple[DomainRecordExternalAuthorityDescriptor, ...],
) -> str | None:
    declaration = activated.manifest.domain_record_authority
    expected_modes = () if declaration is None else declaration.external_modes
    if not expected_modes:
        if authorities:
            return "external domain-record runtime authority is not declared by the manifest"
        return None
    if len(authorities) != len(expected_modes):
        return "each external domain-record mode requires exactly one runtime authority"
    authority_by_mode = {authority.mode_id: authority for authority in authorities}
    if len(authority_by_mode) != len(authorities):
        return "external domain-record runtime authority mode ids must be unique"
    for mode in expected_modes:
        if mode.kind is not DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
            return "external domain-record manifest mode is invalid"
        authority = authority_by_mode.get(mode.id)
        if authority is None:
            return "external domain-record runtime authority mode is missing"
        if (
            authority.provider_id != mode.provider_id
            or authority.provider_plugin_id != activated.plugin_id
            or authority.connection_type_id != mode.connection_type_id
            or authority.data_egress_class != DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS
        ):
            return "external domain-record runtime authority does not match its manifest mode"
        matching_providers = tuple(
            provider
            for provider in providers
            if provider.provider_id == authority.provider_id
            and provider.provider_plugin_id == activated.plugin_id
            and provider.capability_name == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
            and provider.risk_class is DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS
        )
        if len(matching_providers) != 1:
            return "external domain-record authority requires one exact high-risk provider"
        matching_handlers = tuple(
            handler
            for handler in handlers
            if handler.provider_id == authority.provider_id
            and handler.provider_plugin_id == activated.plugin_id
            and handler.capability_name == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1 or not matching_handlers[0].accepts_context:
            return "external domain-record provider requires one context-accepting handler"
        matching_sidecars = tuple(
            sidecar
            for sidecar in sidecars
            if sidecar.provider_id == authority.provider_id
            and sidecar.provider_plugin_id == activated.plugin_id
            and sidecar.capability_name == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
        )
        if len(matching_sidecars) != 1:
            return "external domain-record provider requires one exact contract sidecar"
        sidecar = matching_sidecars[0]
        if (
            sidecar.steward_plugin_id != DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
            or sidecar.contract_id != DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID
            or sidecar.contract_digest != DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST
        ):
            return "external domain-record provider contract identity is invalid"
    expected_provider_ids = {mode.provider_id for mode in expected_modes}
    if {authority.provider_id for authority in authorities} != expected_provider_ids:
        return "external domain-record runtime authority provider set is invalid"
    return None


__all__ = (
    "DomainRecordExternalAuthorityDescriptor",
    "typed_domain_record_external_authorities_from_context",
    "validate_domain_record_external_authority_runtime_contract",
)
