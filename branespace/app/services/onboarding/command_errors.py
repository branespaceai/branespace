"""Typed onboarding command failures and completed-step evidence."""

from __future__ import annotations

from collections.abc import Iterable


class OnboardingCommandError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        completed_steps: Iterable[str] = (),
        failure_code: str = "onboarding_rejected",
    ) -> None:
        super().__init__(message)
        self.completed_steps = tuple(completed_steps)
        self.failure_code = failure_code


class OnboardingCommandOutcomeUnknown(OnboardingCommandError):
    pass
