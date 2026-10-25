"""Resolve explicit context policy against facts for one exact model deployment.

No model tables, token estimates, provider calls, or implicit fallback values live
here. Basic Inference and Agent model rounds consume the same resolved budget.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum


class ContextBudgetError(ValueError):
    """A context budget cannot be established without guessing or losing input."""


class BudgetSource(StrEnum):
    PROVIDER = "provider"
    MODEL_OVERRIDE = "model_override"
    MODULE_FALLBACK = "module_fallback"


def positive(value: int, name: str) -> int:
    if type(value) is not int or value <= 0:
        raise ContextBudgetError(f"{name} must be a positive integer")
    return value


def identifier(value: str, name: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ContextBudgetError(f"{name} is invalid")
    return value


@dataclass(frozen=True, slots=True)
class ModelContextTarget:
    provider_id: str
    connection_id: str | None
    model_id: str
    revision: str

    def __post_init__(self) -> None:
        for name in ("provider_id", "model_id", "revision"):
            identifier(getattr(self, name), name)
        if self.connection_id is not None:
            identifier(self.connection_id, "connection_id")

    @property
    def selection(self) -> tuple[str, str | None, str]:
        return self.provider_id, self.connection_id, self.model_id


@dataclass(frozen=True, slots=True)
class ModelContextFacts:
    """Provider-reported constraints; absent facts remain absent.

    A context window is shared by input and generated output. An input limit is
    independent. A runtime allocation can narrow an architectural window. The
    revision includes the model, endpoint options and accounting evidence.
    """

    revision: str
    context_window_tokens: int | None = None
    runtime_context_tokens: int | None = None
    input_token_limit: int | None = None
    output_token_limit: int | None = None
    requires_runtime_allocation: bool = False
    model_revision: str | None = None

    def __post_init__(self) -> None:
        identifier(self.revision, "revision")
        if self.model_revision is not None:
            identifier(self.model_revision, "model_revision")
        if type(self.requires_runtime_allocation) is not bool:
            raise ContextBudgetError("requires_runtime_allocation must be boolean")
        for name in (
            "context_window_tokens",
            "runtime_context_tokens",
            "input_token_limit",
            "output_token_limit",
        ):
            if (value := getattr(self, name)) is not None:
                positive(value, name)


@dataclass(frozen=True, slots=True)
class ModelContextOverride:
    """A provider/model assumption, optionally restricted to one connection."""

    provider_id: str
    connection_id: str | None
    model_id: str
    context_window_tokens: int

    def __post_init__(self) -> None:
        ModelContextTarget(self.provider_id, self.connection_id, self.model_id, "configured")
        positive(self.context_window_tokens, "context_window_tokens")

    @property
    def selection(self) -> tuple[str, str | None, str]:
        return self.provider_id, self.connection_id, self.model_id


@dataclass(frozen=True, slots=True)
class ContextBudgetPolicy:
    """A snapshot of the selected compaction module's explicit settings."""

    revision: str
    fallback_context_tokens: int
    output_reserve_tokens: int
    estimation_margin_percent: int
    compact_to_percent: int
    overrides: tuple[ModelContextOverride, ...] = ()
    preparation_source_bytes: int = field(kw_only=True)
    output_reserve_percent: int = field(kw_only=True)

    def __post_init__(self) -> None:
        identifier(self.revision, "revision")
        positive(self.fallback_context_tokens, "fallback_context_tokens")
        positive(self.output_reserve_tokens, "output_reserve_tokens")
        positive(self.preparation_source_bytes, "preparation_source_bytes")
        if (
            type(self.output_reserve_percent) is not int
            or not 0 < self.output_reserve_percent < 100
        ):
            raise ContextBudgetError("output_reserve_percent must be in (0, 100)")
        if type(self.estimation_margin_percent) is not int or not (
            0 <= self.estimation_margin_percent < 100
        ):
            raise ContextBudgetError("estimation_margin_percent must be in [0, 100)")
        if type(self.compact_to_percent) is not int or not 0 < self.compact_to_percent < 100:
            raise ContextBudgetError("compact_to_percent must be in (0, 100)")
        if type(self.overrides) is not tuple or any(
            type(item) is not ModelContextOverride for item in self.overrides
        ):
            raise ContextBudgetError("overrides must be an immutable model override sequence")
        if len({item.selection for item in self.overrides}) != len(self.overrides):
            raise ContextBudgetError("duplicate model context override")


@dataclass(frozen=True, slots=True)
class ResolvedContextBudget:
    target: ModelContextTarget
    facts_revision: str
    policy_revision: str
    input_token_limit: int
    output_tokens: int
    compact_to_tokens: int
    estimation_margin_percent: int
    source: BudgetSource
    commitment: str

    def usable_input_tokens(self, *, estimated: bool) -> int:
        if type(estimated) is not bool:
            raise ContextBudgetError("estimated must be boolean")
        return (
            self.input_token_limit * (100 - self.estimation_margin_percent) // 100
            if estimated
            else self.input_token_limit
        )

    def require_current(
        self, target: ModelContextTarget, facts: ModelContextFacts, policy: ContextBudgetPolicy
    ) -> None:
        fresh = resolve_context_budget(target, facts, policy, output_tokens=self.output_tokens)
        if fresh.commitment != self.commitment:
            raise ContextBudgetError("context budget changed before dispatch")


def resolve_context_budget(
    target: ModelContextTarget,
    facts: ModelContextFacts,
    policy: ContextBudgetPolicy,
    *,
    output_tokens: int | None = None,
) -> ResolvedContextBudget:
    """Known constraints win; settings fill missing capacity without becoming facts."""

    if type(target) is not ModelContextTarget or type(facts) is not ModelContextFacts:
        raise ContextBudgetError("invalid model context identity")
    if type(policy) is not ContextBudgetPolicy:
        raise ContextBudgetError("invalid context budget policy")
    windows = [
        value
        for value in (facts.context_window_tokens, facts.runtime_context_tokens)
        if value is not None
    ]
    limits = [] if facts.input_token_limit is None else [facts.input_token_limit]
    source = BudgetSource.PROVIDER
    unknown_capacity = not windows and not limits
    if facts.requires_runtime_allocation and facts.runtime_context_tokens is None:
        unknown_capacity = True
    if unknown_capacity:
        override = next(
            (item for item in policy.overrides if item.selection == target.selection), None
        )
        if override is None:
            override = next(
                (
                    item
                    for item in policy.overrides
                    if item.connection_id is None
                    and (item.provider_id, item.model_id) == (target.provider_id, target.model_id)
                ),
                None,
            )
        source = BudgetSource.MODULE_FALLBACK if override is None else BudgetSource.MODEL_OVERRIDE
        window = (
            policy.fallback_context_tokens if override is None else override.context_window_tokens
        )
        windows.append(window)
    output = policy.output_reserve_tokens if output_tokens is None else output_tokens
    positive(output, "output_tokens")
    if output_tokens is None and windows:
        output = min(output, max(1, min(windows) * policy.output_reserve_percent // 100))
    if facts.output_token_limit is not None and output > facts.output_token_limit:
        if output_tokens is not None:
            raise ContextBudgetError("requested output exceeds the model output limit")
        output = facts.output_token_limit
    if windows:
        limits.append(min(windows) - output)
    available = min(limits)
    if available <= 0:
        raise ContextBudgetError("output reservation leaves no input capacity")
    compact_to = available * policy.compact_to_percent // 100
    if compact_to <= 0:
        raise ContextBudgetError("compaction target leaves no input capacity")
    identity = {
        "target": asdict(target),
        "facts": asdict(facts),
        "policy": asdict(policy),
        "output_tokens": output,
    }
    commitment = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return ResolvedContextBudget(
        target,
        facts.revision,
        policy.revision,
        available,
        output,
        compact_to,
        policy.estimation_margin_percent,
        source,
        commitment,
    )
