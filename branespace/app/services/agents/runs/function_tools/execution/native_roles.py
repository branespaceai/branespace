"""Retain the existing native-tool callbacks inside a serial function-tool Run."""

from contextlib import suppress
from dataclasses import dataclass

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
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.kernel.services.branes.service import BraneRegistryService

from .lifecycle import read_function_tool_lifecycle_records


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
            runtime_store=model._store,
            runtime=model._runtime,
            transactions=model._transactions,
            session=currentness,
            read_acknowledged_prefix=self._read_prefix,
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
                ledger=model._ledger,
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
            transactions=model._transactions,
            events=model._events,
        )
        self.memory_callback = _memory_callback(
            **values,
            lifecycle=self._lifecycle,
            relations=model._relations,
            branes=BraneRegistryService(
                branes=SQLiteBraneStore(live._connection),
                relations=model._relations,
                events=model._events,
                transactions=model._transactions,
            ),
        )
        self.observation = _observation(**values, runtime_store=model._store, clock=_now)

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
        self._computer = _compose_sequential_computer_callback(
            connection=live._connection,
            prepared=_ComputerCompositionInputs(
                live._claim, live, live._worker, computer_plan, process_gates
            ),
            metadata={"invocation_id": model._bound.identity.invocation_id},
            transactions=model._transactions,
            delegations=SQLiteSequentialRunDelegationStore(
                live._connection, transactions=model._transactions
            ),
            lifecycle=self._lifecycle,
            events=model._events,
            relations=model._relations,
            branes=BraneRegistryService(
                branes=SQLiteBraneStore(live._connection),
                relations=model._relations,
                events=model._events,
                transactions=model._transactions,
            ),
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
            return self._computer.callback.invoke(
                payload["request"], callback_ordinal=len(self._read_prefix()) + 1
            )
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
            return self._artifact_acquisition.invoke(payload["request"])
        except SequentialMoveOutcomeUnknown as exc:
            self._callbacks._record_uncertainty(exc)
            raise
        finally:
            self._callbacks._busy = False

    def _read_prefix(self):
        return read_function_tool_lifecycle_records(
            model=self._callbacks._model,
            journal=self._callbacks._executor._journal,
            retained=tuple(self._lifecycle._records),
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
