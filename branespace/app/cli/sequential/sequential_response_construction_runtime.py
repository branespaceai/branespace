"""Selected ADR-125 local-CLI runtime terminalization and composition."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any

from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
)
from branespace.app.cli.sequential.sequential_response_construction_sink import (
    LocalCliSequentialResponseConstructionCompletion,
    LocalCliSequentialResponseConstructionCompletionState,
    _withhold_local_cli_sequential_response_construction_before_source,
)
from branespace.app.cli.sequential.sequential_response_construction_terminal import (
    _canonical_source_roots,
    _complete_construction_output,
    _emit_projected_result,
    _memory_selectors,
    _require_selection,
    _validated_prepare_request,
)
from branespace.app.cli.storage.lifetime import runtime_storage_arguments
from branespace.app.services.agents.runs.sequential.inspection.events import (
    SelectedSequentialEventReader,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareRequest,
)

_INPUT_UNAVAILABLE = "selected v2 local CLI invocation input is unavailable."


def invoke_local_cli_sequential_response_construction(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    prepare_request_for_resource: Callable[[str], SequentialRunPrepareRequest],
    selection: AgentRunSequentialResponseConstructionSelection,
    output_stream: object,
    diagnostic_stream: object,
    selected_storage=None,
) -> int:
    """Run one explicitly selected response-construction v2 CLI invocation."""

    from branespace.app.cli.commands.agentic.computer_executions import (
        _resource_record_payloads,
        _select_current_generation_resource,
    )
    from branespace.app.cli.sequential.sequential_agent_run_runtime import (
        _SequentialRunLiveSigintControl,
    )
    from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
        SequentialRunResponseConstructionInitialChallengePreparationState,
        SequentialRunResponseConstructionInitialChallengeState,
        _open_approved_sequential_response_construction_initial_challenge,
        _prepare_local_cli_sequential_run_response_construction_initial_challenge,
        _present_and_approve_local_cli_sequential_response_construction_run,
    )
    from branespace.app.services.agents.runs.sequential.construction.local_cli.publication.initialization import (
        _claim_initialized_local_cli_sequential_response_construction_production_execution,
    )
    from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
        _open_local_cli_sequential_response_construction_runtime_fence,
        _require_local_cli_sequential_response_construction_process_gates,
        _require_local_cli_sequential_response_construction_runtime_scope,
    )
    from branespace.app.services.agents.runs.sequential.construction.preparation.attempt import (
        _SequentialResponseConstructionPreparationAttemptOwner,
    )
    from branespace.app.services.agents.runs.sequential.construction.preparation.preparation import (
        SequentialRunResponseConstructionPreparationState,
        _prepare_sequential_run_response_construction,
    )
    from branespace.app.services.agents.runs.sequential.construction.production.execution import (
        _execute_local_cli_sequential_response_construction_production_owner,
        _open_local_cli_sequential_response_construction_production_execution_owner,
    )
    from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
        SequentialResponseConstructionSessionInitializationHandoff,
        _settle_sequential_response_construction_session_cleanup,
    )
    from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
        _initialize_approved_sequential_response_construction_agent_session,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _open_sequential_agent_foreground_execution_owner,
        create_sequential_agent_run_live_cancellation,
    )
    from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
        _LOCAL_CLI_SURFACE,
    )
    from branespace.app.services.computer_executions.custody.gates import (
        ComputerExecutionProcessGates,
    )
    from branespace.app.services.computer_executions.direct.queries import (
        list_mounted_computer_resources,
    )
    from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
    from branespace.bootstrap.adapters.secrets.registry import (
        default_secret_vault_registry,
    )
    from branespace.bootstrap.home.paths import resolve_home
    from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
        AgentRunSequentialResponseConstructionCommandResultState,
    )

    if not callable(prepare_request_for_resource):
        raise TypeError(_INPUT_UNAVAILABLE)
    exact_selection = _require_selection(selection)
    source_roots = _canonical_source_roots(plugin_source_roots)
    output = LocalCliSequentialResponseConstructionOutput(output_stream)
    app_home = resolve_home(home)

    mounted_runtime = load_and_mount_plugin_runtime(
        home=app_home,
        plugin_source_roots=source_roots,
        **runtime_storage_arguments(selected_storage),
    )
    try:
        process_gates = ComputerExecutionProcessGates()
        fence = _open_local_cli_sequential_response_construction_runtime_fence()
        binding = fence._bind(
            mounted_runtime=mounted_runtime,
            process_gates=process_gates,
        )
        production_owner = (
            _open_local_cli_sequential_response_construction_production_execution_owner()
        )
        result_destination = production_owner._preproduction_result_destination()
        production_owner._bind_local_cli_runtime_fence(binding=binding)
        destination_binding = production_owner._runtime_fence_destination_binding()
        fence_scope = _require_local_cli_sequential_response_construction_runtime_scope(
            binding,
            destination_binding=destination_binding,
            mounted_runtime=mounted_runtime,
            process_gates=process_gates,
        )
        exact_gates = _require_local_cli_sequential_response_construction_process_gates(
            binding,
            destination_binding=destination_binding,
        )
    except BaseException as error:
        # The runtime has not started and the production fence cannot take custody yet.
        try:
            asyncio.run(mounted_runtime.stop())
        except BaseException:
            error.add_note("Runtime cleanup could not be confirmed.")
        raise

    runtime_scope = None
    control = None
    control_started = False
    foreground = None
    production_invoked = False
    try:
        try:
            asyncio.run(mounted_runtime.start())
            runtime_scope = mounted_runtime.open_operation_scope()
            provider = runtime_storage_provider(app_home, mounted_runtime.loading_result)
            history = mounted_runtime.loading_result._publication_metadata.history
            records = list_mounted_computer_resources(
                home=app_home,
                catalog=mounted_runtime.computer_resources,
                storage_provider=provider,
            )
            selected_index = _select_current_generation_resource(
                records=records,
                record_payloads=_resource_record_payloads(records),
            )
            resource_reference = records[selected_index].descriptor.resource_reference
            request = _validated_prepare_request(
                prepare_request_for_resource,
                resource_reference=resource_reference,
            )
        except BaseException:
            return _finish_preproduction_result(
                state=AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )

        attempt = _SequentialResponseConstructionPreparationAttemptOwner()
        payload = request.payload
        try:
            preparation = _prepare_sequential_run_response_construction(
                attempt=attempt,
                surface=_LOCAL_CLI_SURFACE,
                selection=exact_selection,
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                runtime_scope=runtime_scope,
                vault=default_secret_vault_registry(),
                agent_provider_id=payload["agent_provider_id"],
                model_provider_id=payload["model_provider_id"],
                model_id=payload["model_id"],
                memory_selectors=_memory_selectors(request),
                resource_reference=payload["resource_reference"],
                computer_cwd=payload["computer_cwd"],
                computer_predicates=payload["computer_predicates"],
                computer_allowance=payload["computer_allowance"],
                delegation_lifetime_seconds=payload["delegation_lifetime_seconds"],
                request_payload=payload["request"],
            )
        except BaseException:
            _retry_none(attempt.settle_cleanup)
            return _finish_preproduction_result(
                state=AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
        if preparation.state is not SequentialRunResponseConstructionPreparationState.PREPARED:
            _retry_none(attempt.settle_cleanup)
            state = (
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
                if preparation.state
                is SequentialRunResponseConstructionPreparationState.CLEANUP_REQUIRED
                else AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
            )
            return _finish_preproduction_result(
                state=state,
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )

        prepared_composition = _retry_value(attempt.claim_prepared)
        registration = _retry_value(
            prepared_composition._claim_for_initial_challenge,
            surface=_LOCAL_CLI_SURFACE,
        )
        try:
            initial = _prepare_local_cli_sequential_run_response_construction_initial_challenge(
                registration_custody=registration,
            )
        except BaseException:
            _retry_none(registration.revoke_before_registered)
            _retry_none(attempt.settle_cleanup)
            return _finish_preproduction_result(
                state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
        if (
            initial.state
            is not SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
        ):
            if (
                initial.state
                is SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
            ):
                _retry_none(initial.cleanup_custody.revoke_before_registered)
            _retry_none(attempt.settle_cleanup)
            unknown = initial.state in {
                SequentialRunResponseConstructionInitialChallengePreparationState.OUTCOME_UNKNOWN,
                SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED,
            }
            return _finish_preproduction_result(
                state=(
                    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
                    if unknown
                    else AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
                ),
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
        _retry_none(
            attempt.acknowledge_registration,
            prepared=prepared_composition,
            registration=registration,
        )
        prepared = initial.prepared
        approved_destination = _open_approved_sequential_response_construction_initial_challenge()

        cancellation_slot = None
        try:
            control = _SequentialRunLiveSigintControl()
            control_started = True
            control.start()
            live_cancellation = create_sequential_agent_run_live_cancellation()
            cancellation_slot = live_cancellation._claim_for_invocation()
            foreground = _open_sequential_agent_foreground_execution_owner(
                cancellation_slot=cancellation_slot,
            )
        except BaseException:
            if foreground is not None:
                _retry_none(foreground._close_before_response_construction_run)
            elif cancellation_slot is not None:
                _retry_none(cancellation_slot._close_from_owner)
            if control_started:
                _settle_control(control)
                control_started = False
            _retry_none(prepared._complete_approval_abandon, approved_destination)
            return _finish_preproduction_result(
                state=AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
        try:
            presentation = _present_and_approve_local_cli_sequential_response_construction_run(
                prepared,
                approved_destination=approved_destination,
            )
        except BaseException:
            _retry_none(prepared._complete_approval_abandon, approved_destination)
            _settle_prelaunch(foreground=foreground, control=control)
            control_started = False
            return _finish_preproduction_result(
                state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
        if (
            presentation.state
            is not SequentialRunResponseConstructionInitialChallengeState.APPROVED
        ):
            _retry_none(prepared._complete_approval_abandon, approved_destination)
            control_failed = _settle_prelaunch(foreground=foreground, control=control)
            control_started = False
            if (
                presentation.state
                is SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED
            ):
                state = AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED
            elif (
                presentation.state
                is SequentialRunResponseConstructionInitialChallengeState.CHALLENGE_EXPIRED
            ):
                state = AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED
            elif (
                presentation.state
                is SequentialRunResponseConstructionInitialChallengeState.OUTCOME_UNKNOWN
            ):
                state = AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
            else:
                state = AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
            return _finish_preproduction_result(
                state=state,
                challenge=presentation.challenge,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )

        try:
            event_reader = SelectedSequentialEventReader(
                storage_provider=provider, expected_history=history
            )
            control.bind_live_cancellation(live_cancellation)
        except BaseException:
            _retry_none(prepared._complete_approval_abandon, approved_destination)
            _settle_prelaunch(foreground=foreground, control=control)
            control_started = False
            return _finish_preproduction_result(
                state=AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                challenge=None,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )

        handoff = SequentialResponseConstructionSessionInitializationHandoff()
        initialized = _retry_value(
            _initialize_approved_sequential_response_construction_agent_session,
            approved=approved_destination,
            handoff=handoff,
        )
        while initialized.state == "outcome_unknown":
            initialized = _retry_value(
                _initialize_approved_sequential_response_construction_agent_session,
                approved=approved_destination,
                handoff=handoff,
            )
        if initialized.state == "cleanup_required":
            cleanup = _retry_value(handoff.claim_cleanup_required)
            _retry_none(handoff.acknowledge_cleanup_required, cleanup)
            _retry_true(
                _settle_sequential_response_construction_session_cleanup,
                cleanup,
            )
            projection = _retry_value(handoff.claim_cleanup_terminal_projection)
            _settle_prelaunch(foreground=foreground, control=control)
            control_started = False
            _retire_preproduction(
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
            exit_code = _emit_projected_result(
                result=projection,
                output=output,
                diagnostic_stream=diagnostic_stream,
            )
            _retry_none(handoff.acknowledge_cleanup_terminal_projection, projection)
            return exit_code
        if initialized.state != "initialized":
            if initialized.state == "unavailable":
                _retry_true(handoff.settle_pre_lifecycle_abandon)
                state = AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
                challenge = None
            elif initialized.state == "invalidated":
                state = AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED
                challenge = initialized.invalidated_challenge
            else:
                raise RuntimeError(_INPUT_UNAVAILABLE)
            _settle_prelaunch(foreground=foreground, control=control)
            control_started = False
            return _finish_preproduction_result(
                state=state,
                challenge=challenge,
                output=output,
                diagnostic_stream=diagnostic_stream,
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )

        _retry_none(
            _claim_initialized_local_cli_sequential_response_construction_production_execution,
            initialized,
            handoff=handoff,
            destination=production_owner,
        )
        production_invoked = True
        with suppress(BaseException):
            _execute_local_cli_sequential_response_construction_production_owner(
                owner=production_owner,
                foreground=foreground,
                computer_process_gates=exact_gates,
                event_reader=event_reader,
            )
        control_failed = _settle_control(control)
        control_started = False
        terminal_state = _retry_value(production_owner._terminal_publication_state)
        if terminal_state == "cleanup_required":
            evidence = _settle_runtime_fence(
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
            _retry_none(
                production_owner._settle_cleanup_after_local_cli_runtime_fence,
                evidence=evidence,
            )
        elif terminal_state != "result_ready":
            raise RuntimeError(_INPUT_UNAVAILABLE)
        result = _retry_value(production_owner._claim_terminal_result)
        receipt = _retry_value(production_owner._claim_runtime_fence_result_retained_receipt)
        if result.state == "construction_ready":
            if control_failed:
                completion = _withhold_local_cli_sequential_response_construction_before_source(
                    operation=result.operation,
                    output=output,
                )
            else:
                try:
                    from branespace.app.cli.sequential.sequential_response_construction_sink import (
                        _execute_local_cli_sequential_response_construction,
                    )

                    completion = _execute_local_cli_sequential_response_construction(
                        operation=result.operation,
                        output=output,
                    )
                except BaseException:
                    completion = LocalCliSequentialResponseConstructionCompletion(
                        LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
                    )
            exit_code = _complete_construction_output(
                completion,
                diagnostic_stream=diagnostic_stream,
            )
        elif result.state == "projected":
            exit_code = _emit_projected_result(
                result=result.command_result,
                output=output,
                diagnostic_stream=diagnostic_stream,
            )
        else:
            raise RuntimeError(_INPUT_UNAVAILABLE)
        if terminal_state == "result_ready":
            evidence = _settle_runtime_fence(
                fence=fence,
                binding=binding,
                destination_binding=destination_binding,
                mounted_runtime=mounted_runtime,
                fence_scope=fence_scope,
                process_gates=exact_gates,
            )
        _retry_none(
            fence._acknowledge_fenced_evidence,
            binding=binding,
            destination_binding=destination_binding,
            evidence=evidence,
            result_retained_receipt=receipt,
        )
        _retry_none(production_owner._acknowledge_terminal_result, result)
        return exit_code
    finally:
        if control_started and control is not None:
            if not production_invoked and foreground is not None:
                _retry_none(foreground._close_before_response_construction_run)
            _settle_control(control)


def _finish_preproduction_result(
    *,
    state: object,
    challenge: object,
    output: LocalCliSequentialResponseConstructionOutput,
    diagnostic_stream: object,
    fence: object,
    binding: object,
    destination_binding: object,
    result_destination: object,
    mounted_runtime: object,
    fence_scope: object,
    process_gates: object,
) -> int:
    from branespace.app.services.agents.runs.sequential.construction.production.command_projection import (
        project_sequential_response_construction_pre_lifecycle_result,
    )

    _retire_preproduction(
        fence=fence,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
        mounted_runtime=mounted_runtime,
        fence_scope=fence_scope,
        process_gates=process_gates,
    )
    result = project_sequential_response_construction_pre_lifecycle_result(
        state=state,
        challenge=challenge,
    )
    return _emit_projected_result(
        result=result,
        output=output,
        diagnostic_stream=diagnostic_stream,
    )


def _retire_preproduction(
    *,
    fence: object,
    binding: object,
    destination_binding: object,
    result_destination: object,
    mounted_runtime: object,
    fence_scope: object,
    process_gates: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
        prelaunch_abandonment as preproduction_abandonment,
    )

    _retry_true(
        preproduction_abandonment._abandon_local_cli_sequential_response_construction_preproduction,
        fence,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
        mounted_runtime=mounted_runtime,
        runtime_scope=fence_scope,
        process_gates=process_gates,
    )
    evidence = _retry_value(
        preproduction_abandonment._claim_local_cli_sequential_response_construction_preproduction_abandonment,
        fence,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
    )
    _retry_none(
        preproduction_abandonment._acknowledge_local_cli_sequential_response_construction_preproduction_abandonment,
        fence,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
        evidence=evidence,
    )


def _settle_runtime_fence(
    *,
    fence: object,
    binding: object,
    destination_binding: object,
    mounted_runtime: object,
    fence_scope: object,
    process_gates: object,
) -> object:
    _retry_true(
        fence._settle,
        binding=binding,
        destination_binding=destination_binding,
        mounted_runtime=mounted_runtime,
        runtime_scope=fence_scope,
        process_gates=process_gates,
    )
    return _retry_value(
        fence._claim_fenced_evidence,
        binding=binding,
        destination_binding=destination_binding,
    )


def _settle_prelaunch(*, foreground: object, control: object) -> bool:
    _retry_none(foreground._close_before_response_construction_run)
    return _settle_control(control)


def _settle_control(control: object) -> bool:
    while True:
        try:
            failed = control.settle()
        except BaseException:
            continue
        if type(failed) is not bool:
            return True
        return failed


def _retry_none(function: Callable[..., Any], *arguments: object, **keywords: object) -> None:
    while True:
        try:
            function(*arguments, **keywords)
            return
        except BaseException:
            continue


def _retry_true(function: Callable[..., Any], *arguments: object, **keywords: object) -> None:
    while True:
        try:
            result = function(*arguments, **keywords)
        except BaseException:
            continue
        if result is True:
            return


def _retry_value(function: Callable[..., Any], *arguments: object, **keywords: object) -> Any:
    while True:
        try:
            return function(*arguments, **keywords)
        except BaseException:
            continue


__all__: tuple[str, ...] = ()
