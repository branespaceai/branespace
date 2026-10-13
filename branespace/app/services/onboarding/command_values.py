"""Pure validation of onboarding plan inputs."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .dtos import OnboardingConnectionPlanResult, OnboardingPlanResult
from .provider_catalog import OnboardingProviderDefinition


@dataclass(frozen=True, slots=True)
class _PreparedConnection:
    plan: OnboardingConnectionPlanResult
    secret_values: dict[str, str]


@dataclass(frozen=True, slots=True)
class _PreparedOnboarding:
    plan: OnboardingPlanResult
    connections: tuple[_PreparedConnection, ...]


def _require_role_support(
    provider: OnboardingProviderDefinition,
    *,
    role: str,
) -> None:
    if provider.support_state != "supported":
        raise ValueError(f"{provider.label} has no shipped {role} runtime.")
    if role == "inference" and provider.model_provider_id is None:
        raise ValueError(f"{provider.label} has no shipped inference runtime.")
    if role == "embedding" and provider.embedding_provider_id is None:
        raise ValueError(f"{provider.label} has no shipped embedding runtime.")


def _required_provider_id(value: str | None, *, role: str) -> str:
    if value is None:
        raise ValueError(f"selected provider has no shipped {role} runtime.")
    return value


def _secret_values(values: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(values, Mapping) or len(values) > 16:
        raise ValueError("onboarding secret values must be a bounded object.")
    normalized: dict[str, str] = {}
    for name, value in values.items():
        if (
            type(name) is not str
            or not name
            or name != name.strip()
            or len(name.encode("utf-8")) > 64
        ):
            raise ValueError("onboarding secret name is invalid.")
        if (
            type(value) is not str
            or not value
            or value != value.strip()
            or len(value.encode("utf-8")) > 16_384
        ):
            raise ValueError(f"onboarding secret value is invalid: {name}.")
        normalized[name] = value
    return normalized


def _merge_without_conflict(
    target: dict[str, Any],
    source: Mapping[str, Any],
    *,
    field_name: str,
) -> None:
    for name, value in source.items():
        if name in target and target[name] != value:
            raise ValueError(f"conflicting {field_name}: {name}.")
        target[name] = value


def _connection_plans(
    selections: tuple[
        tuple[OnboardingProviderDefinition, dict[str, Any], dict[str, str]],
        ...,
    ],
) -> tuple[_PreparedConnection, ...]:
    merged: dict[
        str, tuple[list[OnboardingProviderDefinition], dict[str, Any], dict[str, str]]
    ] = {}
    for provider, settings, secrets in selections:
        existing = merged.get(provider.connection_type_id)
        if existing is None:
            merged[provider.connection_type_id] = ([provider], settings.copy(), secrets.copy())
            continue
        providers, merged_settings, merged_secrets = existing
        _merge_without_conflict(merged_settings, settings, field_name="connection setting")
        _merge_without_conflict(merged_secrets, secrets, field_name="connection secret")
        if all(existing.provider_key != provider.provider_key for existing in providers):
            providers.append(provider)

    prepared: list[_PreparedConnection] = []
    for connection_type_id, (providers, settings, secrets) in merged.items():
        required_secret_names = tuple(
            dict.fromkeys(name for provider in providers for name in provider.required_secret_names)
        )
        prepared.append(
            _PreparedConnection(
                plan=OnboardingConnectionPlanResult(
                    connection_type_id=connection_type_id,
                    provider_keys=tuple(provider.provider_key for provider in providers),
                    display_name=" + ".join(provider.label for provider in providers)
                    + " (onboarding)",
                    settings=settings,
                    required_secret_names=required_secret_names,
                    provided_secret_names=tuple(sorted(secrets)),
                    existing_default_may_be_reused=not settings and not secrets,
                ),
                secret_values=secrets,
            )
        )
    return tuple(prepared)
