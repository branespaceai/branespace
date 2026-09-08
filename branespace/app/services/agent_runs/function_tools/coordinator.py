"""Managed CLI or Web execution from one consumed function-tool launch custody.

The first composition retains disabled Memory and absent native/typed roles.
It joins actual worker, grant, callback, ledger and termination owners; neither
this entry point nor its caller can manufacture initial or operation consent.
"""

from __future__ import annotations

from contextlib import ExitStack, closing
from datetime import UTC, datetime
from threading import current_thread
from uuid import uuid4

from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerAgentResultInvalidError,
    AgentRunSequentialWorkerCallbackFailedError,
    AgentRunSequentialWorkerCallbackInvalidError,
    AgentRunSequentialWorkerHandlerFailedError,
    AgentRunSequentialWorkerProtocolInvalidError,
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.runtime.agent_run_worker_semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.services.agent_runs.function_tools.callbacks import FunctionToolWorkerCallbacks
from branespace.app.services.agent_runs.function_tools.cli_presenter import (
    FunctionToolCliOperationPresenter,
)
from branespace.app.services.agent_runs.function_tools.currentness import FunctionToolRunCurrentness
from branespace.app.services.agent_runs.function_tools.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agent_runs.function_tools.initial_launch_custody import (
    FunctionToolInitialLaunchCustody,
)
from branespace.app.services.agent_runs.sequential.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SequentialCancellationResult,
)
from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.currentness_computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agent_runs.sequential.live_cancellation import (
    _compose_sequential_agent_run_cancellation,
)
from branespace.app.services.agent_runs.sequential.memory_observation import (
    SequentialMemoryObservationResult,
)
from branespace.app.services.agent_runs.sequential.model_callback_contracts import (
    SequentialAgentModelCallbackIdentity,
)
from branespace.app.services.agent_runs.sequential.terminal_integrity import (
    SequentialAgentRunTerminalIntegrityFence,
    _mint_clean_sequential_worker_termination_proof,
    _mint_known_sequential_worker_termination_proof,
)
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.app.services.agent_runs.sequential.transient_activity import (
    _require_sequential_agent_activity_sink,
)
from branespace.app.services.agent_tools.function_tool_admission import (
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
)
from branespace.app.services.agent_tools.function_tool_custody import RunToolCustody
from branespace.app.services.agent_tools.function_tool_model_execution import (
    _BoundFunctionToolModel,
)
from branespace.app.services.agent_tools.function_tool_model_moves import FunctionToolModelMoves
from branespace.app.services.agent_tools.function_tool_operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.app.services.agent_tools.function_tool_operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.connections.remote_tool_execution import RemoteFunctionToolExecutor
from branespace.app.services.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
)
from branespace.data_layer.sqlite.agent_run_delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.agent_run_delegations.computer_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.definitions import tool_definition_set_digest
from branespace.kernel.domain.agent_tools.operations import RunToolLimits
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.runtime.service import RuntimeService

__all__: tuple[str, ...] = ()
_UNAVAILABLE = "function_tool_coordinator_unavailable"


def execute_function_tool_cli_launch(custody, *, activity_sink=None):
    """Execute once on the consent owner's thread; release output only after closure."""
    return _execute_function_tool_launch(
        custody, activity_sink=activity_sink, command_origin="local.cli", presenter_ready=None
    )


def execute_function_tool_web_launch(custody, *, presenter_ready, activity_sink=None):
    """Attach the actual Web tool presenter before the first worker model request.

    The trusted application host receives the Job-only session and bounded
    presenter for delivery to its authenticated Shell. This notification is
    not an approval callback; decisions still require exact signed proofs.
    """
    if not callable(presenter_ready):
        raise RuntimeError(_UNAVAILABLE)
    return _execute_function_tool_launch(
        custody,
        activity_sink=activity_sink,
        command_origin="local.http",
        presenter_ready=presenter_ready,
    )


def _execute_function_tool_launch(custody, *, activity_sink, command_origin, presenter_ready):
    if (
        type(custody) is not FunctionToolInitialLaunchCustody
        or current_thread() is not custody._thread
        or custody._claimed
        or custody._closed
        or custody._turn is None
        or custody._prepared.prepare_result.plan.payload["command_origin"] != command_origin
    ):
        raise RuntimeError(_UNAVAILABLE)
    activity = _require_sequential_agent_activity_sink(activity_sink)
    turn = custody._turn
    result = None
    try:
        with ExitStack() as resources:
            resources.callback(custody.close)
            prepared, _, claim, computer_plan = custody._claim_for_worker_launch()
            profile, computer = prepared.profile, prepared.computer
            request = AgentRunRequest.from_sequential_payload(
                prepared.prepare_result.plan.payload["request"]
            )
            connection = resources.enter_context(
                closing(connect_existing_database(database_path(profile.home)))
            )
            transactions = SQLiteUnitOfWork(connection)
            worker = launch_agent_run_sequential_worker(
                app_home=profile.home, recipe=profile.agent.worker_recipe
            )
            resources.callback(worker.terminate)
            session_id = str(uuid4())
            proof = _mint_sequential_computer_currentness_from_prepared_resource(
                app_home=profile.home,
                plugin_source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                prepared_resource=computer._prepared_resource_for_currentness(),
                run_resource=computer,
                binding=claim.binding,
                authority_scope=claim.authority_scope,
            )
            live = FunctionToolRunCurrentness(
                profile=profile,
                claim=claim,
                computer_proof=proof,
                worker=worker,
                session_id=session_id,
                connection=connection,
                transactions=transactions,
            )
            resources.callback(live.close)
            if live._turn != turn:
                raise RuntimeError(_UNAVAILABLE)
            callbacks, values = _callbacks(
                resources,
                connection,
                transactions,
                prepared,
                claim,
                live,
                worker,
                presenter_ready=presenter_ready,
            )
            host = FunctionToolWorkerHostSession(
                currentness=live,
                callbacks=callbacks,
                original_input=request.text_goals,
                activity_sink=activity,
            )
            resources.callback(_retire_host, host, worker)
            semantic = _semantic(prepared, claim, computer_plan, request, values, session_id)
            terminalizer = _terminalizer(connection, transactions, live)
            result = _execute(worker, host, semantic, callbacks, terminalizer, claim, live)
        return result
    except Exception:
        return SequentialAgentRunExecutionResult(
            state="outcome_unknown",
            reason_code=_UNAVAILABLE,
            job_id=turn.job_id,
            run_id=turn.run_id,
            terminalization=None if result is None else result.terminalization,
        )


def _callbacks(
    resources, connection, transactions, prepared, claim, live, worker, *, presenter_ready
):
    profile = prepared.profile
    bindings, model_scope = (
        profile.record.document.function_tool_bindings,
        profile.agent.model.authority_scope,
    )
    leaves = tuple(
        FunctionToolLeafScope(tool.authority_scope.schema_id, tool.authority_scope.payload)
        for tool in profile.remote_tools
    )
    admission = FunctionToolRunAdmission(
        connection=connection,
        transactions=transactions,
        binding=claim.binding,
        job_id=claim.job.id,
        run_id=claim.run.id,
        worker_generation=worker.worker_generation_id,
        leaf_scopes=leaves,
        read_current_boundary=live.read_current_boundary,
        read_settlement_boundary=live.read_settlement_boundary,
        remote_tools=profile.remote_tools,
    )
    resources.callback(admission.close)
    with transactions.transaction() as scope:
        requirements = admission.derive_requirements(scope=scope)
    deadline = claim.delegation.scope.expires_at
    values = RunToolCustody(
        bindings=bindings,
        run_id=claim.run.id,
        worker_generation=worker.worker_generation_id,
        model_scope=model_scope,
        tool_scopes=admission.agent_use_scopes,
        expires_at=deadline,
    )
    resources.callback(values.close)
    journal = FunctionToolInvocationJournal(
        connection=connection,
        transactions=transactions,
        bindings=bindings,
        limits=RunToolLimits.from_bindings(
            bindings, issued_at=claim.delegation.scope.consumed_at, deadline=deadline
        ),
        run_id=claim.run.id,
        worker_generation=worker.worker_generation_id,
        requirements=requirements,
        agent_use_scopes=admission.agent_use_scopes,
        leaf_scopes=tuple((leaf.schema_id, leaf.digest) for leaf in leaves),
        model_scope=model_scope,
        require_current=admission.require_current,
        require_settlement_current=admission.require_settlement_current,
    )
    resources.callback(journal.close)
    executor = RemoteFunctionToolExecutor(admission=admission, journal=journal, custody=values)
    resources.callback(executor.close)
    presenter = _operation_presenter(
        resources=resources,
        prepared=prepared,
        claim=claim,
        admission=admission,
        journal=journal,
        values=values,
        presenter_ready=presenter_ready,
    )
    bound = _BoundFunctionToolModel(
        home=profile.home,
        plugin_source_roots=profile.source_roots,
        document=profile.record.document,
        prepared=profile.agent.model,
        admission=admission,
        custody=values,
        identity=_identity(claim, profile, worker),
        session=live,
        connection=connection,
        transactions=transactions,
    )
    model = FunctionToolModelMoves(connection=connection, bound=bound, deadline=deadline)
    resources.callback(model.close)
    callbacks = FunctionToolWorkerCallbacks(
        model_moves=model, remote_executor=executor, presenter=presenter
    )
    resources.callback(callbacks.close)
    return callbacks, values


def _operation_presenter(
    *, resources, prepared, claim, admission, journal, values, presenter_ready
):
    web = prepared.computer._web_presenter_context_for_operation_approval()
    if web is None:
        if presenter_ready is not None:
            raise RuntimeError(_UNAVAILABLE)
        approval = FunctionToolOperationApprovals.for_controlling_terminal(
            admission=admission, journal=journal, custody=values
        )
        resources.callback(approval.close)
        presenter = FunctionToolCliOperationPresenter(approvals=approval)
        resources.callback(presenter.close)
        return presenter
    if not callable(presenter_ready):
        raise RuntimeError(_UNAVAILABLE)
    deadline = claim.delegation.scope.expires_at
    parent = web.registry.resolve_active_successor(
        presenter_session_id=web.session.presenter_session_id,
        shell_origin=web.shell_origin,
        actor_id=web.session.actor_id,
        authority_scope=web.session.authority_scope,
        host_generation_id=web.session.host_generation_id,
        minimum_expires_at=deadline,
    )
    session = web.registry.issue_tool_operation_session(
        parent=parent, job_id=claim.job.id, expires_at=deadline
    )
    resources.callback(
        web.registry.retire_tool_operation_session,
        job_id=claim.job.id,
        presenter_session_id=session.presenter_session_id,
    )
    approval = FunctionToolOperationApprovals(
        admission=admission,
        journal=journal,
        custody=values,
        presenters=web.registry,
        presenter_session_id=session.presenter_session_id,
    )
    resources.callback(approval.close)
    presenter = FunctionToolOperationPresenter(approvals=approval)
    resources.callback(presenter.close)
    presenter_ready(presenter=presenter, session=session)
    return presenter


def _identity(claim, profile, worker):
    metadata, bound, model_scope = (
        claim.job.payload,
        claim.binding.payload,
        profile.agent.model.authority_scope,
    )
    return SequentialAgentModelCallbackIdentity(
        invocation_id=metadata["invocation_id"],
        job_id=claim.job.id,
        run_id=claim.run.id,
        initiator=metadata["initiator"],
        binding_digest=claim.binding.digest,
        authority_scope_schema_id=claim.authority_scope.payload["schema_id"],
        authority_scope_digest=claim.authority_scope.digest,
        delegation_id=claim.delegation.delegation_id,
        delegation_scope_digest=claim.delegation.delegation_scope_digest,
        delegation_revision_at_admission=claim.delegation.revision,
        model_authority_scope_schema_id=model_scope.schema_id,
        model_authority_scope_digest=model_scope.digest,
        worker_generation_id=worker.worker_generation_id,
        **{
            key: bound[key]
            for key in (
                "execution_profile",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
                "memory_mode",
            )
        },
    )


def _semantic(prepared, claim, computer_plan, request, custody, session_id):
    definitions = [item.definition.payload for item in custody.worker_definitions()]
    bindings = prepared.profile.record.document.function_tool_bindings
    return AgentRunSequentialWorkerSemanticInput(
        request=to_json_compatible(request.payload),
        run_id=claim.run.id,
        session_id=session_id,
        provider_context=to_json_compatible(
            {
                "schema_id": "agent.run.sequential.provider_context.v2",
                "schema_version": 2,
                "binding_digest": claim.binding.digest,
                "computer_plan": computer_plan.payload,
                "execution_profile": claim.binding.payload["execution_profile"],
                "memory_mode": "disabled",
                "plugin_settings": prepared.profile.worker_settings.payload,
                "image_generation_available": False,
                "web_search_available": False,
                "tool_definitions": definitions,
                "tool_binding_set_digest": bindings.digest,
                "tool_definition_set_digest": tool_definition_set_digest(
                    bindings.digest, definitions
                ),
            }
        ),
    )


def _terminalizer(connection, transactions, live):
    events, runtime = SQLiteEventStore(connection), SQLiteRuntimeStore(connection)
    fence = SequentialAgentRunTerminalIntegrityFence(
        transactions=transactions,
        events=events,
        relations=SQLiteRelationStore(connection),
        computer_operations=SQLiteSequentialRunComputerExecutionStore(
            connection, transactions=transactions
        ),
        computer_approvals=SQLiteSequentialComputerOperationApprovalStore(
            connection, transactions=transactions
        ),
        currentness=live,
    )
    return SequentialAgentRunTerminalizer(
        runtime_store=runtime,
        runtime=RuntimeService(runtime=runtime, events=events, transactions=transactions),
        events=events,
        transactions=transactions,
        delegations=SQLiteSequentialRunDelegationStore(connection, transactions=transactions),
        fence=fence,
    )


def _execute(worker, host, semantic, callbacks, terminalizer, claim, live):
    provider_result, failure = None, None
    cancellation, cancel_requested = None, False
    host.mark_worker_execution_started()
    try:
        provider_result = worker.execute(semantic_input=semantic, host_callbacks=host)
    except AgentRunSequentialWorkerAgentResultInvalidError:
        failure = "agent_result_invalid"
    except (
        AgentRunSequentialWorkerProtocolInvalidError,
        AgentRunSequentialWorkerCallbackInvalidError,
    ):
        failure = "worker_protocol_invalid"
    except (
        AgentRunSequentialWorkerUnavailableError,
        AgentRunSequentialWorkerHandlerFailedError,
        AgentRunSequentialWorkerCallbackFailedError,
    ):
        failure = (
            "model_inference_failed"
            if callbacks.failure_kind == "model_callback_failed"
            else "worker_failed"
        )
    finally:
        try:
            try:
                worker.close()
            except AgentRunSequentialWorkerUnavailableError:
                worker.terminate()
                failure = failure or "worker_failed"
            host.freeze_callbacks()
            cancel_requested = live._turn_cancellation_requested()
            if cancel_requested:
                cancellation = _begin_requested_cancellation(host, claim, live)
        finally:
            host.mark_worker_execution_returned()
    if cancel_requested:
        return _finish_requested_cancellation(host, claim, cancellation)
    mint = (
        _mint_clean_sequential_worker_termination_proof
        if failure is None
        else _mint_known_sequential_worker_termination_proof
    )
    proof = mint(
        session=worker,
        runtime_evidence=worker.clean_termination_evidence
        if failure is None
        else worker.termination_evidence,
        callbacks=host.freeze_callbacks(),
    )
    values = dict(
        job_id=claim.job.id,
        run_id=claim.run.id,
        delegation_id=claim.delegation.delegation_id,
        expected_delegation_revision=claim.delegation.revision,
        lifecycle_owner=host,
        worker=proof,
        recorded_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    terminal = (
        terminalizer.terminalize_success(**values, provider_result=provider_result)
        if failure is None
        else terminalizer.terminalize_failure(**values, reason_code=failure)
    )
    return _terminal_result(terminal, claim)


def _begin_requested_cancellation(host, claim, live):
    # The bounded callback has settled and the worker has been reaped. Reserve
    # before the existing worker-return linearizer closes cancellation admission.
    reservation = host.reserve_cancellation_attempt()
    if reservation is None:
        raise RuntimeError(_UNAVAILABLE)
    cancellation = None
    try:
        cancellation = _compose_sequential_agent_run_cancellation(
            connection=live._connection, currentness=live
        )
        delegation = live._delegations.get(claim.delegation.delegation_id)
        timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        result = cancellation.begin_cancellation(
            job_id=claim.job.id,
            run_id=claim.run.id,
            delegation_id=claim.delegation.delegation_id,
            expected_delegation_revision=delegation.revision,
            owner=host,
            reason_code="operator_cancelled",
            revoked_at=timestamp,
            closed_at=timestamp,
        )
    except Exception:
        result = SequentialCancellationResult(
            state="outcome_unknown", reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON
        )
    host.publish_cancellation_result(reservation, result)
    return cancellation


def _finish_requested_cancellation(host, claim, cancellation):
    continuation = host.claim_cancellation_continuation(timeout_seconds=0)
    result = None if continuation is None else continuation.result
    if continuation is not None and continuation.custody is not None:
        result = cancellation.finish_cancellation(continuation.custody)
    terminal = None if result is None else result.terminalization
    if result is not None and result.state == "cancelled" and terminal is not None:
        return _terminal_result(terminal, claim)
    return SequentialAgentRunExecutionResult(
        state="outcome_unknown",
        reason_code="function_tool_cancellation_unknown",
        job_id=claim.job.id,
        run_id=claim.run.id,
        terminalization=terminal,
    )


def _terminal_result(terminal, claim):
    known = terminal.state in {"succeeded", "failed", "cancelled"}
    return SequentialAgentRunExecutionResult(
        state=terminal.state,
        reason_code=terminal.reason_code,
        job_id=claim.job.id,
        run_id=claim.run.id,
        response=terminal.response if terminal.state == "succeeded" else None,
        terminalization=terminal,
        observation=SequentialMemoryObservationResult(
            agent_terminal_state="completed" if terminal.state == "succeeded" else terminal.state,
            observation_lane_state="disabled",
            coordination_state="disabled",
        )
        if known
        else None,
    )


def _retire_host(host, worker):
    try:
        worker.terminate()
    finally:
        host.freeze_callbacks()
        if host._execution_state().execution_phase == "returned":
            host.finish_execution_ownership()
