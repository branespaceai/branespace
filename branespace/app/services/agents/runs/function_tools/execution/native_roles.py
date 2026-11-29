"""Retain the existing native-tool callbacks inside a serial function-tool Run."""

from contextlib import suppress
from dataclasses import dataclass

from branespace.app.runtime.agent_worker.host_protocol import _HostCallbackStopped
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.folder_listing import (
    guarded_listing_request,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.artifact_callback import (
    ComputerArtifactAcquisitionCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.artifact_source import (
    ComputerArtifactSourceUnavailable,
    PreparedComputerArtifactSource,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackApprovalCancelled,
    SequentialComputerCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialImageGenerationCallback,
    SequentialNativeToolCallbackIdentity,
    SequentialWebSearchCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialImageDraftCustody,
    SequentialNativeToolEffectCustody,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.computer import (
    _compose_sequential_computer_callback,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_values import (
    _image_generation_request,
    _image_generation_result,
    _web_search_request,
    _web_search_result,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SequentialMemoryRecallFailed,
)
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalCancelled,
    ComputerArtifactApprovalOwner,
)
from branespace.app.services.agents.tools.artifact_approvals.presenter import (
    ComputerArtifactApprovalPresenter,
)
from branespace.app.services.agents.tools.execution.artifact_custody import (
    RunArtifactCustody,
    RunArtifactCustodyIdentity,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

from .lifecycle import (
    FunctionToolSessionUnavailable,
    acknowledged_function_tool_lifecycle_records,
    read_function_tool_lifecycle_records,
)


@dataclass(frozen=True, slots=True)
class _ComputerCompositionInputs:
    session: object
    currentness: object
    worker: object
    computer_plan: object
    computer_process_gates: ComputerExecutionProcessGates


@dataclass(frozen=True, slots=True)
class _MemoryCompositionInputs:
    session: object
    currentness: object
    worker: object
    original_input: tuple[str, ...]
    memory_recall_owner: object
    memory_recall_revalidate: object
    memory_observe_owner: object


class FunctionToolNativeRoles:
    def __init__(self, *, callbacks, currentness, output_workspace=None):
        self._callbacks, self._currentness = callbacks, currentness
        self._closed = False
        self._computer = None
        self._artifact_acquisition = None
        self.memory_callback = self.observation = None
        model, profile = callbacks._model, currentness._profile
        self._lifecycle = SequentialAgentMoveLifecycleOwner(
            job=currentness._job,
            run=currentness._run,
            actor_id=currentness._binding.payload["agent_provider_plugin_id"],
            storage=model._storage,
            session=currentness,
            read_acknowledged_prefix=self._read_prefix,
            read_parent_prefix=self._read_prefix,
        )
        self.image_drafts = (
            None
            if profile.image_generation is None
            else SequentialImageDraftCustody(
                output_workspace=output_workspace,
                workspace_required=output_workspace is not None,
            )
        )
        self._roles = {}
        identity = model._bound.identity
        for role, callback_type in (
            (SequentialMoveRole.IMAGE_GENERATION, SequentialImageGenerationCallback),
            (SequentialMoveRole.WEB_SEARCH, SequentialWebSearchCallback),
        ):
            prepared = getattr(profile, role.value)
            if prepared is None:
                continue
            self._roles[role] = callback_type(
                identity=SequentialNativeToolCallbackIdentity(
                    **{
                        key: getattr(identity, key)
                        for key in (
                            "invocation_id",
                            "job_id",
                            "run_id",
                            "agent_provider_id",
                            "agent_provider_plugin_id",
                            "binding_digest",
                            "authority_scope_schema_id",
                            "authority_scope_digest",
                            "delegation_id",
                            "delegation_scope_digest",
                            "delegation_revision_at_admission",
                            "worker_generation_id",
                            "execution_profile",
                        )
                    },
                    command_origin=identity.initiator["command_origin"],
                    role=role,
                ),
                session=currentness,
                storage=model._storage,
                ledger_for_phase=model._ledger,
                lifecycle=self._lifecycle,
                custody=SequentialNativeToolEffectCustody(
                    app_home=profile.home,
                    plugin_source_roots=profile.source_roots,
                    mounted_runtime=profile.mounted_runtime,
                    prepared=prepared,
                    vault=model._bound.vault,
                    image_drafts=self.image_drafts
                    if role is SequentialMoveRole.IMAGE_GENERATION
                    else None,
                    remote=currentness._computer._run_resource._remote_presenter_context_for_operation_approval(),
                ),
            )

    def compose_memory(self, *, original_input):
        from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
            _memory_callback,
            _now,
            _observation,
        )

        live, model = self._currentness, self._callbacks._model
        memory = live._memory
        if self._closed or self.memory_callback is not None or memory is None:
            raise RuntimeError("function_tool_memory_composition_unavailable")
        inputs = _MemoryCompositionInputs(
            live._claim,
            live,
            live._worker,
            original_input,
            memory.recall_owner,
            memory.recall_revalidate,
            memory.observe_owner,
        )
        values = dict(
            prepared=inputs,
            metadata={"invocation_id": model._bound.identity.invocation_id},
            storage=model._storage,
        )
        self.memory_callback = _memory_callback(**values, lifecycle=self._lifecycle)
        self.observation = _observation(
            **values,
            clock=_now,
            expected_history=live._selected.history,
        )

    def invoke_memory(self, *, operation_ordinal, payload):
        if self._closed or self.memory_callback is None or payload:
            raise RuntimeError("function_tool_memory_unavailable")
        self._callbacks.require_retained_role()
        self._callbacks._begin(operation_ordinal)
        try:
            return self.memory_callback.recall()
        except SequentialMoveOutcomeUnknown as exc:
            self._callbacks._record_uncertainty(exc)
            raise
        except SequentialMemoryRecallFailed as exc:
            self._callbacks._failure_kind = "memory_recall_failed"
            with suppress(BaseException):
                identity = self._callbacks._model._bound.identity
                report_run_failure(
                    run_id=identity.run_id,
                    invocation_id=identity.invocation_id,
                    stage="memory_recall",
                    memory_failure_reason=exc.reason,
                    error=exc,
                )
            raise
        finally:
            self._callbacks._busy = False

    def compose_computer(self, *, computer_plan, process_gates, presenter_factory):
        if (
            self._closed
            or self._computer is not None
            or type(process_gates) is not ComputerExecutionProcessGates
        ):
            raise RuntimeError("function_tool_computer_composition_unavailable")
        model, live = self._callbacks._model, self._currentness
        storage = live._selected.storage
        self._computer = _compose_sequential_computer_callback(
            prepared=_ComputerCompositionInputs(
                live._claim, live, live._worker, computer_plan, process_gates
            ),
            metadata={"invocation_id": model._bound.identity.invocation_id},
            lifecycle=self._lifecycle,
            storage=storage,
            expected_history=live._selected.history,
            approval_presenter_factory=presenter_factory,
        )

    def invoke_computer(self, *, operation_ordinal, payload):
        if (
            self._closed
            or self._computer is None
            or set(payload) != {"request"}
            or type(payload["request"]) is not dict
        ):
            raise RuntimeError("function_tool_computer_unavailable")
        self._callbacks.require_retained_role()
        self._callbacks._begin(operation_ordinal)
        try:
            request = payload["request"]
            if (
                self._artifact_acquisition is not None
                and self._artifact_acquisition._approvals.folder_presenter is not None
            ):
                request = guarded_listing_request(request)
            return self._computer.callback.invoke(
                request, callback_ordinal=len(self._read_prefix()) + 1
            )
        except SequentialComputerCallbackApprovalCancelled as exc:
            raise _HostCallbackStopped from exc
        except SequentialComputerCallbackUnavailable as exc:
            if exc.failure_code in {
                "computer_operation_approval_denied",
                "computer_operation_approval_expired",
                "computer_resource_unavailable",
            }:
                self._callbacks._failure_kind = exc.failure_code
                raise _HostCallbackStopped from exc
            raise
        except SequentialMoveOutcomeUnknown as exc:
            self._callbacks._record_uncertainty(exc)
            raise
        finally:
            self._callbacks._busy = False

    def acquire_computer_artifact(self, *, operation_ordinal, payload):
        if (
            self._closed
            or self._artifact_acquisition is None
            or set(payload) != {"request"}
            or type(payload["request"]) is not dict
        ):
            raise RuntimeError("function_tool_artifact_acquisition_unavailable")
        self._callbacks.require_retained_role()
        self._callbacks._begin(operation_ordinal)
        try:
            result = self._artifact_acquisition.invoke(payload["request"])
            # The parked review can observe the durable Stop before the worker is
            # fenced. A refused read has no result Move to send back to the model.
            if (
                result["state"] == "unavailable"
                and self._currentness._turn_cancellation_requested()
            ):
                raise _HostCallbackStopped
            return result
        except SequentialMoveOutcomeUnknown as exc:
            self._callbacks._record_uncertainty(exc)
            raise
        finally:
            self._callbacks._busy = False

    def _read_prefix(self, *, storage_phase=None, parents=None):
        values = dict(
            model=self._callbacks._model,
            journal=self._callbacks._executor._journal,
            retained=tuple(self._lifecycle._records),
        )
        if storage_phase is None:
            return acknowledged_function_tool_lifecycle_records(**values)
        return read_function_tool_lifecycle_records(
            **values, storage_phase=storage_phase, parents=parents
        )

    def invoke(self, *, role, operation_ordinal, payload):
        if self._closed or role not in self._roles:
            raise RuntimeError("function_tool_native_role_unavailable")
        self._callbacks.require_retained_role()
        self._callbacks._begin(operation_ordinal)
        try:
            callback = self._roles[role]
            if role is SequentialMoveRole.IMAGE_GENERATION:
                prompt, display_name = _image_generation_request(payload)
                return _image_generation_result(
                    callback.invoke(prompt=prompt, display_name=display_name),
                    expected_display_name=display_name,
                )
            query = _web_search_request(payload)
            return _web_search_result(callback.invoke(query=query))
        except SequentialMoveOutcomeUnknown as exc:
            self._callbacks._record_uncertainty(exc)
            raise
        finally:
            self._callbacks._busy = False

    def revoke_for_cancellation(self, *, active_computer_operation_id=None):
        self._lifecycle.revoke_for_cancellation()
        if active_computer_operation_id is not None and (
            self._computer is None
            or not self._computer.callback.request_active_operation_cancellation(
                operation_id=active_computer_operation_id
            )
        ):
            raise RuntimeError("function_tool_computer_cancellation_unavailable")

    def freeze(self):
        if not self._closed:
            if self.memory_callback is not None:
                self.memory_callback.retire_for_host_freeze()
            if self._computer is not None:
                self._computer.callback.freeze()
            for callback in self._roles.values():
                callback.freeze()
            self._closed = True
        return self._lifecycle.freeze()

    def close(self):
        self.freeze()
        if self.observation is not None:
            self.observation._revoke_owner_no_raise()
        if self.image_drafts is not None:
            self.image_drafts.discard()

    def __repr__(self):
        return "<private native tool callbacks>"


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

    def require_review_current(scope, *, phase):
        try:
            require_current(scope, phase=phase)
        except FunctionToolSessionUnavailable:
            # A failed observation alone cannot retire a review. Check the
            # cancellation against this turn's claim in the same storage phase.
            if live._turn_cancellation_requested(storage_phase=phase):
                raise ComputerArtifactApprovalCancelled("computer_artifact_cancelled") from None
            raise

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
        require_current=require_review_current,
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
