"""Managed CLI or Web execution from one consumed function-tool launch custody.

Selected native tools share the serial Run with model and function-tool calls.
It joins actual worker, grant, callback, ledger and termination owners; neither
this entry point nor its caller can manufacture initial or operation consent.
"""

from __future__ import annotations

from contextlib import ExitStack, suppress
from datetime import UTC, datetime
from threading import current_thread
from uuid import uuid4

from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerAgentResultInvalidError,
    AgentRunSequentialWorkerCallbackFailedError,
    AgentRunSequentialWorkerCallbackInvalidError,
    AgentRunSequentialWorkerHandlerFailedError,
    AgentRunSequentialWorkerProtocolInvalidError,
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.function_tools.execution.artifact_composition import (
    compose_computer_artifact_acquisition,
)
from branespace.app.services.agents.runs.function_tools.execution.callbacks import (
    FunctionToolWorkerCallbacks,
)
from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
    FunctionToolCliOperationPresenter,
)
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.delegation_custody import (
    publish_function_tool_delegations,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.native_roles import (
    FunctionToolNativeRoles,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    open_function_tool_execution_storage,
)
from branespace.app.services.agents.runs.function_tools.execution.typed_tools import (
    prepare_typed_tool_executor,
    typed_tool_review,
)
from branespace.app.services.agents.runs.function_tools.preparation.launch_custody import (
    FunctionToolInitialLaunchCustody,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.presenter import (
    LocalSequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.terminal_results import (
    _known_terminal_result,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _require_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentWorkerHostSessionUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _compose_sequential_agent_run_cancellation,
    _mint_sequential_agent_live_cancellation_control,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    SequentialAgentRunTerminalIntegrityFence,
    _mint_clean_sequential_worker_termination_proof,
    _mint_known_sequential_worker_termination_proof,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
    require_function_tool_initial_input,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.authority.leaf import (
    captured_function_tool_leaf_scopes,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.app.services.agents.tools.execution.custody import RunToolCustody
from branespace.app.services.agents.tools.execution.model import (
    _BoundFunctionToolModel,
)
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.management.skills.catalog import installed_skills_in_session
from branespace.app.services.extensions.management.skills.provenance import (
    skill_provenance_recorder,
)
from branespace.app.services.extensions.management.skills.run_resources import RunSkillResources
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.declarations.definitions import tool_definition_set_digest
from branespace.kernel.domain.tools.agent.execution.operations import RunToolLimits

__all__: tuple[str, ...] = ()
_UNAVAILABLE = "function_tool_coordinator_unavailable"


def execute_function_tool_cli_launch(
    custody,
    *,
    activity_sink=None,
    computer_process_gates=None,
    live_control_ready=None,
    provisional_response_ready=None,
    model_input_capture=None,
):
    """Execute once on the consent owner's thread; release output only after closure."""
    return _execute_function_tool_launch(
        custody,
        activity_sink=activity_sink,
        command_origin="local.cli",
        presenter_ready=None,
        computer_process_gates=computer_process_gates,
        computer_presenter_factory=lambda *_: LocalSequentialComputerOperationApprovalPresenter(),
        live_control_ready=live_control_ready,
        provisional_response_ready=provisional_response_ready,
        model_input_capture=model_input_capture,
    )


def execute_function_tool_web_launch(
    custody,
    *,
    presenter_ready,
    artifact_presenter_ready=None,
    activity_sink=None,
    computer_process_gates=None,
    computer_presenter_factory=None,
    live_control_ready=None,
    provisional_response_ready=None,
    model_input_capture=None,
):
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
        artifact_presenter_ready=artifact_presenter_ready,
        computer_process_gates=computer_process_gates,
        computer_presenter_factory=computer_presenter_factory or (lambda *_: None),
        live_control_ready=live_control_ready,
        provisional_response_ready=provisional_response_ready,
        model_input_capture=model_input_capture,
    )


def execute_function_tool_remote_launch(
    custody,
    *,
    activity_sink=None,
    computer_process_gates=None,
    live_control_ready=None,
    provisional_response_ready=None,
    model_input_capture=None,
):
    from branespace.app.services.governance.remote_channels.computer_presenter import (
        _RemoteComputerPresenter,
    )
    from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority

    if (
        type(custody) is not FunctionToolInitialLaunchCustody
        or type(custody._prepared.remote) is not _RemoteTurnAuthority
    ):
        raise RuntimeError(_UNAVAILABLE)
    custody._prepared.remote.bind_run(custody)
    return _execute_function_tool_launch(
        custody,
        activity_sink=activity_sink,
        command_origin="remote.channel",
        presenter_ready=None,
        computer_process_gates=computer_process_gates,
        computer_presenter_factory=lambda _, identity: _RemoteComputerPresenter(
            custody._prepared.computer,
            identity,
        ),
        live_control_ready=live_control_ready,
        provisional_response_ready=provisional_response_ready,
        model_input_capture=model_input_capture,
    )


def _execute_function_tool_launch(
    custody,
    *,
    activity_sink,
    command_origin,
    presenter_ready,
    computer_process_gates,
    computer_presenter_factory,
    live_control_ready,
    provisional_response_ready,
    artifact_presenter_ready=None,
    model_input_capture=None,
):
    if (
        type(custody) is not FunctionToolInitialLaunchCustody
        or current_thread() is not custody._thread
        or custody._claimed
        or custody._closed
        or custody._turn is None
        or custody._prepared.prepare_result.plan.payload["command_origin"] != command_origin
        or computer_process_gates is not None
        and type(computer_process_gates) is not ComputerExecutionProcessGates
        or not callable(computer_presenter_factory)
        or live_control_ready is not None
        and not callable(live_control_ready)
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
            persistence = open_function_tool_execution_storage(resources, prepared)
            delegations = publish_function_tool_delegations(
                custody,
                prepared=prepared,
                claim=claim,
                storage=persistence.storage,
            )
            vault = default_secret_vault_registry()
            memory = (
                None
                if custody._memory is None
                else custody._memory._build_runtime_owners(
                    session=claim,
                    storage=persistence.storage,
                    vault=vault,
                )
            )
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
            live, callbacks, values, skills, admit_disclosure = _callbacks(
                resources,
                prepared,
                claim,
                worker,
                storage=persistence.storage,
                history=persistence.history,
                computer_proof=proof,
                memory=memory,
                session_id=session_id,
                expected_turn=turn,
                vault=vault,
                presenter_ready=presenter_ready,
                delegations=delegations,
                model_input_capture=model_input_capture,
                context_activity=activity,
            )
            native = None
            if (
                profile.image_generation is not None
                or profile.web_search is not None
                or computer_process_gates is not None
                or memory is not None
            ):
                native = FunctionToolNativeRoles(
                    callbacks=callbacks,
                    currentness=live,
                    output_workspace=prepared.operation_workspace,
                )
                resources.callback(native.close)
                if memory is not None:
                    native.compose_memory(original_input=request.text_goals)
                if computer_process_gates is not None:
                    native.compose_computer(
                        computer_plan=computer_plan,
                        process_gates=computer_process_gates,
                        presenter_factory=computer_presenter_factory,
                    )
            acquisition_available = compose_computer_artifact_acquisition(
                resources=resources,
                native=native,
                prepared=prepared,
                claim=claim,
                live=live,
                callbacks=callbacks,
                process_gates=computer_process_gates,
                presenter_ready=artifact_presenter_ready,
            )
            host = FunctionToolWorkerHostSession(
                currentness=live,
                callbacks=callbacks,
                original_input=request.text_goals,
                activity_sink=activity,
                native_roles=native,
                skill_resources=RunSkillResources(
                    home=profile.home,
                    skills=skills,
                    goal=request.text_goals,
                    workspace=prepared.operation_workspace,
                    record=skill_provenance_recorder(
                        storage=persistence.storage,
                        expected_history=persistence.history,
                        run_id=live._run.id,
                        actor_id=profile.agent.caller_activation.plugin_id,
                    ),
                ),
            )
            resources.callback(_retire_host, host, worker)
            semantic = _semantic(
                prepared,
                claim,
                computer_plan,
                request,
                values,
                session_id,
                acquisition_available=acquisition_available,
            )
            terminalizer = _terminalizer(live)
            result = _execute(
                worker,
                host,
                semantic,
                callbacks,
                terminalizer,
                claim,
                live,
                before_disclosure=admit_disclosure,
                live_control_ready=live_control_ready,
                provisional_response_ready=(
                    provisional_response_ready if prepared.construction is None else None
                ),
            )
        return result
    except Exception as exc:
        with suppress(BaseException):
            report_run_failure(
                turn_id=turn.turn_id, run_id=turn.run_id, stage="execution", error=exc
            )
        return SequentialAgentRunExecutionResult(
            state="outcome_unknown",
            reason_code=_UNAVAILABLE,
            job_id=turn.job_id,
            run_id=turn.run_id,
            terminalization=None if result is None else result.terminalization,
        )


def _callbacks(
    resources,
    prepared,
    claim,
    worker,
    *,
    storage,
    history,
    computer_proof,
    memory,
    session_id,
    expected_turn,
    vault,
    presenter_ready,
    delegations,
    model_input_capture=None,
    context_activity=None,
):
    persistence = dict(storage=storage, expected_history=history)
    profile = prepared.profile
    bindings, model_scope = (
        profile.record.document.function_tool_bindings,
        profile.agent.model.authority_scope,
    )
    leaves = tuple(
        FunctionToolLeafScope(authority.schema_id, authority.payload)
        for authority in captured_function_tool_leaf_scopes(profile)
    )
    # Capture the Run's initialization facts in one explicit read phase.
    # Presenter callbacks and execution begin only after native cleanup.
    with storage.read("run.initialize") as phase:
        live = FunctionToolRunCurrentness(
            profile=profile,
            claim=claim,
            computer_proof=computer_proof,
            worker=worker,
            session_id=session_id,
            storage=storage,
            phase=phase,
            expected_history=history,
            memory=memory,
            execution_facts=prepared.execution_facts,
        )
        resources.callback(live.close)
        if live._turn != expected_turn:
            raise RuntimeError(_UNAVAILABLE)
        require_function_tool_initial_input(
            consent=prepared, turn=live._turn, storage=phase.session,
        )
        admission = FunctionToolRunAdmission(
            **persistence,
            binding=claim.binding,
            job_id=claim.job.id,
            run_id=claim.run.id,
            worker_generation=worker.worker_generation_id,
            leaf_scopes=leaves,
            read_initial_boundary=live.read_initial_boundary,
            read_current_boundary=live.read_current_boundary,
            read_settlement_boundary=live.read_settlement_boundary,
            read_result_release_boundary=live.read_result_release_boundary,
            remote_tools=profile.remote_tools,
            execution_facts=live._execution_facts,
        )
        resources.callback(admission.close)
        admission._prompt_observations = storage._prompt_observations
        admission._history_observations = getattr(
            getattr(prepared.conversation_source, "context_owner", None), "prompt_observations", None,
        )
        requirements = admission.derive_requirements(scope=phase.scope, phase=phase)
        deadline = claim.delegation.scope.expires_at
        values = RunToolCustody(
            bindings=bindings,
            run_id=claim.run.id,
            worker_generation=worker.worker_generation_id,
            model_scope=model_scope,
            tool_scopes=admission.agent_use_scopes,
            expires_at=deadline,
            maximum_model_rounds=prepared.model_policy.policy.maximum_model_rounds,
        )
        resources.callback(values.close)
        bound = _BoundFunctionToolModel(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            document=profile.record.document,
            prepared=profile.agent.model,
            admission=admission,
            custody=values,
            identity=_identity(claim, profile, worker),
            session=live,
            **persistence,
            vault=vault,
            artifact_inputs=prepared.artifact_inputs,
            configured_profile=profile,
            conversation_source=prepared.conversation_source,
            context_activity=context_activity,
            model_input_capture=model_input_capture,
            capture_profile={
                "preset_id": profile.record.preset_id,
                "preset_revision": profile.record.revision,
                "session_id": live._turn.conversation_id,
                "turn_id": live._turn.turn_id,
            },
        )
        model = FunctionToolModelMoves(
            connection=None,
            bound=bound,
            deadline=deadline,
            phase=phase,
            model_policy=prepared.model_policy,
        )
        resources.callback(model.close)
        remember_context = None
        if prepared.remote is None:
            turn = prepared.prepare_result.plan.payload["request"]["metadata"][
                "branespace.conversation_turn.v1"
            ]
            principal = live._principal
            if phase.session.conversations.get_private_session(turn["conversation_id"], principal) is None:
                raise RuntimeError(_UNAVAILABLE)
            remember_context = {
                "profile_id": profile.record.preset_id,
                "conversation_id": turn["conversation_id"],
                "principal_scope": principal,
            }
        skills = installed_skills_in_session(profile.home, profile.source_roots, storage=phase.session)
    journal = FunctionToolInvocationJournal(
        **persistence,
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
    local_executor = prepare_typed_tool_executor(
        resources=resources,
        profile=profile,
        journal=journal,
        custody=values,
        vault=vault,
    )
    presenter = _operation_presenter(
        resources=resources,
        prepared=prepared,
        claim=claim,
        admission=admission,
        journal=journal,
        values=values,
        presenter_ready=presenter_ready,
        delegations=delegations,
        remember_context=remember_context,
    )
    callbacks = FunctionToolWorkerCallbacks(
        model_moves=model,
        remote_executor=executor,
        presenter=presenter,
        local_executor=local_executor,
    )
    resources.callback(callbacks.close)

    def admit_disclosure():
        with storage.read("run.initial_disclosure") as phase:
            admission.require_initial_disclosure(phase=phase, scope=phase.scope)
            require_function_tool_initial_input(
                consent=prepared, turn=live._turn, storage=phase.session,
            )
        from branespace.app.services.agents.tools.authority.binding_observation import (
            discard_admission_observations,
        )
        # The request build verifies content again; unchanged connection facts keep their proof.
        discard_admission_observations(admission, changed_domains=frozenset({"history"}))

    return live, callbacks, values, skills, admit_disclosure


def _operation_presenter(
    *, resources, prepared, claim, admission, journal, values, presenter_ready, delegations,
    remember_context,
):
    from functools import partial

    typed_review = (
        partial(typed_tool_review, prepared.profile) if prepared.profile.projections else None
    )
    web = prepared.computer._web_presenter_context_for_operation_approval()
    if prepared.remote is not None:
        from branespace.app.services.governance.remote_channels.tool_presenter import (
            FunctionToolRemoteOperationPresenter,
        )

        if (
            web is not None
            or presenter_ready is not None
            or "function_tool_delegations" in prepared.prepare_result.plan.payload
        ):
            raise RuntimeError(_UNAVAILABLE)
        remote = prepared.remote.presenter
        if remote is None or remote.run_id != claim.run.id:
            raise RuntimeError(_UNAVAILABLE)
        approval = FunctionToolOperationApprovals(
            admission=admission,
            journal=journal,
            custody=values,
            presenters=None,
            presenter_session_id=None,
            _remote_presenter=remote,
            read_typed_review=typed_review,
        )
        resources.callback(approval.close)
        presenter = FunctionToolRemoteOperationPresenter(approvals=approval)
        resources.callback(presenter.close)
        return presenter
    if web is None:
        if presenter_ready is not None:
            raise RuntimeError(_UNAVAILABLE)
        approval = FunctionToolOperationApprovals.for_controlling_terminal(
            admission=admission,
            journal=journal,
            custody=values,
            read_typed_review=typed_review,
            delegations=delegations,
            remember_context=remember_context,
        )
        resources.callback(approval.close)
        presenter = FunctionToolCliOperationPresenter(approvals=approval)
        resources.callback(presenter.close)
        return presenter
    if not callable(presenter_ready):
        raise RuntimeError(_UNAVAILABLE)
    deadline = claim.delegation.scope.expires_at
    parent = web.registry.resolve_active_successor(
        preliminary=True,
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
        read_typed_review=typed_review,
        delegations=delegations,
        remember_context=remember_context,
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


def _semantic(
    prepared, claim, computer_plan, request, custody, session_id, *, acquisition_available=False
):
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
                "memory_mode": claim.binding.payload["memory_mode"],
                "maximum_model_rounds": prepared.model_policy.policy.maximum_model_rounds,
                "plugin_settings": prepared.profile.worker_settings.payload,
                "image_generation_available": prepared.profile.image_generation is not None,
                "web_search_available": prepared.profile.web_search is not None,
                **(
                    {"computer_artifact_acquisition_available": True}
                    if acquisition_available
                    else {}
                ),
                "tool_definitions": definitions,
                "tool_binding_set_digest": bindings.digest,
                "tool_definition_set_digest": tool_definition_set_digest(
                    bindings.digest, definitions
                ),
            }
        ),
    )


def _terminalizer(live):
    def fence(phase):
        session = phase.session
        return SequentialAgentRunTerminalIntegrityFence(
            transactions=session,
            events=session.events,
            relations=session.relations,
            computer_operations=session.sequential_computer_operations,
            computer_approvals=session.sequential_computer_approvals,
            currentness=live,
            storage_phase=phase,
        )

    return SequentialAgentRunTerminalizer(storage=live._storage, fence_for_phase=fence)


def _execute(
    worker,
    host,
    semantic,
    callbacks,
    terminalizer,
    claim,
    live,
    *,
    before_disclosure,
    live_control_ready,
    provisional_response_ready=None,
):
    provider_result, failure = None, None
    cancellation, terminal = None, None
    host.mark_worker_execution_started()
    with ExitStack() as returning:
        returning.callback(host.mark_worker_execution_returned)
        try:
            if live_control_ready is not None:
                live_control_ready(
                    _mint_sequential_agent_live_cancellation_control(
                        app_home=live._profile.home,
                        host_session=host,
                        currentness=live,
                        delegation=claim.delegation,
                    )
                )
            provider_result = worker.execute(
                semantic_input=semantic, host_callbacks=host, before_disclosure=before_disclosure,
            )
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
            failure = {
                "binding_or_authority_changed": "binding_or_authority_changed",
                "model_callback_failed": "model_inference_failed",
                "memory_recall_failed": "memory_recall_failed",
            }.get(host.failure_kind, "worker_failed")
        finally:
            try:
                worker.close()
            except AgentRunSequentialWorkerUnavailableError:
                worker.terminate()
                failure = failure or "worker_failed"
            # Cancellation may have reaped this child before close() acquired it.
            # Its known termination cannot serve as proof of a clean exit.
            if failure is None and worker.clean_termination_evidence is None:
                failure = "worker_failed"
            host.freeze_callbacks()
        # A process-local attempt can still be rejected. The terminal writer
        # owns the durable cancellation decision and the delegation CAS.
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
            expected_delegation_revision=None,
            lifecycle_owner=host,
            worker=proof,
            recorded_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        terminal = (
            terminalizer.terminalize_success(**values, provider_result=provider_result)
            if failure is None
            else terminalizer.terminalize_failure(**values, reason_code=failure)
        )
        if terminal is None or terminal.state not in {"succeeded", "failed", "cancelled"}:
            if host.cancellation_requested():
                cancellation = _compose_sequential_agent_run_cancellation(
                    storage=live._selected.storage, currentness=live, terminalizer=terminalizer
                )
            elif terminal is not None and terminal.reason_code == "cancellation_requested":
                cancellation = _begin_requested_cancellation(host, claim, live, terminalizer)
    if cancellation is not None:
        result = _finish_requested_cancellation(host, claim, cancellation)
        if result is not None:
            return result
        if terminal is not None and terminal.reason_code == "cancellation_requested":
            cancellation = _begin_requested_cancellation(
                host, claim, live, terminalizer, after_worker_return=True,
            )
            result = _finish_requested_cancellation(host, claim, cancellation)
            if result is not None:
                return result
    if terminal is None:
        raise RuntimeError(_UNAVAILABLE)
    # A concurrent cancellation can reserve while completion owns the writer.
    # Drain its handoff after closing admission. An acknowledged terminal CAS
    # proves a later attempt cannot revoke this Run. That attempt's uncertain
    # classification does not erase our terminal receipt. Revocation custody or
    # an unacknowledged terminal still requires the cancellation outcome.
    try:
        continuation = (
            _claim_cancellation_continuation(host, claim) if host.cancellation_requested() else None
        )
    except SequentialAgentWorkerHostSessionUnavailable:
        if terminal.state not in {"succeeded", "failed", "cancelled"}:
            raise
        # This owner already holds the acknowledged terminal. Close only the
        # failed handoff, whose exact state guard rejects every other failure.
        host.finish_execution_ownership_after_failed_handoff()
        continuation = None
    if continuation is not None and (
        continuation.custody is not None or terminal.state not in {"succeeded", "failed", "cancelled"}
    ):
        return SequentialAgentRunExecutionResult(
            state="outcome_unknown", reason_code="function_tool_cancellation_unknown",
            job_id=claim.job.id, run_id=claim.run.id, terminalization=terminal,
        )
    if terminal.state == "succeeded" and provisional_response_ready is not None:
        # A transient observer cannot alter known Run truth or skip Memory.
        with suppress(BaseException):
            provisional_response_ready(terminal.response)
    return _terminal_result(terminal, claim, native=host._native)


def _begin_requested_cancellation(host, claim, live, terminalizer, *, after_worker_return=False):
    # The reaped worker has no remaining callbacks. External attempts close at
    # return; only its original owner can finish the observed durable request.
    reservation = (host._reserve_terminal_cancellation_attempt() if after_worker_return
                   else host.reserve_cancellation_attempt())
    if reservation is None:
        if host.cancellation_requested():
            return _compose_sequential_agent_run_cancellation(
                storage=live._selected.storage, currentness=live, terminalizer=terminalizer
            )
        raise RuntimeError(_UNAVAILABLE)
    cancellation = None
    try:
        cancellation = _compose_sequential_agent_run_cancellation(
            storage=live._selected.storage, currentness=live, terminalizer=terminalizer
        )
        with live._storage.read("run.cancellation.delegation") as phase:
            delegation = phase.session.sequential_delegations.get(claim.delegation.delegation_id)
        timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        result = cancellation.begin_cancellation(
            job_id=claim.job.id,
            run_id=claim.run.id,
            delegation_id=claim.delegation.delegation_id,
            expected_delegation_revision=delegation.revision,
            owner=host,
            reason_code=None,
            revoked_at=timestamp,
            closed_at=timestamp,
        )
    except Exception:
        result = SequentialCancellationResult(
            state="outcome_unknown", reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON
        )
    host.publish_cancellation_result(reservation, result)
    return cancellation


def _claim_cancellation_continuation(host, claim):
    remaining = (
        datetime.fromisoformat(claim.delegation.scope.expires_at) - datetime.now(UTC)
    ).total_seconds()
    return host.claim_cancellation_continuation(
        timeout_seconds=max(0.0, min(host._cancellation_handoff_max_seconds, remaining))
    )


def _finish_requested_cancellation(host, claim, cancellation):
    continuation = _claim_cancellation_continuation(host, claim)
    if continuation is None:
        return None  # The settled attempt proved no effect and released its reservation.
    result = continuation.result
    if continuation.custody is not None:
        result = cancellation.finish_cancellation(continuation.custody)
    terminal = None if result is None else result.terminalization
    if result is not None and result.state == "cancelled" and terminal is not None:
        return _terminal_result(terminal, claim, native=host._native)
    return SequentialAgentRunExecutionResult(
        state="outcome_unknown",
        reason_code="function_tool_cancellation_unknown",
        job_id=claim.job.id,
        run_id=claim.run.id,
        terminalization=terminal,
    )


def _terminal_result(terminal, claim, *, native=None):
    if terminal.state in {"succeeded", "failed", "cancelled"}:
        return _known_terminal_result(
            claim=claim,
            terminal=terminal,
            observation=None if native is None else native.observation,
            image_drafts=None if native is None else native.image_drafts,
        )
    return SequentialAgentRunExecutionResult(
        state=terminal.state,
        reason_code=terminal.reason_code,
        job_id=claim.job.id,
        run_id=claim.run.id,
        terminalization=terminal,
    )


def _retire_host(host, worker):
    try:
        worker.terminate()
    finally:
        host.freeze_callbacks()
        if host._execution_state().execution_phase == "returned":
            host.finish_execution_ownership()
