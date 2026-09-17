"""Internal ADR-123 Sub-goal-1 sequential execution composition root.

No route, command, eligibility path, or provider-selection surface imports this
module.  It consumes only the guarded preparation custody and composes the
real SQLite-backed lifecycle around the already-bound plugin/model resources.
"""

from __future__ import annotations

from contextlib import closing, suppress
from datetime import UTC, datetime
from typing import Any

from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerAgentResultInvalidError,
    AgentRunSequentialWorkerCallbackFailedError,
    AgentRunSequentialWorkerCallbackInvalidError,
    AgentRunSequentialWorkerHandlerFailedError,
    AgentRunSequentialWorkerProtocolInvalidError,
    AgentRunSequentialWorkerUnavailableError,
)
from branespace.app.services.agent_runs.sequential import http_coordinator_hooks as _http
from branespace.app.services.agent_runs.sequential.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agent_runs.sequential.coordinator_computer import (
    _compose_sequential_computer_callback,
)
from branespace.app.services.agent_runs.sequential.coordinator_model import (
    _compose_sequential_model_callback,
)
from branespace.app.services.agent_runs.sequential.coordinator_native_tools import (
    _compose_sequential_native_tool_callbacks,
)
from branespace.app.services.agent_runs.sequential.coordinator_preparation import (
    _SequentialAgentRunExecutionCustody,
    _SequentialPreparedExecution,
)
from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.coordinator_terminal_results import (
    _result_after_terminalization,
    _unknown,
)
from branespace.app.services.agent_runs.sequential.currentness_contracts import (
    SequentialExecutionCurrentnessResult,
    SequentialExecutionCurrentnessState,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agent_runs.sequential.host_session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agent_runs.sequential.host_session_execution import (
    SequentialAgentCancellationContinuation,
)
from branespace.app.services.agent_runs.sequential.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agent_runs.sequential.live_cancellation import (
    _compose_sequential_agent_run_cancellation,
    _mint_sequential_agent_live_cancellation_control,
    _SequentialAgentLiveCancellationControlSlot,
)
from branespace.app.services.agent_runs.sequential.memory_callback import (
    SequentialMemoryRecallCallback,
    SequentialMemoryRecallFactLedgerAdapter,
    SequentialMemoryRecallFacts,
)
from branespace.app.services.agent_runs.sequential.memory_callback_contracts import (
    SequentialMemoryRecallIdentity,
)
from branespace.app.services.agent_runs.sequential.memory_observation import (
    SequentialMemoryObservation,
)
from branespace.app.services.agent_runs.sequential.memory_observation_adapter import (
    SequentialSQLiteMemoryObservationLedger,
)
from branespace.app.services.agent_runs.sequential.native_tool_callback import (
    SequentialImageDraftCustody,
)
from branespace.app.services.agent_runs.sequential.terminal_integrity import (
    SequentialAgentRunTerminalIntegrityFence,
    SequentialWorkerTerminationEvidence,
    _mint_clean_sequential_worker_termination_proof,
    _mint_known_sequential_worker_termination_proof,
)
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.app.services.agent_runs.sequential.transient_activity import (
    _require_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from branespace.app.services.agent_sessions.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.plugin_management.skills.provenance import skill_provenance_recorder
from branespace.app.services.plugin_management.skills.run_resources import RunSkillResources
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunProviderResult
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.runtime.service import RuntimeService


class SequentialAgentRunCoordinator:
    """Execute one exact private sequential custody to a proven terminal or uncertainty."""

    __slots__ = "_http_hooks", "_live_control_slot", "_output_workspace"

    def __init__(
        self,
        *,
        _live_control_slot: _SequentialAgentLiveCancellationControlSlot | None = None,
        _http_hooks: _http._SequentialHttpCoordinatorHooks | None = None,
        _output_workspace: AgentSessionOperationWorkspace | None = None,
    ) -> None:
        if _live_control_slot is not None and (
            type(_live_control_slot) is not _SequentialAgentLiveCancellationControlSlot
        ):
            raise TypeError("sequential live cancellation control slot is invalid.")
        if (
            _output_workspace is not None
            and type(_output_workspace) is not AgentSessionOperationWorkspace
        ):
            raise TypeError("sequential output workspace custody is invalid.")
        self._live_control_slot = _live_control_slot
        self._http_hooks = _http.revalidate(_http_hooks, _live_control_slot)
        self._output_workspace = _output_workspace

    def run(
        self,
        custody: _SequentialAgentRunExecutionCustody,
        *,
        activity_sink: _SequentialAgentActivitySink | None = None,
    ) -> SequentialAgentRunExecutionResult:
        if type(custody) is not _SequentialAgentRunExecutionCustody:
            raise TypeError("sequential execution requires exact preparation custody.")
        try:
            exact_activity_sink = _require_sequential_agent_activity_sink(activity_sink)
        except TypeError:
            raise TypeError("sequential execution requires exact preparation custody.") from None
        prepared = custody._claim_execution()
        try:
            return self._execute_prepared(
                prepared,
                _response_construction_destination=None,
                activity_sink=exact_activity_sink,
            )
        finally:
            if self._live_control_slot is not None:
                self._live_control_slot._close_from_owner()

    execute = run

    def _run_for_response_construction(
        self,
        custody: _SequentialAgentRunExecutionCustody,
        *,
        destination: object,
    ) -> None:
        from .response_construction_coordinator_result_handoff import (
            _SequentialResponseConstructionCoordinatorResultHandoff,
        )

        if (
            type(custody) is not _SequentialAgentRunExecutionCustody
            or type(destination) is not _SequentialResponseConstructionCoordinatorResultHandoff
        ):
            raise TypeError("sequential response-construction execution is unavailable.")
        destination._require_bound(coordinator=self, custody=custody)
        prepared = custody._claim_execution()
        try:
            try:
                self._execute_prepared(
                    prepared,
                    _response_construction_destination=destination,
                    activity_sink=None,
                )
                destination._publish()
            except BaseException:
                if not destination._recover_publication():
                    raise
        finally:
            if self._live_control_slot is not None:
                self._live_control_slot._close_from_owner()

    def _execute_prepared(
        self,
        prepared: _SequentialPreparedExecution,
        *,
        _response_construction_destination: object,
        activity_sink: _SequentialAgentActivitySink | None,
    ) -> SequentialAgentRunExecutionResult:
        result_destination = _response_construction_destination
        claim = prepared.session
        job = claim.job
        run = claim.run
        delegation = claim.delegation
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        observation: SequentialMemoryObservation | None = None
        operator_interrupt_event = (
            None
            if self._live_control_slot is None
            else self._live_control_slot._interrupt_event_from_owner()
        )
        operator_interrupt_resolution = (
            None
            if self._live_control_slot is None
            else self._live_control_slot._wait_for_interrupt_resolution_from_owner
        )

        with closing(
            connect_existing_database(database_path(resolve_home(prepared.app_home)))
        ) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            delegations = SQLiteSequentialRunDelegationStore(
                connection,
                transactions=transactions,
            )
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            branes = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relations,
                events=events,
                transactions=transactions,
            )
            predicate = claim.bind_move_session_predicate(
                connection=connection,
                transactions=transactions,
                currentness=prepared.currentness,
            )
            lifecycle = SequentialAgentMoveLifecycleOwner(
                job=job,
                run=run,
                actor_id=metadata["agent_provider_plugin_id"],
                runtime_store=runtime_store,
                runtime=runtime,
                transactions=transactions,
                session=predicate,
            )
            model_callback = _compose_sequential_model_callback(
                prepared=prepared,
                metadata=metadata,
                transactions=transactions,
                events=events,
                relations=relations,
                branes=branes,
                lifecycle=lifecycle,
            )
            native_tools = _compose_sequential_native_tool_callbacks(
                prepared=prepared,
                metadata=metadata,
                transactions=transactions,
                events=events,
                relations=relations,
                branes=branes,
                lifecycle=lifecycle,
                output_workspace=self._output_workspace,
            )
            memory_callback = _memory_callback(
                prepared=prepared,
                metadata=metadata,
                lifecycle=lifecycle,
                transactions=transactions,
                events=events,
                relations=relations,
                branes=branes,
            )
            computer = _compose_sequential_computer_callback(
                connection=connection,
                prepared=prepared,
                metadata=metadata,
                transactions=transactions,
                delegations=delegations,
                lifecycle=lifecycle,
                events=events,
                relations=relations,
                branes=branes,
                operator_interrupt_event=operator_interrupt_event,
                operator_interrupt_resolution=operator_interrupt_resolution,
                approval_presenter_factory=_http.presenter_factory(self._http_hooks),
            )
            host = SequentialAgentWorkerHostSession(
                run=run,
                session_id=prepared.semantic_input.session_id,
                worker_generation_id=prepared.worker.worker_generation_id,
                host_generation_id=prepared.currentness.host_generation_id,
                binding_digest=claim.binding.digest,
                authority_scope_digest=claim.authority_scope.digest,
                memory_mode=claim.binding.payload["memory_mode"],
                original_input=prepared.original_input,
                worker_session=prepared.worker,
                session_predicate=predicate,
                lifecycle=lifecycle,
                model_callback=model_callback,
                memory_callback=memory_callback,
                computer_callback=computer.callback,
                image_generation_callback=native_tools.image_generation,
                web_search_callback=native_tools.web_search,
                activity_sink=activity_sink,
                skill_resources=(
                    RunSkillResources(
                        home=prepared.app_home,
                        roots=prepared.plugin_source_roots,
                        goal=prepared.original_input,
                        workspace=self._output_workspace,
                        record=skill_provenance_recorder(
                            connection=connection,
                            transactions=transactions,
                            run_id=run.id,
                            actor_id=metadata["agent_provider_plugin_id"],
                        ),
                    )
                    if self._output_workspace is not None
                    else None
                ),
            )
            observation = _observation(
                prepared=prepared,
                metadata=metadata,
                transactions=transactions,
                runtime_store=runtime_store,
                events=events,
            )
            terminalizer = SequentialAgentRunTerminalizer(
                runtime_store=runtime_store,
                runtime=runtime,
                events=events,
                delegations=delegations,
                transactions=transactions,
                fence=SequentialAgentRunTerminalIntegrityFence(
                    transactions=transactions,
                    events=events,
                    relations=relations,
                    computer_operations=computer.operations,
                    computer_approvals=computer.approvals,
                    currentness=prepared.currentness,
                ),
            )

            worker_result: object | None = None
            worker_error: BaseException | None = None
            host.mark_worker_execution_started()
            try:
                if self._live_control_slot is not None:
                    control = _mint_sequential_agent_live_cancellation_control(
                        app_home=prepared.app_home,
                        host_session=host,
                        currentness=prepared.currentness,
                        delegation=delegation,
                    )
                    self._live_control_slot._publish_from_owner(control)
                    if self._http_hooks is not None:
                        self._http_hooks.ready(control, computer.approval_presenter)
                worker_execute = prepared.worker.execute
                worker_result = worker_execute(
                    semantic_input=prepared.semantic_input,
                    host_callbacks=host,
                )
            except BaseException as error:
                worker_error = error
            finally:
                host.mark_worker_execution_returned()

            if host.cancellation_requested():
                cancellation_result = _finish_requested_cancellation(
                    connection=connection,
                    prepared=prepared,
                    host=host,
                    observation=observation,
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
                if cancellation_result is not None:
                    return cancellation_result
                host.finish_execution_ownership()
            else:
                host.finish_execution_ownership()

            try:
                if worker_error is not None:
                    raise worker_error
                provider_result = worker_result
            except AgentRunSequentialWorkerCallbackInvalidError:
                return _finish_failure_with_currentness_precedence(
                    prepared=prepared,
                    host=host,
                    terminalizer=terminalizer,
                    delegations=delegations,
                    observation=observation,
                    reason_code="callback_invalid",
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            except AgentRunSequentialWorkerCallbackFailedError:
                callback_reason = _classify_callback_failure(host)
                if callback_reason is None:
                    return _unknown(
                        prepared,
                        observation,
                        reason="role_effect_outcome_unknown",
                        image_drafts=native_tools.image_drafts,
                        destination=result_destination,
                    )
                return _finish_failure_with_currentness_precedence(
                    prepared=prepared,
                    host=host,
                    terminalizer=terminalizer,
                    delegations=delegations,
                    observation=observation,
                    reason_code=callback_reason,
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            except AgentRunSequentialWorkerProtocolInvalidError:
                return _finish_failure_with_currentness_precedence(
                    prepared=prepared,
                    host=host,
                    terminalizer=terminalizer,
                    delegations=delegations,
                    observation=observation,
                    reason_code="worker_protocol_invalid",
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            except AgentRunSequentialWorkerHandlerFailedError:
                return _finish_failure_with_currentness_precedence(
                    prepared=prepared,
                    host=host,
                    terminalizer=terminalizer,
                    delegations=delegations,
                    observation=observation,
                    reason_code="worker_failed",
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            except AgentRunSequentialWorkerAgentResultInvalidError:
                return _finish_failure_with_currentness_precedence(
                    prepared=prepared,
                    host=host,
                    terminalizer=terminalizer,
                    delegations=delegations,
                    observation=observation,
                    reason_code="agent_result_invalid",
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            except AgentRunSequentialWorkerUnavailableError:
                currentness_reason = _currentness_precedence(
                    prepared,
                    delegations=delegations,
                )
                if currentness_reason == "outcome_unknown":
                    return _unknown(
                        prepared,
                        observation,
                        reason="binding_or_authority_currentness_unknown",
                        image_drafts=native_tools.image_drafts,
                        destination=result_destination,
                    )
                callback_reason = (
                    None if host.last_fatal_callback is None else _classify_callback_failure(host)
                )
                if (
                    callback_reason is not None
                    and prepared.worker.termination_evidence is not None
                    and host.relevant_effect_outcomes_are_known()
                ):
                    return _finish_known_failure(
                        prepared=prepared,
                        host=host,
                        terminalizer=terminalizer,
                        delegations=delegations,
                        observation=observation,
                        reason_code=currentness_reason or callback_reason,
                        image_drafts=native_tools.image_drafts,
                        destination=result_destination,
                    )
                evidence = prepared.worker.termination_evidence
                if (
                    currentness_reason is not None
                    and evidence is not None
                    and host.relevant_effect_outcomes_are_known()
                ):
                    return _finish_known_failure(
                        prepared=prepared,
                        host=host,
                        terminalizer=terminalizer,
                        delegations=delegations,
                        observation=observation,
                        reason_code=currentness_reason,
                        image_drafts=native_tools.image_drafts,
                        destination=result_destination,
                    )
                if (
                    evidence is not None
                    and not evidence.normal_exit
                    and host.relevant_effect_outcomes_are_known()
                    and not host.state_snapshot().cancellation_revoked
                ):
                    return _finish_known_failure(
                        prepared=prepared,
                        host=host,
                        terminalizer=terminalizer,
                        delegations=delegations,
                        observation=observation,
                        reason_code="worker_failed",
                        image_drafts=native_tools.image_drafts,
                        destination=result_destination,
                    )
                return _unknown(
                    prepared,
                    observation,
                    reason=_unknown_reason(host),
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            except BaseException:
                with suppress(BaseException):
                    prepared.worker.terminate()
                raise

            if type(provider_result) is not AgentRunProviderResult:
                with suppress(BaseException):
                    prepared.worker.terminate()
                return _unknown(
                    prepared,
                    observation,
                    reason="worker_custody_unproven",
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            proof, close_reason = _clean_worker_proof(prepared=prepared, host=host)
            if close_reason is not None:
                return _finish_failure_with_currentness_precedence(
                    prepared=prepared,
                    host=host,
                    terminalizer=terminalizer,
                    delegations=delegations,
                    observation=observation,
                    reason_code=close_reason,
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            if proof is None:
                return _unknown(
                    prepared,
                    observation,
                    reason="worker_custody_unproven",
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            latest_delegation = _latest_delegation(
                delegations,
                initialized=delegation,
            )
            if latest_delegation is None:
                return _unknown(
                    prepared,
                    observation,
                    reason="delegation_readback_unknown",
                    image_drafts=native_tools.image_drafts,
                    destination=result_destination,
                )
            terminal = terminalizer.terminalize_success(
                job_id=job.id,
                run_id=run.id,
                delegation_id=delegation.delegation_id,
                expected_delegation_revision=latest_delegation.revision,
                lifecycle_owner=host,
                worker=proof,
                provider_result=provider_result,
                recorded_at=_now(),
            )
            return _result_after_terminalization(
                prepared=prepared,
                terminal=terminal,
                observation=observation,
                image_drafts=native_tools.image_drafts,
                destination=result_destination,
            )


def _finish_requested_cancellation(
    *,
    connection: Any,
    prepared: _SequentialPreparedExecution,
    host: SequentialAgentWorkerHostSession,
    observation: SequentialMemoryObservation,
    image_drafts: SequentialImageDraftCustody | None,
    destination: object,
) -> SequentialAgentRunExecutionResult | None:
    try:
        continuation = host.claim_cancellation_continuation(timeout_seconds=2.0)
    except Exception:
        host.finish_execution_ownership_as_outcome_unknown()
        return _unknown(
            prepared,
            observation,
            reason="cancellation_outcome_unknown",
            image_drafts=image_drafts,
            destination=destination,
        )
    if continuation is None:
        return None
    if (
        type(continuation) is not SequentialAgentCancellationContinuation
        or continuation.run_id != prepared.session.run.id
        or continuation.session_id != prepared.semantic_input.session_id
        or continuation.worker_generation_id != prepared.worker.worker_generation_id
    ):
        raise RuntimeError("sequential cancellation continuation is invalid.")

    begun = continuation.result
    if continuation.custody is None:
        try:
            if begun.state in {"unavailable", "revision_conflict"}:
                return None
            return _unknown(
                prepared,
                observation,
                reason=begun.reason_code,
                image_drafts=image_drafts,
                destination=destination,
            )
        finally:
            host.finish_execution_ownership()

    try:
        try:
            cancellation = _compose_sequential_agent_run_cancellation(
                connection=connection,
                currentness=prepared.currentness,
            )
            finished = cancellation.finish_cancellation(continuation.custody)
        except Exception:
            retained = SequentialCancellationResult(
                state="cancellation_in_progress",
                reason_code="owner_continuation_required",
                delegation_revision=begun.delegation_revision,
                revocation_custody=continuation.custody,
            )
            return _unknown(
                prepared,
                observation,
                reason="cancellation_outcome_unknown",
                cancellation_continuation=retained,
                image_drafts=image_drafts,
                destination=destination,
            )
        if type(finished) is not SequentialCancellationResult:
            return _unknown(
                prepared,
                observation,
                reason="cancellation_outcome_unknown",
                image_drafts=image_drafts,
                destination=destination,
            )
        if finished.state == "cancelled" and finished.terminalization is not None:
            return _result_after_terminalization(
                prepared=prepared,
                terminal=finished.terminalization,
                observation=observation,
                image_drafts=image_drafts,
                destination=destination,
            )
        if (
            finished.state == "cancellation_in_progress"
            and finished.reason_code == "owner_continuation_required"
            and finished.revocation_custody is continuation.custody
        ):
            return _unknown(
                prepared,
                observation,
                reason=finished.reason_code,
                terminalization=finished.terminalization,
                cancellation_continuation=finished,
                image_drafts=image_drafts,
                destination=destination,
            )
        if finished.state == "unavailable":
            if image_drafts is not None:
                image_drafts.discard()
            try:
                observed = observation.discard_for_unknown_agent_outcome()
            except Exception:
                observed = None
            return SequentialAgentRunExecutionResult(
                state="unavailable",
                reason_code=finished.reason_code,
                job_id=prepared.session.job.id,
                run_id=prepared.session.run.id,
                terminalization=finished.terminalization,
                observation=observed,
                _response_construction_destination=destination,
            )
        return _unknown(
            prepared,
            observation,
            reason=finished.reason_code,
            terminalization=finished.terminalization,
            image_drafts=image_drafts,
            destination=destination,
        )
    finally:
        host.finish_execution_ownership()


def _memory_callback(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Any,
    lifecycle: SequentialAgentMoveLifecycleOwner,
    transactions: SQLiteUnitOfWork,
    events: SQLiteEventStore,
    relations: SQLiteRelationStore,
    branes: BraneRegistryService,
) -> SequentialMemoryRecallCallback | None:
    claim = prepared.session
    binding = claim.binding.payload
    if binding["memory_mode"] == "disabled":
        return None
    owner = prepared.memory_recall_owner
    revalidate = prepared.memory_recall_revalidate
    if owner is None or revalidate is None:
        raise RuntimeError("bound sequential Memory Recall custody is unavailable.")
    identity = SequentialMemoryRecallIdentity(
        invocation_id=metadata["invocation_id"],
        run_id=claim.run.id,
        agent_provider_id=binding["agent_provider_id"],
        agent_provider_plugin_id=binding["agent_provider_plugin_id"],
        binding_digest=claim.binding.digest,
        authority_scope_schema_id=claim.authority_scope.payload["schema_id"],
        authority_scope_digest=claim.authority_scope.digest,
        delegation_id=claim.delegation.delegation_id,
        delegation_scope_digest=claim.delegation.delegation_scope_digest,
        delegation_revision_at_admission=claim.delegation.revision,
        memory_provider_id=binding["memory_recall_provider_id"],
        memory_plugin_id=binding["memory_plugin_id"],
        memory_binding_digest=binding["memory_recall_binding_digest"],
        memory_authority_scope_digest=binding["memory_recall_authority_scope_digest"],
        execution_profile=binding["execution_profile"],
    )
    ledger = SequentialMemoryRecallFactLedgerAdapter(
        transactions=transactions,
        events=events,
        relation_writer=branes,
        relation_store=relations,
    )
    facts = SequentialMemoryRecallFacts(identity=identity, owner=owner, ledger=ledger)
    return SequentialMemoryRecallCallback(
        memory_mode="bound",
        identity=identity,
        original_input=prepared.original_input,
        owner=owner,
        lifecycle=lifecycle,
        facts=facts,
        revalidate=revalidate,
        session=prepared.currentness,
        worker_generation_id=prepared.worker.worker_generation_id,
    )


def _observation(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Any,
    transactions: SQLiteUnitOfWork,
    runtime_store: SQLiteRuntimeStore,
    events: SQLiteEventStore,
) -> SequentialMemoryObservation:
    claim = prepared.session
    binding = claim.binding.payload
    if binding["memory_mode"] == "disabled":
        return SequentialMemoryObservation(
            memory_mode="disabled",
            identity=None,
            original_input=prepared.original_input,
            owner=None,
            ledger=None,
            clock=_now,
        )
    owner = prepared.memory_observe_owner
    if owner is None:
        raise RuntimeError("bound sequential Memory Observe custody is unavailable.")
    identity = owner.identity
    if (
        identity.invocation_id != metadata["invocation_id"]
        or identity.job_id != claim.job.id
        or identity.run_id != claim.run.id
        or identity.agent_provider_id != binding["agent_provider_id"]
        or identity.agent_provider_plugin_id != binding["agent_provider_plugin_id"]
        or identity.binding_digest != claim.binding.digest
        or identity.authority_scope_digest != claim.authority_scope.digest
        or identity.memory_observe_provider_id != binding["memory_observe_provider_id"]
        or identity.memory_plugin_id != binding["memory_plugin_id"]
        or identity.memory_observe_binding_digest != binding["memory_observe_binding_digest"]
        or identity.memory_observe_authority_scope_digest
        != binding["memory_observe_authority_scope_digest"]
        or identity.memory_scope_digest != binding["memory_scope_digest"]
    ):
        raise RuntimeError("bound sequential Memory Observe identity changed.")
    return SequentialMemoryObservation(
        memory_mode="bound",
        identity=identity,
        original_input=prepared.original_input,
        owner=owner,
        ledger=SequentialSQLiteMemoryObservationLedger(
            transactions=transactions,
            runtime=runtime_store,
            events=events,
        ),
        clock=_now,
    )


def _clean_worker_proof(
    *,
    prepared: _SequentialPreparedExecution,
    host: SequentialAgentWorkerHostSession,
) -> tuple[SequentialWorkerTerminationEvidence | None, str | None]:
    try:
        callbacks = host.freeze_callbacks()
    except Exception:
        with suppress(BaseException):
            prepared.worker.terminate()
        return None, None
    try:
        prepared.worker.close()
    except AgentRunSequentialWorkerUnavailableError:
        evidence = prepared.worker.termination_evidence
        if evidence is None or not host.relevant_effect_outcomes_are_known():
            return None, None
        try:
            return (
                _mint_known_sequential_worker_termination_proof(
                    session=prepared.worker,
                    runtime_evidence=evidence,
                    callbacks=callbacks,
                ),
                "worker_protocol_invalid" if evidence.normal_exit else "worker_failed",
            )
        except Exception:
            return None, None
    evidence = prepared.worker.clean_termination_evidence
    if evidence is None:
        return None, None
    try:
        return (
            _mint_clean_sequential_worker_termination_proof(
                session=prepared.worker,
                runtime_evidence=evidence,
                callbacks=callbacks,
            ),
            None,
        )
    except Exception:
        return None, None


def _known_worker_proof(
    *,
    prepared: _SequentialPreparedExecution,
    host: SequentialAgentWorkerHostSession,
) -> SequentialWorkerTerminationEvidence | None:
    try:
        callbacks = host.freeze_callbacks()
    except Exception:
        return None
    evidence = prepared.worker.termination_evidence
    if evidence is None:
        with suppress(BaseException):
            prepared.worker.terminate()
        evidence = prepared.worker.termination_evidence
    if evidence is None or not host.relevant_effect_outcomes_are_known():
        return None
    try:
        return _mint_known_sequential_worker_termination_proof(
            session=prepared.worker,
            runtime_evidence=evidence,
            callbacks=callbacks,
        )
    except Exception:
        return None


def _finish_known_failure(
    *,
    prepared: _SequentialPreparedExecution,
    host: SequentialAgentWorkerHostSession,
    terminalizer: SequentialAgentRunTerminalizer,
    delegations: SQLiteSequentialRunDelegationStore,
    observation: SequentialMemoryObservation,
    reason_code: str,
    image_drafts: SequentialImageDraftCustody | None,
    destination: object,
) -> SequentialAgentRunExecutionResult:
    proof = _known_worker_proof(prepared=prepared, host=host)
    if proof is None:
        return _unknown(
            prepared,
            observation,
            reason=_unknown_reason(host),
            image_drafts=image_drafts,
            destination=destination,
        )
    claim = prepared.session
    latest_delegation = _latest_delegation(
        delegations,
        initialized=claim.delegation,
    )
    if latest_delegation is None:
        return _unknown(
            prepared,
            observation,
            reason="delegation_readback_unknown",
            image_drafts=image_drafts,
            destination=destination,
        )
    terminal = terminalizer.terminalize_failure(
        job_id=claim.job.id,
        run_id=claim.run.id,
        delegation_id=claim.delegation.delegation_id,
        expected_delegation_revision=latest_delegation.revision,
        lifecycle_owner=host,
        worker=proof,
        reason_code=reason_code,
        recorded_at=_now(),
    )
    return _result_after_terminalization(
        prepared=prepared,
        terminal=terminal,
        observation=observation,
        image_drafts=image_drafts,
        destination=destination,
    )


def _finish_failure_with_currentness_precedence(
    *,
    prepared: _SequentialPreparedExecution,
    host: SequentialAgentWorkerHostSession,
    terminalizer: SequentialAgentRunTerminalizer,
    delegations: SQLiteSequentialRunDelegationStore,
    observation: SequentialMemoryObservation,
    reason_code: str,
    image_drafts: SequentialImageDraftCustody | None,
    destination: object,
) -> SequentialAgentRunExecutionResult:
    currentness_reason = _currentness_precedence(
        prepared,
        delegations=delegations,
    )
    if currentness_reason == "outcome_unknown":
        return _unknown(
            prepared,
            observation,
            reason="binding_or_authority_currentness_unknown",
            image_drafts=image_drafts,
            destination=destination,
        )
    return _finish_known_failure(
        prepared=prepared,
        host=host,
        terminalizer=terminalizer,
        delegations=delegations,
        observation=observation,
        reason_code=currentness_reason or reason_code,
        image_drafts=image_drafts,
        destination=destination,
    )


def _currentness_precedence(
    prepared: _SequentialPreparedExecution,
    *,
    delegations: SQLiteSequentialRunDelegationStore,
) -> str | None:
    claim = prepared.session
    latest_delegation = _latest_delegation(
        delegations,
        initialized=claim.delegation,
    )
    if latest_delegation is None:
        return "outcome_unknown"
    try:
        result = prepared.currentness.inspect_lifecycle_currentness(
            phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
            job=claim.job,
            run=claim.run,
            delegation=latest_delegation,
        )
    except Exception:
        return "outcome_unknown"
    if type(result) is not SequentialExecutionCurrentnessResult:
        return "outcome_unknown"
    if result.state is SequentialExecutionCurrentnessState.READY:
        return None
    if result.state is SequentialExecutionCurrentnessState.DENIED:
        return "binding_or_authority_changed"
    return "outcome_unknown"


def _latest_delegation(
    delegations: SQLiteSequentialRunDelegationStore,
    *,
    initialized: SequentialRunDelegation,
) -> SequentialRunDelegation | None:
    """Strictly read the current mutable state while preserving immutable scope."""

    try:
        latest = delegations.get(initialized.delegation_id)
    except Exception:
        return None
    if (
        type(latest) is not SequentialRunDelegation
        or latest.scope != initialized.scope
        or latest.delegation_scope_digest != initialized.delegation_scope_digest
    ):
        return None
    return latest


def _classify_callback_failure(
    host: SequentialAgentWorkerHostSession,
) -> str | None:
    fatal = host.last_fatal_callback
    if fatal is None:
        return "callback_invalid"
    role, reason = fatal
    if reason == "outcome_unknown":
        return None
    if role == "computer_execution":
        return host.last_fatal_failure_code or "callback_invalid"
    if reason in {"authority_denied", "binding_changed", "cancelled"}:
        return "binding_or_authority_changed"
    if reason == "protocol_invalid" and role not in {
        "memory_recall",
        "model_inference",
    }:
        return "callback_invalid"
    if role == "memory_recall":
        return "memory_recall_failed"
    if role == "model_inference":
        return "model_inference_failed"
    if role == "image_generation":
        return "image_generation_failed"
    if role == "web_search":
        return "web_search_failed"
    return "callback_invalid"


def _unknown_reason(host: SequentialAgentWorkerHostSession) -> str:
    try:
        state = host.state_snapshot()
    except Exception:
        return "worker_custody_unproven"
    if state.outcome_unknown or state.operation_active or state.frame_pending:
        return "role_effect_outcome_unknown"
    return "worker_custody_unproven"


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


__all__ = ["SequentialAgentRunCoordinator"]
