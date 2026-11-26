from __future__ import annotations

from dataclasses import dataclass, field

from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)
from branespace.kernel.services.agent_runs import (
    AgentRunLifecycleIdentity,
    CapturedAgentRunChildFacts,
)

from .bindings import PreparedAgentRunBinding
from .context import AgentRunBoundModelAttemptResult
from .lifecycle import AgentRunLifecycle

LIFECYCLE_INVALID_REASON = "agent_lifecycle_invalid"

OUTCOME_UNKNOWN_REASON = "agent run durable outcome is unknown."

TERMINALIZATION_UNAVAILABLE_REASON = "agent run terminalization is unavailable."


@dataclass(frozen=True, slots=True)
class AgentRunTerminalWriteResult:
    state: str
    reason: str
    trace_event: Event | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunTerminalizationProfile:
    """Retain one exact model-only or Memory-aware terminalization identity."""

    model_only_prepared: AgentRunBindingFacts | PreparedAgentRunBinding | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    memory_aware_initiator: AgentRunInitiator | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    memory_aware_binding: AgentRunMemoryAwareBinding | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    memory_aware_authority_scope: AgentRunMemoryAwareAuthorityScope | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if isinstance(self.model_only_prepared, PreparedAgentRunBinding):
            object.__setattr__(self, "model_only_prepared", self.model_only_prepared.facts)
        model_only = type(self.model_only_prepared) is AgentRunBindingFacts
        memory_aware = (
            type(self.memory_aware_initiator) is AgentRunInitiator
            and type(self.memory_aware_binding) is AgentRunMemoryAwareBinding
            and type(self.memory_aware_authority_scope) is AgentRunMemoryAwareAuthorityScope
        )
        if model_only is memory_aware:
            raise TypeError("exactly one agent terminalization profile is required.")
        if model_only:
            if any(
                value is not None
                for value in (
                    self.memory_aware_initiator,
                    self.memory_aware_binding,
                    self.memory_aware_authority_scope,
                )
            ):
                raise TypeError("agent terminalization profile identities cannot be mixed.")
            return
        if self.model_only_prepared is not None:
            raise TypeError("agent terminalization profile identities cannot be mixed.")
        assert self.memory_aware_binding is not None
        assert self.memory_aware_authority_scope is not None
        validate_agent_run_memory_aware_authority_scope_matches_binding(
            self.memory_aware_authority_scope,
            self.memory_aware_binding,
        )

    @property
    def is_memory_aware(self) -> bool:
        return self.memory_aware_binding is not None

    @property
    def execution_profile(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.execution_profile
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["execution_profile"]

    @property
    def initiator(self) -> AgentRunInitiator:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.initiator
        assert self.memory_aware_initiator is not None
        return self.memory_aware_initiator

    @property
    def caller_plugin_id(self) -> str | None:
        return self.initiator.caller_plugin_id

    @property
    def agent_provider_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.agent_provider_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["agent_provider"]["provider_id"]

    @property
    def agent_provider_plugin_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.agent_provider_plugin_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["agent_provider"]["provider_plugin_id"]

    @property
    def model_provider_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.model_provider_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["model_provider"]["provider_id"]

    @property
    def model_provider_plugin_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.model_provider_plugin_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["model_provider"]["provider_plugin_id"]

    @property
    def selected_model_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.selected_model_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["selected_model_id"]

    @property
    def binding_digest(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.binding.digest
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.digest

    @property
    def agent_authority_scope_digest(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.authority_scope.digest
        assert self.memory_aware_authority_scope is not None
        return self.memory_aware_authority_scope.digest

    @property
    def model_authority_scope_digest(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.model_authority_scope.digest
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["model_authority_scope_digest"]


def _model_only_terminalization_profile(
    prepared: AgentRunBindingFacts | PreparedAgentRunBinding,
) -> _AgentRunTerminalizationProfile:
    return _AgentRunTerminalizationProfile(model_only_prepared=prepared)


def _memory_aware_terminalization_profile(
    *,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
) -> _AgentRunTerminalizationProfile:
    return _AgentRunTerminalizationProfile(
        memory_aware_initiator=initiator,
        memory_aware_binding=binding,
        memory_aware_authority_scope=authority_scope,
    )


class _FailureVariantRetryable(RuntimeError):
    pass


class _StructuralAgentFactInvalid(RuntimeError):
    pass


class _BoundModelProvenanceInvalid(RuntimeError):
    pass


class _MemorySelectionProvenanceInvalid(RuntimeError):
    pass


def failure_reason_code(reason: str) -> str | None:
    return None if reason == "agent_run_completed" else reason


def lifecycle_identity(
    *,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> AgentRunLifecycleIdentity:
    return AgentRunLifecycleIdentity(
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
    )


def captured_child_facts_from_attempt(
    attempt: AgentRunBoundModelAttemptResult | None,
) -> CapturedAgentRunChildFacts | None:
    if attempt is None:
        return None
    return CapturedAgentRunChildFacts(
        child_model_invocation_id=attempt.child_model_invocation_id,
        attempt_state=attempt.attempt_state,
        provider_invocation_state=attempt.provider_result.invocation_state,
        intent_event=attempt.intent_event,
        started_event=attempt.started_event,
        terminal_event=attempt.terminal_event,
        trace_event=attempt.trace_event,
    )


def has_confirmed_rollback(
    *,
    transactions: RollbackVerifyingTransactionManager | None,
    scope: TransactionScope | None,
) -> bool:
    if transactions is None or scope is None:
        return False
    try:
        transactions.require_rolled_back(scope)
    except TransactionScopeError:
        return False
    return True


def require_confirmed_rollback(
    *,
    transactions: RollbackVerifyingTransactionManager | None,
    scope: TransactionScope | None,
    failure: BaseException,
) -> None:
    if has_confirmed_rollback(transactions=transactions, scope=scope):
        return
    raise TransactionOutcomeUnknownError(
        "failure terminal rollback could not be confirmed."
    ) from failure
