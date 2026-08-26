from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import final

CAPABILITY_PROVIDER_FAILURE_SIGNAL_ID = "capability.provider_failure.v1"

_LEGACY_CAPABILITY_PROVIDER_FAILED_REASON = "provider handler raised an exception."
_LEGACY_MODEL_PROVIDER_FAILED_REASON = "model_provider_failed"


class CapabilityProviderFailureCode(StrEnum):
    AUTHENTICATION_FAILED = "authentication_failed"
    ACCESS_DENIED = "access_denied"
    REQUEST_REJECTED = "request_rejected"
    RESOURCE_UNAVAILABLE = "resource_unavailable"
    RATE_OR_QUOTA_LIMITED = "rate_or_quota_limited"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    TIMEOUT = "timeout"
    TRANSPORT_FAILED = "transport_failed"
    PROVIDER_FAILED = "provider_failed"


CAPABILITY_PROVIDER_FAILURE_CODES = frozenset(code.value for code in CapabilityProviderFailureCode)


@final
@dataclass(frozen=True, slots=True, repr=False)
class CapabilityProviderFailure:
    code: CapabilityProviderFailureCode

    def __post_init__(self) -> None:
        if type(self.code) is not CapabilityProviderFailureCode:
            raise TypeError(
                "CapabilityProviderFailure.code must be an exact CapabilityProviderFailureCode."
            )

    def __repr__(self) -> str:
        return "<CapabilityProviderFailure>"


def provider_failure_code_or_none(value: object) -> str | None:
    if type(value) is CapabilityProviderFailureCode:
        return value.value
    if type(value) is str and value in CAPABILITY_PROVIDER_FAILURE_CODES:
        return value
    return None


def provider_failure_code_or_default(value: object) -> str:
    return (
        provider_failure_code_or_none(value) or CapabilityProviderFailureCode.PROVIDER_FAILED.value
    )


def normalize_legacy_provider_failure_code(
    value: object,
    *,
    legacy_reason: str,
) -> str | None:
    if value is None:
        return None
    code = provider_failure_code_or_none(value)
    if code is not None:
        return code
    if type(value) is str and value == legacy_reason:
        return CapabilityProviderFailureCode.PROVIDER_FAILED.value
    return None


def normalize_legacy_capability_provider_failure_code(value: object) -> str | None:
    return normalize_legacy_provider_failure_code(
        value,
        legacy_reason=_LEGACY_CAPABILITY_PROVIDER_FAILED_REASON,
    )


def normalize_legacy_model_provider_failure_code(value: object) -> str | None:
    return normalize_legacy_provider_failure_code(
        value,
        legacy_reason=_LEGACY_MODEL_PROVIDER_FAILED_REASON,
    )


__all__ = (
    "CAPABILITY_PROVIDER_FAILURE_CODES",
    "CAPABILITY_PROVIDER_FAILURE_SIGNAL_ID",
    "CapabilityProviderFailure",
    "CapabilityProviderFailureCode",
    "normalize_legacy_capability_provider_failure_code",
    "normalize_legacy_model_provider_failure_code",
    "provider_failure_code_or_default",
    "provider_failure_code_or_none",
)
