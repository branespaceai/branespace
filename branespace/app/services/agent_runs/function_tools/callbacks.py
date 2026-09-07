"""Finite worker frames joined to actual model, approval and MCP custody.

The enclosing host still owns launch/session affinity, input handles, retained
roles, frame delivery, cancellation and terminalization. This adapter receives
an already resolved host layout. Neither a wire ordinal nor this object grants
authority: the exact model and tool services admit every effect independently.
"""

from __future__ import annotations

from threading import Event, current_thread
from uuid import uuid4

from branespace.app.services.agent_runs.function_tools.rejections import (
    FunctionToolProposalRejections,
)
from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agent_runs.sequential.model_callback_contracts import (
    validate_layout_for_identity,
)
from branespace.app.services.agent_tools.function_tool_local_execution import (
    ToolInvocationOutcomeUnknown,
)
from branespace.app.services.agent_tools.function_tool_model_moves import FunctionToolModelMoves
from branespace.app.services.agent_tools.function_tool_operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
)
from branespace.app.services.agent_tools.function_tool_protocol import FunctionToolProtocolState
from branespace.app.services.connections.remote_tool_execution import RemoteFunctionToolExecutor
from branespace.app.services.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
)
from branespace.kernel.domain.agent_tools.approvals import ToolOperationApproval
from branespace.kernel.domain.agent_tools.exchange import ModelToolObservationFrame
from branespace.kernel.domain.agent_tools.json_values import bounded_json_value, parse_bounded_json
from branespace.kernel.domain.agent_tools.worker_values import (
    ToolInvocationResult,
    ToolObservation,
    ValidatedToolProposal,
    validate_worker_tool_model_response,
    validate_worker_tool_response,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_inference_tools import (
    ModelAssistantOutput,
    ModelMalformedProposal,
    ModelToolProposal,
)
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError

_UNCERTAIN = (
    ToolInvocationOutcomeUnknown,
    SequentialMoveOutcomeUnknown,
    FunctionToolOperationApprovalOutcomeUnknown,
    TransactionOutcomeUnknownError,
)


class FunctionToolWorkerCallbackUnavailable(RuntimeError):
    """Callback integrity failed; no recoverable tool observation is implied."""


class FunctionToolWorkerCallbacks:
    """One live callback owner for a finite, secretless remote-tool Run."""

    def __init__(self, *, model_moves, remote_executor, presenter):
        if (
            type(model_moves) is not FunctionToolModelMoves
            or type(remote_executor) is not RemoteFunctionToolExecutor
            or type(presenter) is not FunctionToolOperationPresenter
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
            or not custody._bindings.bindings
            or any(
                binding.payload["source_class"] != "remote_mcp"
                or binding.payload["authentication_class"] != "none"
                for binding in custody._bindings.bindings
            )
        ):
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callback_binding_invalid")
        owner._check()
        custody._check()
        self._model, self._executor, self._presenter = model_moves, remote_executor, presenter
        self._custody = custody
        self._definitions = custody.worker_definitions()
        self._protocol = FunctionToolProtocolState(
            [item.definition.payload for item in self._definitions]
        )
        self._thread, self._closed, self._busy = current_thread(), Event(), False
        self._last_operation = 0
        self._host_attached = False
        self._rejections = FunctionToolProposalRejections(model_moves=model_moves)
        self._pending: ValidatedToolProposal | None = None
        self._failure_kind: str | None = None
        custody._worker_callbacks_attached = True

    def invoke_model(self, *, operation_ordinal, payload, resolved_layout):
        """Release only a settled, admitted model response to the worker."""
        self._begin(operation_ordinal)
        try:
            value = bounded_json_value(payload, maximum_bytes=524_288)
            self._protocol.admit("tool_model_inference", value)
            layout = validate_layout_for_identity(resolved_layout, self._model._bound.identity)
            references = tuple(
                {"kind": item.kind, "handle_ordinal": item.handle_ordinal}
                for item in layout.references
            )
            if tuple(value["layout"]) != references:
                raise ValueError
            result = self._model.invoke(
                layout=layout,
                generation=dict(value["generation"]),
                transcript=self._custody.transcript_handle(),
            )
            response = result.response.result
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
            self._protocol.observe("tool_model_inference", frame)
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

    def invoke_tool(self, *, operation_ordinal, payload):
        """Match host-held proposal identity, obtain consent and execute once."""
        self._begin(operation_ordinal)
        try:
            value = bounded_json_value(payload, maximum_bytes=524_288)
            self._protocol.admit("tool_use", value)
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
                result = self._executor.invoke(**command, approval=decision)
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
            self._record_uncertainty(exc)
            self.close()
            raise
        except Exception:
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
        if self._busy:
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
        if self._busy or type(ordinal) is not int or not self._last_operation < ordinal < 2**31:
            raise FunctionToolWorkerCallbackUnavailable("function_tool_callback_order_invalid")
        self._last_operation, self._busy = ordinal, True

    def close(self):
        self._closed.set()
        self._rejections.close()
        self._presenter.close()
        self._executor.close()
        self._model.close()
        if current_thread() is self._thread:
            self._pending = None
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
