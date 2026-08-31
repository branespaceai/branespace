"""Stable plugin facade for the external domain-record authority v1 contract."""

from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
    DomainRecordExternalAuthorityContractValidationError,
    DomainRecordExternalAuthorityRequest,
    DomainRecordExternalAuthorityResponse,
    validate_domain_record_external_authority_request_payload,
    validate_domain_record_external_authority_response_for_request,
)

__all__ = (
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS",
    "DomainRecordExternalAuthorityContractValidationError",
    "DomainRecordExternalAuthorityRequest",
    "DomainRecordExternalAuthorityResponse",
    "validate_domain_record_external_authority_request_payload",
    "validate_domain_record_external_authority_response_for_request",
)
