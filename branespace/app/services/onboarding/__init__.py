"""Onboarding services; inert catalog reads do not load execution composition."""

from __future__ import annotations

from .dtos import (
    OnboardingApplyResult,
    OnboardingConnectionPlanResult,
    OnboardingDefaultSelectionResult,
    OnboardingEmbeddingPresetPlanResult,
    OnboardingInferencePresetPlanResult,
    OnboardingPlanResult,
    OnboardingPluginResult,
    OnboardingProviderPreparationResult,
    OnboardingProviderResult,
    OnboardingReadinessBlockerResult,
    OnboardingResult,
)

_COMMAND_EXPORTS = frozenset(
    {
        "APPLY_ONBOARDING_COMMAND",
        "PREPARE_ONBOARDING_PROVIDER_COMMAND",
        "OnboardingCommandError",
        "OnboardingCommandOutcomeUnknown",
        "apply_onboarding",
        "compile_onboarding_plan",
        "prepare_onboarding_provider",
    }
)
_QUERY_EXPORTS = frozenset(
    {
        "ONBOARDING_CONTRIBUTION_ID",
        "OnboardingQueryError",
        "inspect_onboarding",
    }
)


def __getattr__(name: str) -> object:
    # Native package inspection needs provider_catalog only. Importing commands
    # here would eagerly load agent execution before the owner protocol starts.
    if name in _COMMAND_EXPORTS:
        from . import commands

        return getattr(commands, name)
    if name in _QUERY_EXPORTS:
        from . import queries

        return getattr(queries, name)
    raise AttributeError(name)


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "APPLY_ONBOARDING_COMMAND",
    "PREPARE_ONBOARDING_PROVIDER_COMMAND",
    "OnboardingApplyResult",
    "OnboardingCommandError",
    "OnboardingCommandOutcomeUnknown",
    "OnboardingDefaultSelectionResult",
    "OnboardingConnectionPlanResult",
    "OnboardingEmbeddingPresetPlanResult",
    "OnboardingInferencePresetPlanResult",
    "OnboardingPlanResult",
    "ONBOARDING_CONTRIBUTION_ID",
    "OnboardingPluginResult",
    "OnboardingProviderPreparationResult",
    "OnboardingProviderResult",
    "OnboardingReadinessBlockerResult",
    "OnboardingQueryError",
    "OnboardingResult",
    "apply_onboarding",
    "compile_onboarding_plan",
    "inspect_onboarding",
    "prepare_onboarding_provider",
]
