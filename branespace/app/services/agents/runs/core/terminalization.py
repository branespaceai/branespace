from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.governance.permissions.storage import (
    permission_storage_scope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_outcomes import (
    AgentRunTerminalWriteStage,
    agent_run_failure_terminal_shapes,
    agent_run_failure_terminal_stage_allows_degraded_retry,
    classify_agent_run_success_terminal_write_failure,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    AGENT_RUN_PLUGIN_INITIATOR_KIND,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
    capability_invocation_trace_payload_with_agent_run_initiator,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailureCode,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationEventStore,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.transactions import (
    RollbackVerifyingTransactionManager,
    ScopedTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
    atomic_write_command,
)
from branespace.kernel.services.agent_runs import (
    BOUND_MODEL_PROVENANCE_INVALID_REASON,
    AgentRunFactValidationResult,
    agent_run_terminal_readback_matches,
    canonical_captured_child_facts_match,
    captured_child_facts_contradict_durable,
    validate_agent_run_facts,
)
from branespace.kernel.services.agent_runs.facts import MEMORY_SELECTION_PROVENANCE_INVALID_REASON

from .bindings import PreparedAgentRunBinding
from .context import AgentRunBoundModelAttemptResult
from .lifecycle import AgentRunLifecycle, transition_agent_run_lifecycle_in_current_transaction
from .terminal_facts import (
    _failure_closure_payload_for_terminalization_profile,
    _require_closure_eligible_running_facts_for_terminalization_profile,
    _select_failure_reason_for_terminalization_profile,
    _terminalization_profile_matches_durable_parent,
    agent_run_model_relation_participants_from_captured,
    require_relation_targets_unused,
)
from .terminal_values import (
    LIFECYCLE_INVALID_REASON,
    OUTCOME_UNKNOWN_REASON,
    TERMINALIZATION_UNAVAILABLE_REASON,
    AgentRunTerminalWriteResult,
    _AgentRunTerminalizationProfile,
    _BoundModelProvenanceInvalid,
    _FailureVariantRetryable,
    _memory_aware_terminalization_profile,
    _MemorySelectionProvenanceInvalid,
    _model_only_terminalization_profile,
    _StructuralAgentFactInvalid,
    captured_child_facts_from_attempt,
    lifecycle_identity,
)


def write_success_terminal(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding | AgentRunBindingFacts,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
    storage_provider=None,
) -> AgentRunTerminalWriteResult:
    return _write_success_terminal_for_profile(
        app_home=app_home,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=attempt,
        storage_provider=storage_provider,
    )


def _write_memory_aware_success_terminal(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
    storage_provider=None,
) -> AgentRunTerminalWriteResult:
    return _write_success_terminal_for_profile(
        app_home=app_home,
        profile=_memory_aware_terminalization_profile(
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        ),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=attempt,
        storage_provider=storage_provider,
    )


def _write_success_terminal_for_profile(
    *,
    app_home: Path,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
    storage_provider=None,
) -> AgentRunTerminalWriteResult:
    prefix = None
    if profile.model_only_prepared is not None:
        try:
            prefix = _captured_relation(lifecycle, attempt)
        except _BoundModelProvenanceInvalid:
            return AgentRunTerminalWriteResult(
                state="failed", reason=BOUND_MODEL_PROVENANCE_INVALID_REASON
            )
    progress = AgentRunTerminalWriteProgress()
    trace: Event | None = None
    confirmed = False
    transactions: RollbackVerifyingTransactionManager | None = None
    scope: TransactionScope | None = None
    try:
        with (
            permission_storage_scope(
                app_home, storage_provider, preserve_result=lambda: confirmed
            ) as provider,
            provider.phase_session() as owner,
        ):
            try:
                with (
                    owner.admitted_transaction() as (session, active_scope, _),
                    atomic_write_command(session.transactions, active_scope),
                ):
                    transactions = session.transactions
                    scope = active_scope
                    trace = _write_success_terminal_for_profile_in_current_transaction(
                        session=session,
                        scope=active_scope,
                        profile=profile,
                        lifecycle=lifecycle,
                        agent_run_invocation_id=agent_run_invocation_id,
                        attempt=attempt,
                        progress=progress,
                        _captured_relation_facts=prefix,
                    )
                    readback = _validate_terminal_receipt(
                        session=session,
                        scope=scope,
                        lifecycle=lifecycle,
                        agent_run_invocation_id=agent_run_invocation_id,
                        expected_state="completed",
                        expected_failure_reason=None,
                    )
            except TransactionOutcomeUnknownError:
                return AgentRunTerminalWriteResult(
                    state="outcome_unknown",
                    reason=OUTCOME_UNKNOWN_REASON,
                )
            except _BoundModelProvenanceInvalid:
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="failed",
                    reason=BOUND_MODEL_PROVENANCE_INVALID_REASON,
                )
            except _MemorySelectionProvenanceInvalid:
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="failed",
                    reason=MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
                )
            except _StructuralAgentFactInvalid:
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="structural_invalid",
                    reason=LIFECYCLE_INVALID_REASON,
                )
            except Exception:
                if scope is None:
                    return AgentRunTerminalWriteResult(
                        state="unavailable",
                        reason=TERMINALIZATION_UNAVAILABLE_REASON,
                    )
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="failed",
                    reason=classify_agent_run_success_terminal_write_failure(progress.stage),
                )
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is None or cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Terminal cleanup is unconfirmed.")
        confirmed = True
    except Exception:
        return AgentRunTerminalWriteResult(
            state=("outcome_unknown" if scope is not None else "unavailable"),
            reason=(
                OUTCOME_UNKNOWN_REASON if scope is not None else TERMINALIZATION_UNAVAILABLE_REASON
            ),
        )
    return AgentRunTerminalWriteResult(
        state="succeeded",
        reason="agent run terminal facts committed.",
        trace_event=readback.outer_trace_event or trace,
    )


def write_failure_terminal(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding | AgentRunBindingFacts,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    storage_provider=None,
) -> AgentRunTerminalWriteResult:
    return _write_failure_terminal_for_profile(
        app_home=app_home,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
        storage_provider=storage_provider,
    )


def _write_memory_aware_failure_terminal(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    storage_provider=None,
) -> AgentRunTerminalWriteResult:
    return _write_failure_terminal_for_profile(
        app_home=app_home,
        profile=_memory_aware_terminalization_profile(
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        ),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
        storage_provider=storage_provider,
    )


def _write_failure_terminal_for_profile(
    *,
    app_home: Path,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    storage_provider=None,
) -> AgentRunTerminalWriteResult:
    result = None
    try:
        with permission_storage_scope(
            app_home, storage_provider, preserve_result=lambda: result is not None
        ) as provider:
            result = _write_failure_terminal_with_provider(
                app_home=app_home,
                profile=profile,
                lifecycle=lifecycle,
                agent_run_invocation_id=agent_run_invocation_id,
                failure_reason=failure_reason,
                attempt=attempt,
                storage_provider=provider,
            )
            return result
    except Exception:
        return AgentRunTerminalWriteResult(
            state="unavailable", reason=TERMINALIZATION_UNAVAILABLE_REASON
        )


def _write_failure_terminal_with_provider(
    *,
    app_home: Path,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    storage_provider=None,
) -> AgentRunTerminalWriteResult:
    variants = agent_run_failure_terminal_shapes(
        relation_eligible=(
            (captured := captured_child_facts_from_attempt(attempt)) is not None
            and captured.complete
        )
    )
    for variant in variants:
        try:
            if profile.model_only_prepared is not None:
                trace, committed_reason = attempt_failure_terminal_variant(
                    app_home=app_home,
                    prepared=profile.model_only_prepared,
                    lifecycle=lifecycle,
                    agent_run_invocation_id=agent_run_invocation_id,
                    failure_reason=failure_reason,
                    attempt=attempt,
                    include_relation=variant.include_relation,
                    include_trace=variant.include_trace,
                    storage_provider=storage_provider,
                )
            else:
                trace, committed_reason = _attempt_failure_terminal_variant_for_profile(
                    app_home=app_home,
                    profile=profile,
                    lifecycle=lifecycle,
                    agent_run_invocation_id=agent_run_invocation_id,
                    failure_reason=failure_reason,
                    attempt=attempt,
                    include_relation=variant.include_relation,
                    include_trace=variant.include_trace,
                    storage_provider=storage_provider,
                )
        except TransactionOutcomeUnknownError:
            return AgentRunTerminalWriteResult(
                state="outcome_unknown",
                reason=OUTCOME_UNKNOWN_REASON,
            )
        except _StructuralAgentFactInvalid:
            return AgentRunTerminalWriteResult(
                state="structural_invalid",
                reason=LIFECYCLE_INVALID_REASON,
            )
        except _FailureVariantRetryable:
            continue
        except Exception:
            return AgentRunTerminalWriteResult(
                state="unavailable",
                reason=TERMINALIZATION_UNAVAILABLE_REASON,
            )
        return AgentRunTerminalWriteResult(
            state="failed",
            reason=committed_reason,
            trace_event=trace,
        )
    return AgentRunTerminalWriteResult(
        state="unavailable",
        reason=TERMINALIZATION_UNAVAILABLE_REASON,
    )


def attempt_failure_terminal_variant(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding | AgentRunBindingFacts,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    include_relation: bool,
    include_trace: bool,
    storage_provider=None,
) -> tuple[Event | None, str]:
    return _attempt_failure_terminal_variant_for_profile(
        app_home=app_home,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
        include_relation=include_relation,
        include_trace=include_trace,
        storage_provider=storage_provider,
    )


def _attempt_failure_terminal_variant_for_profile(
    *,
    app_home: Path,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    include_relation: bool,
    include_trace: bool,
    storage_provider=None,
) -> tuple[Event | None, str]:
    progress = AgentRunTerminalWriteProgress(
        AgentRunTerminalWriteStage.RELATION
        if include_relation
        else AgentRunTerminalWriteStage.TRACE
    )
    transactions: RollbackVerifyingTransactionManager | None = None
    scope: TransactionScope | None = None
    committed = False
    try:
        with (
            permission_storage_scope(
                app_home, storage_provider, preserve_result=lambda: committed
            ) as provider,
            provider.phase_session() as owner,
        ):
            try:
                with owner.admitted_transaction() as (session, active_scope, _):
                    transactions, scope = session.transactions, active_scope
                    trace, committed_reason = (
                        _attempt_failure_terminal_variant_for_profile_in_current_transaction(
                            session=session,
                            scope=scope,
                            profile=profile,
                            lifecycle=lifecycle,
                            agent_run_invocation_id=agent_run_invocation_id,
                            failure_reason=failure_reason,
                            attempt=attempt,
                            include_relation=include_relation,
                            include_trace=include_trace,
                            progress=progress,
                        )
                    )
                    receipt = _validate_terminal_receipt(
                        session=session,
                        scope=scope,
                        lifecycle=lifecycle,
                        agent_run_invocation_id=agent_run_invocation_id,
                        expected_state="failed",
                        expected_failure_reason=committed_reason,
                    )
                    trace = receipt.outer_trace_event or trace
            except TransactionOutcomeUnknownError:
                raise
            except Exception as exc:
                if scope is None:
                    raise
                # Native proof belongs to the still-live owner, before lease cleanup.
                require_confirmed_rollback(transactions=transactions, scope=scope, failure=exc)
                if isinstance(exc, (_StructuralAgentFactInvalid, _FailureVariantRetryable)):
                    raise
                if agent_run_failure_terminal_stage_allows_degraded_retry(progress.stage):
                    raise _FailureVariantRetryable from exc
                raise
            committed = True
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is None or cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Terminal cleanup is unconfirmed.")
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError("Terminal cleanup is unconfirmed.") from exc
        raise
    return trace, committed_reason


@dataclass(slots=True)
class AgentRunTerminalWriteProgress:
    """Phase evidence for classification only after the caller confirms rollback."""

    stage: AgentRunTerminalWriteStage = AgentRunTerminalWriteStage.PROVENANCE


def write_success_terminal_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    prepared: AgentRunBindingFacts,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
    progress: AgentRunTerminalWriteProgress | None = None,
) -> Event:
    """Stage canonical closure, not a committed result or permission to disclose.

    Caller owns admission, receipt validation, rollback, commit and cleanup.
    This phase never opens a connection, commits or retries.
    """
    return _write_success_terminal_for_profile_in_current_transaction(
        session=session,
        scope=scope,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=attempt,
        progress=progress,
    )


def _captured_relation(lifecycle, attempt):
    captured = captured_child_facts_from_attempt(attempt)
    if captured is None:
        raise _BoundModelProvenanceInvalid
    try:
        return captured, agent_run_model_relation_participants_from_captured(
            move_id=lifecycle.move_id, captured=captured
        )
    except ValueError:
        raise _BoundModelProvenanceInvalid from None


def _write_success_terminal_for_profile_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
    progress: AgentRunTerminalWriteProgress | None = None,
    _captured_relation_facts=None,
) -> Event:
    session.require_participants(scope)
    events, relations, transactions, runtime = (
        session.events,
        session.relations,
        session.transactions,
        session.runtime,
    )
    service, registry = session.runtime_commands, session.brane_commands
    progress = AgentRunTerminalWriteProgress() if progress is None else progress
    captured, relation_participants = (
        _captured_relation(lifecycle, attempt)
        if _captured_relation_facts is None
        else _captured_relation_facts
    )
    facts, eligibility = _require_closure_eligible_running_facts_for_terminalization_profile(
        profile=profile,
        runtime=runtime,
        events=events,
        relations=relations,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
    )
    if not _terminalization_profile_matches_durable_parent(profile, facts):
        raise _StructuralAgentFactInvalid
    if eligibility.memory_selection_provenance_invalid:
        raise _MemorySelectionProvenanceInvalid
    if eligibility.child_provenance_invalid:
        raise _BoundModelProvenanceInvalid
    if not canonical_captured_child_facts_match(
        facts,
        captured,
        require_success=True,
    ):
        raise _BoundModelProvenanceInvalid
    require_relation_targets_unused(
        relations=relations,
        participants=relation_participants,
    )
    trace_args = dict(
        profile=profile,
        agent_run_invocation_id=agent_run_invocation_id,
        invocation_state="succeeded",
        invocation_reason="agent_run_completed",
    )
    publish = getattr(type(registry), "publish_agent_run_provenance", None)
    trace = NotImplemented
    if publish is not None and _trace_writers_current():
        trace = publish(
            registry,
            scope=scope,
            participants=relation_participants,
            actor_id=profile.agent_provider_plugin_id,
            trace=_outer_trace_fields(**trace_args),
        )
    if trace is NotImplemented:
        registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
            participants=relation_participants,
            actor_id=profile.agent_provider_plugin_id,
            schema_version=1,
        )
        trace = _append_outer_trace_for_terminalization_profile(
            events=events,
            transactions=transactions,
            scope=scope,
            **trace_args,
        )
    progress.stage = AgentRunTerminalWriteStage.TERMINALIZATION
    transition_agent_run_lifecycle_in_current_transaction(
        service=service,
        scope=scope,
        lifecycle=lifecycle,
        terminal_state="completed",
        caller_plugin_id=profile.caller_plugin_id,
        agent_provider_plugin_id=profile.agent_provider_plugin_id,
        initiator=profile.initiator,
        **(
            {
                "expected_records": (facts.job, facts.run, facts.move),
                "closing": lifecycle_identity(
                    lifecycle=lifecycle, agent_run_invocation_id=agent_run_invocation_id
                ),
            }
            if transition_agent_run_lifecycle_in_current_transaction is _TRANSITION_RUN
            else {}
        ),
    )
    session.require_participants(scope)
    return trace


def write_failure_terminal_variant_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    prepared: AgentRunBindingFacts,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    include_relation: bool,
    include_trace: bool,
    progress: AgentRunTerminalWriteProgress | None = None,
) -> tuple[Event | None, str]:
    """Stage one existing failure shape; rollback must precede any degraded retry.

    Returned trace/reason are tentative until validation, commit and clean release.
    Unknown rollback/commit never permits another variant or external dispatch.
    """
    return _attempt_failure_terminal_variant_for_profile_in_current_transaction(
        session=session,
        scope=scope,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
        include_relation=include_relation,
        include_trace=include_trace,
        progress=progress,
    )


def _attempt_failure_terminal_variant_for_profile_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    include_relation: bool,
    include_trace: bool,
    progress: AgentRunTerminalWriteProgress | None = None,
) -> tuple[Event | None, str]:
    session.require_participants(scope)
    events, relations, transactions, runtime = (
        session.events,
        session.relations,
        session.transactions,
        session.runtime,
    )
    service, registry = session.runtime_commands, session.brane_commands
    progress = AgentRunTerminalWriteProgress() if progress is None else progress
    progress.stage = (
        AgentRunTerminalWriteStage.RELATION
        if include_relation
        else AgentRunTerminalWriteStage.TRACE
    )
    facts, eligibility = _require_closure_eligible_running_facts_for_terminalization_profile(
        profile=profile,
        runtime=runtime,
        events=events,
        relations=relations,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
    )
    if not _terminalization_profile_matches_durable_parent(profile, facts):
        raise _StructuralAgentFactInvalid
    captured = captured_child_facts_from_attempt(attempt)
    child_invalid = eligibility.child_provenance_invalid or captured_child_facts_contradict_durable(
        facts,
        captured,
    )
    memory_selection_invalid = eligibility.memory_selection_provenance_invalid
    active_failures = {failure_reason}
    if memory_selection_invalid:
        active_failures.add(MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
    if child_invalid:
        active_failures.add(BOUND_MODEL_PROVENANCE_INVALID_REASON)
    committed_reason = _select_failure_reason_for_terminalization_profile(
        profile,
        active_failures,
    )
    if include_relation:
        assert attempt is not None
        if memory_selection_invalid or child_invalid or captured is None or not captured.complete:
            raise _FailureVariantRetryable
        if not canonical_captured_child_facts_match(facts, captured):
            raise _BoundModelProvenanceInvalid
        participants = agent_run_model_relation_participants_from_captured(
            move_id=lifecycle.move_id, captured=captured
        )
        require_relation_targets_unused(
            relations=relations,
            participants=participants,
        )
        registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
            participants=participants,
            actor_id=profile.agent_provider_plugin_id,
            schema_version=1,
        )
    progress.stage = AgentRunTerminalWriteStage.TRACE
    trace = (
        _append_outer_trace_for_terminalization_profile(
            events=events,
            transactions=transactions,
            scope=scope,
            profile=profile,
            agent_run_invocation_id=agent_run_invocation_id,
            invocation_state="provider_failed",
            invocation_reason=committed_reason,
        )
        if include_trace
        else None
    )
    progress.stage = AgentRunTerminalWriteStage.CLOSURE
    transactions.require_active(scope)
    events.append_in_current_transaction(
        scope=scope,
        event_type=AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
        actor_id=profile.agent_provider_plugin_id,
        source=AGENT_RUN_EVENT_SOURCE,
        payload=_failure_closure_payload_for_terminalization_profile(
            profile=profile,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            failure_reason_code=committed_reason,
            memory_selection_recorded=(facts.memory_selection_event is not None),
            model_intent_recorded=facts.intent_event is not None,
            model_relation_recorded=include_relation,
            outer_trace_recorded=include_trace,
        ),
    )
    progress.stage = AgentRunTerminalWriteStage.TERMINALIZATION
    transition_agent_run_lifecycle_in_current_transaction(
        service=service,
        scope=scope,
        lifecycle=lifecycle,
        terminal_state="failed",
        caller_plugin_id=profile.caller_plugin_id,
        agent_provider_plugin_id=profile.agent_provider_plugin_id,
        initiator=profile.initiator,
    )
    session.require_participants(scope)
    return trace, committed_reason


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


def append_outer_trace(
    *,
    events: ConversationEventStore,
    transactions: ScopedTransactionManager,
    scope: TransactionScope,
    prepared: PreparedAgentRunBinding | AgentRunBindingFacts,
    agent_run_invocation_id: str,
    invocation_state: str,
    invocation_reason: str,
) -> Event:
    return _append_outer_trace_from_terminalization_profile(
        events=events,
        transactions=transactions,
        scope=scope,
        profile=_model_only_terminalization_profile(prepared),
        agent_run_invocation_id=agent_run_invocation_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
    )


def _append_outer_trace_for_terminalization_profile(
    *,
    events: ConversationEventStore,
    transactions: ScopedTransactionManager,
    scope: TransactionScope,
    profile: _AgentRunTerminalizationProfile,
    agent_run_invocation_id: str,
    invocation_state: str,
    invocation_reason: str,
) -> Event:
    if profile.model_only_prepared is not None:
        return append_outer_trace(
            events=events,
            transactions=transactions,
            scope=scope,
            prepared=profile.model_only_prepared,
            agent_run_invocation_id=agent_run_invocation_id,
            invocation_state=invocation_state,
            invocation_reason=invocation_reason,
        )
    return _append_outer_trace_from_terminalization_profile(
        events=events,
        transactions=transactions,
        scope=scope,
        profile=profile,
        agent_run_invocation_id=agent_run_invocation_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
    )


def _append_outer_trace_from_terminalization_profile(
    *,
    events: ConversationEventStore,
    transactions: ScopedTransactionManager,
    scope: TransactionScope,
    profile: _AgentRunTerminalizationProfile,
    agent_run_invocation_id: str,
    invocation_state: str,
    invocation_reason: str,
) -> Event:
    transactions.require_active(scope)
    return events.append_in_current_transaction(
        scope=scope,
        **_outer_trace_fields(
            profile=profile,
            agent_run_invocation_id=agent_run_invocation_id,
            invocation_state=invocation_state,
            invocation_reason=invocation_reason,
        ),
    )


def _outer_trace_fields(*, profile, agent_run_invocation_id, invocation_state, invocation_reason):
    trace_arguments = {
        "invocation_id": agent_run_invocation_id,
        "command_name": AGENT_RUN_INVOKE_COMMAND,
        "command_origin": profile.initiator.command_origin,
        "capability_name": AGENT_RUN_CAPABILITY_NAME,
        "requested_provider_id": profile.agent_provider_id,
        "selected_provider_id": profile.agent_provider_id,
        "selected_provider_plugin_id": profile.agent_provider_plugin_id,
        "selected_capability_name": AGENT_RUN_CAPABILITY_NAME,
        "selected_risk_class": RiskClass.HIGH.value,
        "invocation_state": invocation_state,
        "invocation_reason": invocation_reason,
        "provider_error_type": ("provider_error" if invocation_state != "succeeded" else None),
        "provider_error_reason": (
            CapabilityProviderFailureCode.PROVIDER_FAILED.value
            if invocation_state != "succeeded"
            else None
        ),
        "response_error": None,
    }
    if profile.initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert profile.caller_plugin_id is not None
        payload = capability_invocation_trace_payload(
            caller_plugin_id=profile.caller_plugin_id,
            **trace_arguments,
        )
    else:
        payload = capability_invocation_trace_payload_with_agent_run_initiator(
            initiator=profile.initiator.payload,
            **trace_arguments,
        )
    return dict(
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id=profile.initiator.actor_id,
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=payload,
    )


_TRACE_WRITERS = (
    append_outer_trace,
    _append_outer_trace_for_terminalization_profile,
    _append_outer_trace_from_terminalization_profile,
)
_TRANSITION_RUN = transition_agent_run_lifecycle_in_current_transaction


def _trace_writers_current():
    return (
        append_outer_trace,
        _append_outer_trace_for_terminalization_profile,
        _append_outer_trace_from_terminalization_profile,
    ) == _TRACE_WRITERS


_ORDINARY_RUN_VALIDATOR = validate_agent_run_facts


def _validate_terminal_receipt(
    *,
    session,
    scope,
    lifecycle,
    agent_run_invocation_id,
    expected_state,
    expected_failure_reason,
):
    """Validate provisional canonical facts without allowing validator writes."""
    checkpoint = session.transactions.phase_checkpoint(scope)
    identity = lifecycle_identity(
        lifecycle=lifecycle, agent_run_invocation_id=agent_run_invocation_id
    )
    facts = NotImplemented
    acquire = getattr(session, "read_terminal_run_receipt", None)
    if acquire is not None and validate_agent_run_facts is _ORDINARY_RUN_VALIDATOR:
        facts = acquire(identity, scope=scope)
    if facts is NotImplemented:
        facts = validate_agent_run_facts(
            runtime=session.runtime,
            events=session.events,
            relations=session.relations,
            job_id=lifecycle.job_id,
            locator=identity,
        )
    if not agent_run_terminal_readback_matches(
        facts,
        identity=identity,
        expected_state=expected_state,
        expected_failure_reason=expected_failure_reason,
    ):
        raise ValueError("Agent terminal receipt differs from the owned closure.")
    session.transactions.require_phase_unchanged(scope, checkpoint)
    return facts


def read_agent_run_facts_in_snapshot(
    *,
    session: ConversationStorageSession,
    job_id: str,
) -> AgentRunFactValidationResult:
    """Read one coherent committed view; caller owns namespace/disclosure authority."""
    with session.read_snapshot():
        return validate_agent_run_facts(
            runtime=session.runtime,
            events=session.events,
            relations=session.relations,
            job_id=job_id,
        )


def read_agent_run_facts(
    *,
    app_home: Path,
    job_id: str,
    storage_provider=None,
) -> AgentRunFactValidationResult:
    with (
        permission_storage_scope(app_home, storage_provider) as provider,
        provider.phase_session(readonly=True) as owner,
        owner.admitted_read() as (session, _),
    ):
        facts = validate_agent_run_facts(
            runtime=session.runtime,
            events=session.events,
            relations=session.relations,
            job_id=job_id,
        )
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is None or cleanup.confirmed is not True:
        raise TransactionScopeError("Run inspection cleanup is unconfirmed.")
    return facts
