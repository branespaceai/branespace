"""Compose optional snapshot acquisition only for an exact local Web Run."""

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.artifact_callback import (
    ComputerArtifactAcquisitionCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.artifact_source import (
    ComputerArtifactSourceUnavailable,
    PreparedComputerArtifactSource,
)
from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalOwner,
)
from branespace.app.services.agents.tools.artifact_approvals.presenter import (
    ComputerArtifactApprovalPresenter,
)
from branespace.app.services.agents.tools.execution.artifact_custody import (
    RunArtifactCustody,
    RunArtifactCustodyIdentity,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)


def compose_computer_artifact_acquisition(
    *, resources, native, prepared, claim, live, callbacks, process_gates, presenter_ready
):
    """No old profile, remote route, or absent provider inherits this optional role."""
    if (
        native is None
        or process_gates is None
        or not callable(presenter_ready)
        or live._binding.payload["execution_profile"]
        not in {
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        }
        or prepared.remote is not None
    ):
        return False
    tool_owner = callbacks._presenter._owner
    if tool_owner._presenters is None:
        return False
    from branespace.app.services.agents.sessions.lifecycle.completion import (
        _selected_artifact_authority,
    )

    try:
        source = PreparedComputerArtifactSource(
            resource=live._computer._run_resource, process_gates=process_gates
        )
    except ComputerArtifactSourceUnavailable:
        return False
    model = callbacks._model
    identity = model._bound.identity
    selected = live._selected
    persistence = dict(storage=selected.storage, expected_history=selected.history)

    def require_current(scope, *, phase):
        # Includes the canonical turn/Run association and exact live worker.
        live.read_current_boundary(scope, (), phase=phase)
        model._bound.require_current(phase)

    from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
        SequentialWebComputerOperationApprovalPresenter,
    )

    computer = native._computer
    folder_presenter = None
    if (
        source.confined_posix_folder_reads
        and computer is not None
        and type(computer.approval_presenter) is SequentialWebComputerOperationApprovalPresenter
        and any(
            predicate["executable"] == "/usr/bin/env"
            and predicate["approval_requirement"] == "per_operation"
            for predicate in computer.callback._identity.computer_plan.payload[
                "approved_predicates"
            ]
        )
    ):
        folder_presenter = computer.approval_presenter
        folder_presenter.bind_folder_source(source.binding_digest)
    approvals = ComputerArtifactApprovalOwner(
        **persistence,
        job_id=claim.job.id,
        run_id=claim.run.id,
        worker_generation=identity.worker_generation_id,
        challenge_id=prepared.prepare_result.plan.payload["challenge_id"],
        host_generation_id=source.projection["host_generation_id"],
        presenters=tool_owner._presenters,
        presenter_session_id=tool_owner._presenter_id,
        require_current=require_current,
        source_binding_digest=source.binding_digest,
        folder_presenter=folder_presenter,
        computer_label=(
            f"{source.projection['computer_provider_id']} · "
            f"{source.projection['resource_reference']}"
        ),
        destination_model={
            "provider_plugin_id": identity.model_provider_plugin_id,
            "provider_id": identity.model_provider_id,
            "model_id": identity.model_id,
            "authority_scope_schema_id": model._bound.admission.model_scope.schema_id,
            "authority_scope_digest": model._bound.admission.model_scope.digest,
        },
    )
    resources.callback(approvals.close)
    presenter = ComputerArtifactApprovalPresenter(owner=approvals)
    resources.callback(presenter.close)
    callback = ComputerArtifactAcquisitionCallback(
        source=source, approvals=approvals, model=model, live=live, lifecycle=native._lifecycle
    )
    custody = RunArtifactCustody(
        home=prepared.profile.home,
        **persistence,
        identity=RunArtifactCustodyIdentity(
            turn_id=live._turn.turn_id,
            job_id=identity.job_id,
            run_id=identity.run_id,
            worker_generation_id=identity.worker_generation_id,
            binding_digest=identity.binding_digest,
            model_scope_schema_id=model._bound.admission.model_scope.schema_id,
            model_scope_digest=model._bound.admission.model_scope.digest,
            actor_id=identity.agent_provider_plugin_id,
        ),
        initial_artifacts=model._bound.artifacts,
        require_current=require_current,
        require_acquisition=callback.require_acquisition,
        require_disclosure=approvals.require_disclosure,
        require_artifact_authority=lambda phase: _selected_artifact_authority(
            phase.session, live._turn.conversation_id
        ),
    )
    resources.callback(custody.close)
    callback.custody = custody
    model._bound.bind_artifact_custody(custody)
    native._artifact_acquisition = callback
    presenter_ready(presenter=presenter)
    return True
