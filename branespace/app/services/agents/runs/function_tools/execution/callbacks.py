"""Finite worker frames joined to actual model, approval and MCP custody.

The enclosing host still owns launch/session affinity, input handles, retained
roles, frame delivery, cancellation and terminalization. This adapter receives
an already resolved host layout. Neither a wire ordinal nor this object grants
authority: the exact model and tool services admit every effect independently.
"""

from __future__ import annotations

from contextlib import suppress
from threading import Event, current_thread
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
    FunctionToolCliOperationPresenter,
)
from branespace.app.services.agents.runs.function_tools.execution.rejections import (
    FunctionToolProposalRejections,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelCallbackUnavailable,
    validate_layout_for_identity,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
)
from branespace.app.services.agents.tools.execution.local import (
    LocalFunctionToolExecutor,
    ToolInvocationOutcomeUnknown,
    ToolOAuthPreparationUnavailable,
)
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.agents.tools.execution.protocol import FunctionToolProtocolState
from branespace.app.services.agents.tools.unified_execution.diagnostics import (
    report_proposal_rejection,
)
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
)
from branespace.app.services.governance.remote_channels.tool_presenter import (
    FunctionToolRemoteOperationPresenter,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.agent_run_policy import HISTORICAL_MAXIMUM_MODEL_ROUNDS
from branespace.kernel.domain.models.model_inference_tools import (
    ModelAssistantOutput,
    ModelMalformedProposal,
    ModelToolProposal,
    ModelUnifiedToolProposal,
)
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.execution.exchange import ModelToolObservationFrame
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolInvocationResult,
    ToolObservation,
    ValidatedToolProposal,
    validate_worker_tool_model_response,
    validate_worker_tool_response,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    parse_bounded_json,
)
from branespace.kernel.domain.tools.agent.values.primitives import MAX_RESULT_BYTES
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError

_UNCERTAIN = (
    ToolInvocationOutcomeUnknown,
    SequentialMoveOutcomeUnknown,
    FunctionToolOperationApprovalOutcomeUnknown,
    TransactionOutcomeUnknownError,
    TransactionCommittedCleanupError,
)


def model_callback_identity(claim, profile, worker):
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


class FunctionToolWorkerCallbackUnavailable(RuntimeError):
    """Callback integrity failed; no recoverable tool observation is implied."""


class FunctionToolWorkerCallbacks:
    """One live callback owner for a finite, admitted remote-tool Run."""

    def __init__(self, *, model_moves, remote_executor, presenter, local_executor=None):
        if (
            type(model_moves) is not FunctionToolModelMoves
            or type(remote_executor) is not RemoteFunctionToolExecutor
            or local_executor is not None
            and type(local_executor) is not LocalFunctionToolExecutor
            or type(presenter)
            not in (
                FunctionToolOperationPresenter,
                FunctionToolCliOperationPresenter,
                FunctionToolRemoteOperationPresenter,
            )
        ):
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callback_binding_invalid")
        bound, owner = model_moves._bound, presenter._owner
        custody = bound.custody
        if (
            bound.admission is not remote_executor._admission
            or owner._admission is not bound.admission
            or owner._journal is not remote_executor._journal
            or owner._custody is not custody
            or remote_executor._custody is not custody
            or model_moves._calls
            or model_moves._closed
            or custody._proposal_count
            or custody._disclosure_ordinal
            or custody._worker_callbacks_attached
            or remote_executor._closed.is_set()
            or presenter._closed
            or (local_executor is None)
            != (
                not any(
                    binding.payload["source_class"] == "typed_capability"
                    for binding in custody._bindings.bindings
                )
            )
            or local_executor is not None
            and (
                local_executor._journal is not remote_executor._journal
                or local_executor._custody is not custody
                or local_executor._closed
            )
        ):
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callback_binding_invalid")
        owner._check()
        custody._check()
        self._model, self._executor, self._presenter = model_moves, remote_executor, presenter
        self._local_executor = local_executor
        self._custody = custody
        self._definitions = custody.worker_definitions()
        self._protocol = FunctionToolProtocolState(
            [item.definition.payload for item in self._definitions],
            maximum_model_rounds=(
                custody._maximum_model_rounds
                if bound.identity.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
                else HISTORICAL_MAXIMUM_MODEL_ROUNDS
            ),
            unified=bound.identity.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE,
        )
        self._app = None
        self._unified = None
        self._thread, self._closed, self._busy = current_thread(), Event(), False
        self._last_operation = 0
        self._host_attached = False
        self._rejections = FunctionToolProposalRejections(model_moves=model_moves)
        self._model_result = None
        self._pending: ValidatedToolProposal | None = None
        self._failure_kind: str | None = None
        custody._worker_callbacks_attached = True

    def attach_document(self, grant, prepared, turn, claim):
        from .app_document import AppDocumentRun

        app = AppDocumentRun(grant, self, prepared, turn, claim)
        self._app = app
        self._model._bound.app_run = app
        self._protocol = FunctionToolProtocolState(
            [item.definition.payload for item in self._definitions] + app.definitions,
            maximum_model_rounds=self._custody._maximum_model_rounds,
            unified=True,
        )

    def invoke_model(self, *, operation_ordinal, payload, resolved_layout):
        """Immediate adapter path; a live host must use its final delivery window."""
        if self._host_attached:
            raise FunctionToolWorkerCallbackUnavailable("function_tool_delivery_window_required")
        self._prepare_model(
            operation_ordinal=operation_ordinal, payload=payload, resolved_layout=resolved_layout
        )
        try:
            self._model._bound.session.require_frame_delivery_currentness(
                tuple(self._model._prefix)
            )
        except BaseException:
            self._failure_kind = "model_callback_failed"
            self.close()
            raise
        return self._materialize_model(operation_ordinal=operation_ordinal)

    def _prepare_model(
        self, *, operation_ordinal, payload, resolved_layout, operation="tool_model_inference"
    ):
        """Perform one model Move and retain its settled response in host custody."""
        self._begin(operation_ordinal)
        try:
            value = bounded_json_value(payload, maximum_bytes=524_288)
            self._protocol.admit(operation, value)
            layout = validate_layout_for_identity(resolved_layout, self._model._bound.identity)
            expected_composition = (
                "ordered_text.v1"
                if operation
                in ("tool_model_composed_inference", "tool_model_instruction_inference")
                else None
            )
            if layout.text_composition != expected_composition:
                raise ValueError("function_tool_model_composition_mismatch")
            references = tuple(
                {"kind": item.kind, "handle_ordinal": item.handle_ordinal}
                for item in layout.references
            )
            if tuple(value["layout"]) != references:
                raise ValueError
            instruction_references = tuple(
                {"kind": item.kind, "handle_ordinal": item.handle_ordinal}
                for item in layout.instruction_references
            )
            if (
                operation == "tool_model_instruction_inference"
                and tuple(value["instructions"]) != instruction_references
            ) or (operation != "tool_model_instruction_inference" and instruction_references):
                raise ValueError("function_tool_model_instruction_mismatch")
            result = self._model.invoke(
                layout=layout,
                generation=dict(value["generation"]),
                transcript=self._custody.transcript_handle(),
            )
            self._model_result = (operation_ordinal, operation, result)
            self._check()
        except _UNCERTAIN as exc:
            self._record_uncertainty(exc)
            self.close()
            raise
        except Exception as error:
            self._failure_kind = (
                "binding_or_authority_changed"
                if isinstance(error, SequentialAgentModelCallbackUnavailable)
                and error.reason_code in {"authority_denied", "binding_changed"}
                else "model_callback_failed"
            )
            self.close()
            raise FunctionToolWorkerCallbackUnavailable(
                "function_tool_model_callback_failed"
            ) from None
        finally:
            self._busy = False

    def _materialize_model(self, *, operation_ordinal):
        """Build the sole closed frame after rechecking the selected tool."""
        self._check()
        if (
            self._busy
            or self._model_result is None
            or type(operation_ordinal) is not int
            or self._model_result[0] != operation_ordinal
            or self._last_operation != operation_ordinal
        ):
            raise FunctionToolWorkerCallbackUnavailable("function_tool_model_delivery_invalid")
        self._busy = True
        _, operation, result = self._model_result
        self._model_result = None
        try:
            response = result.response.result
            if type(response) is ModelMalformedProposal:
                report_proposal_rejection(
                    source_model_move_id=result.move.id, stage="provider_response"
                )
            if type(response) is ModelUnifiedToolProposal:
                if self._unified is None:
                    raise ValueError("unified_tool_custody_unavailable")
                if self._app is not None and response.tool_alias in self._app.tools:
                    if self._app.tools[response.tool_alias].accepts_arguments(
                        response.arguments_json
                    ):
                        frame = self._app.admit(
                            response, result.move.id, self._protocol.proposals + 1
                        )
                        frame = validate_worker_tool_model_response(
                            frame, self._protocol.definitions
                        )
                        self._protocol.observe(operation, frame)
                        return frame
                    response = ModelMalformedProposal("proposal_malformed")
                elif self._unified.contains(response.tool_alias):
                    try:
                        frame = self._unified.admit(
                            proposal=response,
                            source_model_move_id=result.move.id,
                            selected_entry_count=len(self._custody._transcript),
                        )
                    except ValueError, TypeError:
                        response = ModelMalformedProposal("proposal_malformed")
                    else:
                        self._protocol.observe_operation_model(frame)
                        self._check()
                        return frame
                else:
                    try:
                        response = ModelToolProposal(response.tool_alias, response.arguments_json)
                    except ValueError, TypeError:
                        report_proposal_rejection(
                            source_model_move_id=result.move.id,
                            stage="function_proposal_conversion",
                        )
                        response = ModelMalformedProposal("proposal_malformed")
            frame = {
                "schema_id": "agent.run.sequential.model_callback_result.v2",
                "schema_version": 2,
                "transcript_ordinal": 1,
            }
            if type(response) is ModelAssistantOutput:
                frame.update(
                    response_kind="assistant",
                    assistant_text=response.text,
                    stop_reason=response.stop_reason,
                )
            else:
                call = str(uuid4())
                if type(response) is ModelToolProposal:
                    admitted = self._custody.admit_proposal(
                        source_model_move_id=result.move.id,
                        model_call_id=call,
                        tool_alias=response.tool_alias,
                        arguments_json=response.arguments_json,
                    )
                elif type(response) is ModelMalformedProposal:
                    admitted = self._custody.reject_malformed(
                        source_model_move_id=result.move.id,
                        model_call_id=call,
                        diagnostic_code=response.reason,
                    )
                else:
                    raise ValueError
                frame["proposal_ordinal"] = self._protocol.proposals + 1
                if type(admitted) is ValidatedToolProposal:
                    diagnostic = self._proposal_rejection_reason(admitted)
                    if diagnostic is not None:
                        admitted = self._custody.reject_undelivered_proposal(
                            admitted.handle, diagnostic_code=diagnostic
                        )
                if type(admitted) is ValidatedToolProposal:
                    ordinal = next(
                        index
                        for index, definition in enumerate(self._definitions, 1)
                        if definition.handle is admitted.tool
                    )
                    self._pending = admitted
                    frame.update(
                        response_kind="tool_proposal",
                        tool_ordinal=ordinal,
                        model_call_id=call,
                        arguments_canonical_json=canonical_json_bytes(admitted.arguments).decode(),
                    )
                elif type(admitted) is ModelToolObservationFrame:
                    self._rejections.record(
                        source_model_move_id=result.move.id,
                        proposal_ordinal=frame["proposal_ordinal"],
                        binding_digest=next(
                            (
                                item.digest
                                for item in self._custody._bindings.bindings
                                if item.definition.payload["tool_alias"]
                                == admitted.payload["tool_alias"]
                            ),
                            None,
                        ),
                        diagnostic_code=admitted.payload["diagnostic_code"],
                    )
                    frame.update(
                        response_kind="rejected",
                        observation=ToolObservation.proposal_rejection(admitted).payload,
                    )
                else:
                    raise ValueError
            frame = validate_worker_tool_model_response(frame, self._protocol.definitions)
            self._protocol.observe(operation, frame)
            self._check()
            return frame
        except _UNCERTAIN as exc:
            self._record_uncertainty(exc)
            self.close()
            raise
        except Exception:
            self._failure_kind = "model_callback_failed"
            self.close()
            raise FunctionToolWorkerCallbackUnavailable(
                "function_tool_model_callback_failed"
            ) from None
        finally:
            self._busy = False

    def _proposal_rejection_reason(self, proposal):
        """Only a proven pre-Move tool refusal is recoverable; prefix loss is fatal."""
        binding, _, source_move, model_call = self._custody.require_proposal(
            proposal.handle, tool=proposal.tool, arguments=proposal.arguments
        )
        admission, journal = self._model._bound.admission, self._executor._journal
        self._model._clock()
        journal._check()
        diagnostic = None
        with journal._storage.read("tool.proposal.admission") as phase:
            scope = phase.scope
            journal._require_storage(phase)
            self._model._require_storage(phase)
            admission.require_model_release(phase=phase, scope=scope, source_binding_digests=())
            prefix = self._proposal_prefix(source_move, phase=phase)
            try:
                phase.session.tool_invocations.available_call_ordinal(
                    job_id=admission._job_id,
                    run_id=journal._run_id,
                    worker_generation=journal._worker_generation,
                    source_model_move_id=source_move,
                    proposal_id=model_call,
                    binding_digest=binding.digest,
                    limits=journal._limits,
                    argument_bytes=len(canonical_json_bytes(proposal.arguments)),
                    result_limit_bytes=MAX_RESULT_BYTES,
                )
            except ToolInvocationPersistenceError as exc:
                if str(exc) not in {"tool_call_budget_exhausted", "tool_run_budget_exhausted"}:
                    raise TransactionOutcomeUnknownError(
                        "tool_proposal_history_unconfirmed"
                    ) from None
                diagnostic = "budget_exhausted"
            except Exception:
                raise TransactionOutcomeUnknownError("tool_proposal_history_unconfirmed") from None
            if (
                journal._monotonic_time() >= journal._run_deadline_monotonic
                or journal._now() >= journal._limits.payload["deadline"]
            ):
                diagnostic = "budget_exhausted"
            try:
                admission.require_model_release(
                    phase=phase, scope=scope, source_binding_digests=(binding.digest,)
                )
            except FunctionToolAdmissionError:
                # A failed leaf check cannot hide Root/model loss or an unknown
                # effect. Reread the model boundary and unchanged settled prefix.
                admission.require_model_release(phase=phase, scope=scope, source_binding_digests=())
                if self._proposal_prefix(source_move, phase=phase) != prefix:
                    raise TransactionOutcomeUnknownError(
                        "tool_proposal_prefix_unconfirmed"
                    ) from None
                diagnostic = "tool_unavailable"
            self._model._clock()
        return diagnostic

    def _proposal_prefix(self, source_move, *, phase):
        try:
            prefix = self._model._completed_prefix(phase)
            if not prefix or prefix[-1].id != source_move:
                raise ValueError
            return prefix
        except Exception:
            raise TransactionOutcomeUnknownError("tool_proposal_prefix_unconfirmed") from None

    def invoke_tool(self, *, operation_ordinal, payload):
        """Match host-held proposal identity, obtain consent and execute once."""
        self._begin(operation_ordinal)
        try:
            value = bounded_json_value(payload, maximum_bytes=524_288)
            self._protocol.admit("tool_use", value)
            if self._app is not None and self._app.pending:
                frame = validate_worker_tool_response(self._app.invoke(value))
                self._protocol.observe("tool_use", frame)
                self._check()
                return frame
            proposal = self._pending
            if proposal is None:
                raise ValueError
            arguments = parse_bounded_json(
                value["arguments_canonical_json"], require_canonical=True
            )
            binding, _, source_move, _ = self._custody.require_proposal(
                proposal.handle, tool=proposal.tool, arguments=arguments
            )
            command = dict(proposal=proposal.handle, tool=proposal.tool, arguments=arguments)
            decision = self._presenter.present(**command)
            if type(decision) is ToolOperationApproval:
                self._check()
                executor = (
                    self._local_executor
                    if binding.payload["source_class"] == "typed_capability"
                    else self._executor
                )
                try:
                    result = executor.invoke(**command, approval=decision)
                except ToolOAuthPreparationUnavailable as error:
                    decision = self._presenter._owner.invalidate_approved_authorization(
                        decision,
                        diagnostic=error.diagnostic_code,
                    )
                    result = decision
            elif type(decision) is ToolInvocationResult:
                result = decision
            else:
                raise ValueError
            if (
                type(result) is not ToolInvocationResult
                or result.transcript is not self._custody.transcript_handle()
            ):
                raise ValueError
            if type(decision) is ToolInvocationResult:
                self._rejections.record(
                    source_model_move_id=source_move,
                    proposal_ordinal=value["proposal_ordinal"],
                    binding_digest=binding.digest,
                    diagnostic_code=result.observation.payload["diagnostic_code"],
                )
            frame = validate_worker_tool_response(
                {
                    "schema_id": "agent.run.tool_use.response.v1",
                    "schema_version": 1,
                    "proposal_ordinal": value["proposal_ordinal"],
                    "transcript_ordinal": 1,
                    "result_ordinal": self._protocol.results + 1
                    if result.result is not None
                    else None,
                    "observation": result.observation.payload,
                }
            )
            self._protocol.observe("tool_use", frame)
            self._pending = None
            self._check()
            return frame
        except _UNCERTAIN as exc:
            with suppress(BaseException):
                report_run_failure(
                    run_id=self._model._bound.identity.run_id, stage="execution", error=exc
                )
            self._record_uncertainty(exc)
            self.close()
            raise
        except Exception as exc:
            with suppress(BaseException):
                report_run_failure(
                    run_id=self._model._bound.identity.run_id, stage="execution", error=exc
                )
            self._failure_kind = "tool_callback_failed"
            self.close()
            raise FunctionToolWorkerCallbackUnavailable(
                "function_tool_use_callback_failed"
            ) from None
        finally:
            self._busy = False

    def require_retained_role(self):
        """Ordering check only; retained-role authority remains independently required."""
        self._check()
        if self._busy or self._model_result is not None:
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callback_order_invalid")
        self._protocol.require_retained_role()

    @property
    def failure_kind(self):
        """Owner-thread diagnostic after worker failure; never settlement evidence."""
        if current_thread() is not self._thread:
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callbacks_unavailable")
        return self._failure_kind

    def _record_uncertainty(self, error):
        self._failure_kind = (
            "tool_outcome_unknown"
            if isinstance(error, ToolInvocationOutcomeUnknown)
            else "model_outcome_unknown"
            if isinstance(error, SequentialMoveOutcomeUnknown)
            else "approval_outcome_unknown"
            if isinstance(error, FunctionToolOperationApprovalOutcomeUnknown)
            else "transaction_outcome_unknown"
        )

    def _check(self):
        if self._closed.is_set() or current_thread() is not self._thread:
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callbacks_unavailable")

    def _begin(self, ordinal):
        self._check()
        if (
            self._busy
            or self._model_result is not None
            or type(ordinal) is not int
            or not self._last_operation < ordinal < 2**31
        ):
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callback_order_invalid")
        self._last_operation, self._busy = ordinal, True

    def close(self):
        self._closed.set()
        if current_thread() is self._thread and self._unified is not None:
            self._unified.close()
        if self._app is not None:
            self._app.close()
        self._rejections.close()
        self._presenter.close()
        self._executor.close()
        # A cancellation caller closes admission immediately. Executor cleanup
        # stays with the Run thread after any admitted invocation has returned.
        if current_thread() is self._thread and self._local_executor is not None:
            self._local_executor.close()
        self._model.close()
        if current_thread() is self._thread:
            self._pending = None
            self._model_result = None
            self._definitions = ()
            self._protocol.close()

    def __repr__(self):
        return "<private function-tool worker callbacks>"

    def __copy__(self):
        raise TypeError("function_tool_callbacks_are_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("function_tool_callbacks_are_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("function_tool_callbacks_are_nonserializable")
