"""Finite local typed-tool execution, with durable settlement before disclosure.

Existing read lanes retain host settlement readers. Explicit context declarations
also admit generic effectful callbacks with invocation-bound acknowledgements and
optional finite host services. Unknown evidence leaves the running prefix unresolved.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import get_ident
from typing import Any

from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.tools.execution.context import TypedToolExecutionContext
from branespace.app.services.agents.tools.execution.custody import RunToolCustody
from branespace.app.services.agents.tools.execution.oauth_context import TypedToolOAuthContext
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.agents.tools.preparation.tools import (
    ResolvedTypedToolProjection,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.domain.tools.agent.execution.exchange import ModelToolResultFrame
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    LOCAL_STORAGE_BUSY_BEFORE_DISPATCH,
    ToolHandle,
    ToolInvocationResult,
    ToolObservation,
    ToolProposalHandle,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import MAX_RESULT_BYTES
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)


class LocalToolExecutionError(RuntimeError):
    """Closed integrity failure before provider dispatch."""


class LocalToolSettlementUnavailable(RuntimeError):
    """Known provider evidence could not be published; inspect the journal, never replay."""


class ToolOAuthPreparationUnavailable(RuntimeError):
    """Credential maintenance did not admit a resource reservation or dispatch."""

    def __init__(self, diagnostic_code="authorization_required"):
        if diagnostic_code not in {
            "authorization_required",
            "authorization_reconciliation_required",
        }:
            raise ValueError("tool_oauth_preparation_diagnostic_invalid")
        self.diagnostic_code = diagnostic_code
        super().__init__(diagnostic_code)


class ToolInvocationOutcomeUnknown(RuntimeError):
    """The caller must stop, erase worker custody, and preserve the running prefix."""


@dataclass(frozen=True, slots=True, repr=False)
class LocalToolSettlement:
    """Host-admitted contract evidence; arbitrary provider status fields are insufficient."""

    settlement: str
    failure_kind: str | None = None
    recovery: str = "engine_may_replan"
    diagnostic_code: str | None = None
    effect_certainty: str = "no_effect"

    def __post_init__(self):
        self.observation(model_call_id="11111111-1111-4111-8111-111111111111", alias="tool_0001")

    def observation(self, *, model_call_id: str, alias: str) -> ToolObservation:
        return ToolObservation(
            {
                "schema_id": "agent.run.sequential.tool_observation.v1",
                "schema_version": 1,
                "model_call_id": model_call_id,
                "tool_alias": alias,
                "settlement": self.settlement,
                "failure_kind": self.failure_kind,
                "effect_certainty": self.effect_certainty,
                "stage": "response",
                "recovery": self.recovery,
                "diagnostic_code": self.diagnostic_code,
            }
        )


class LocalFunctionToolExecutor:
    def __init__(
        self,
        *,
        bindings: SavedToolBindingSet,
        custody: RunToolCustody,
        journal: FunctionToolInvocationJournal,
        prepared: tuple[
            tuple[
                ResolvedTypedToolProjection,
                Callable[[Mapping[str, Any]], LocalToolSettlement | None],
            ],
            ...,
        ],
        oauth_context_factory: Callable | None = None,
        oauth_preparation: Callable | None = None,
        execution_context_factory: Callable | None = None,
        presentation_capture: Callable | None = None,
    ) -> None:
        if (
            type(bindings) is not SavedToolBindingSet
            or type(custody) is not RunToolCustody
            or type(journal) is not FunctionToolInvocationJournal
            or type(prepared) is not tuple
            or oauth_context_factory is not None
            and not callable(oauth_context_factory)
            or oauth_preparation is not None
            and not callable(oauth_preparation)
            or execution_context_factory is not None
            and not callable(execution_context_factory)
        ):
            raise LocalToolExecutionError("local_tool_execution_binding_invalid")
        typed_bindings = tuple(
            item for item in bindings.bindings if item.payload["source_class"] == "typed_capability"
        )
        if len(prepared) != len(typed_bindings):
            raise LocalToolExecutionError("local_tool_execution_binding_invalid")
        self._prepared = {}
        for binding, pair in zip(typed_bindings, prepared, strict=True):
            if type(pair) is not tuple or len(pair) != 2:
                raise LocalToolExecutionError("local_tool_execution_binding_invalid")
            resolved, reader = pair
            if type(resolved) is not ResolvedTypedToolProjection or not callable(reader):
                raise LocalToolExecutionError("local_tool_execution_binding_invalid")
            resolved.require_saved_binding(binding)
            oauth = binding.payload["authentication_class"] == "oauth_bearer"
            execution = resolved.family.execution_context is not None
            if execution:
                TypedToolExecutionAuthorityScope(binding)
            if (
                resolved.handler.accepts_context is not (oauth or execution)
                or binding.payload["authentication_class"] not in {"none", "oauth_bearer"}
                or (binding.payload["connection_binding_digest"] is not None) != oauth
                or oauth
                and oauth_context_factory is None
                or not execution
                and (
                    resolved.effective_policy["effect_floor"] != "read_only"
                    or resolved.effective_policy["data_egress_floor"]
                    != ("external_provider" if oauth else "none")
                )
                or execution
                and binding.payload["host_service_bindings"]
                and execution_context_factory is None
                or resolved.effective_policy["settlement_evidence_class"] != "contract_typed"
            ):
                raise LocalToolExecutionError("local_tool_execution_lane_unavailable")
            self._prepared[binding.digest] = resolved, reader
        self._custody, self._journal = custody, journal
        self._oauth_context_factory = oauth_context_factory
        self._oauth_preparation = oauth_preparation
        self._execution_context_factory = execution_context_factory
        self._presentation_capture = presentation_capture
        self._thread, self._busy, self._closed = get_ident(), False, False

    def invoke(
        self,
        *,
        proposal: ToolProposalHandle,
        tool: ToolHandle,
        arguments: Mapping[str, Any],
        approval: ToolOperationApproval,
        result_limit_bytes: int = MAX_RESULT_BYTES,
    ) -> ToolInvocationResult:
        if self._closed or self._busy or get_ident() != self._thread:
            raise LocalToolExecutionError("local_tool_execution_unavailable")
        self._busy = True
        context = None
        try:
            # Snapshot before any callback. Nothing model-authored selects a
            # provider, authority scope, host context, or settlement reader.
            arguments = bounded_json_value(arguments)
            binding, commitment, model_move, model_call = self._custody.require_proposal(
                proposal,
                tool=tool,
                arguments=arguments,
            )
            if (
                type(approval) is not ToolOperationApproval
                or approval.payload["canonical_request_digest"] != commitment
                or approval.payload["source_model_move_id"] != model_move
                or approval.payload["proposal_id"] != model_call
                or approval.payload["saved_profile_tool_binding_digest"] != binding.digest
                or binding.digest not in self._prepared
            ):
                raise LocalToolExecutionError("local_tool_proposal_substituted")
            resolved, reader = self._prepared[binding.digest]
            request = resolved.family.request_projection.materialize_request(arguments)
            if binding.payload["authentication_class"] == "oauth_bearer":
                deadline = self._journal.preparation_deadline(approval)
                if self._oauth_preparation is not None:
                    self._oauth_preparation(binding, deadline)
            seal = self._journal.reserve(
                approval=approval,
                arguments=arguments,
                result_limit_bytes=result_limit_bytes,
            )
            reservation = self._journal.inspect(seal).reservation
            invocation_id, move_id = (
                reservation.payload["invocation_id"],
                reservation.payload["move_id"],
            )
            envelope = CapabilityInvocationRequestEnvelope(
                invocation_id=invocation_id,
                command_name="agent.run.tool_use",
                command_origin=approval.payload["presenter_origin"],
                caller_plugin_id=self._journal.caller_for(seal),
                capability_name=binding.payload["capability_name"],
                requested_provider_id=resolved.provider.provider_id,
                selected_provider_id=resolved.provider.provider_id,
                selected_provider_plugin_id=resolved.provider.provider_plugin_id,
                selected_capability_name=resolved.provider.capability_name,
                selected_risk_class=resolved.provider.risk_class.value,
                payload=request,
            )
            try:
                if resolved.family.execution_context is not None:
                    if self._execution_context_factory is not None:
                        context = self._execution_context_factory(binding, seal, envelope)
                    else:
                        context = TypedToolExecutionContext(
                            service_ids=(), require_current=lambda: self._journal.revalidate(seal)
                        )
                        context.bind_services({})
                    if type(context) is not TypedToolExecutionContext:
                        raise LocalToolExecutionError("local_tool_execution_binding_invalid")
                    context.require_bound_services(
                        item["service_id"] for item in binding.payload["host_service_bindings"]
                    )
                    self._journal.mark_dispatch_started(seal, retry_storage_admission=True)
                elif binding.payload["authentication_class"] == "oauth_bearer":
                    context = self._oauth_context_factory(binding, seal)
                    if type(context) is not TypedToolOAuthContext:
                        raise LocalToolExecutionError("local_tool_execution_binding_invalid")
                else:
                    self._journal.mark_dispatch_started(seal, retry_storage_admission=True)
            except Exception as error:
                report_run_failure(run_id=self._journal._run_id, stage="execution", error=error)
                if isinstance(
                    error, (TransactionOutcomeUnknownError, TransactionCommittedCleanupError)
                ):
                    self._unknown()
                try:
                    self._journal.require_not_dispatched(seal)
                except Exception:
                    self._unknown()
                storage_busy = self._journal.dispatch_storage_refused(seal, error)
                return self._settle(
                    seal,
                    proposal,
                    move_id,
                    ToolObservation(
                        {
                            "schema_id": "agent.run.sequential.tool_observation.v1",
                            "schema_version": 1,
                            "model_call_id": model_call,
                            "tool_alias": binding.definition.payload["tool_alias"],
                            "settlement": "failed",
                            "failure_kind": "unavailable",
                            "effect_certainty": "no_effect",
                            "stage": "dispatch" if storage_busy else "binding",
                            "recovery": "tool_disabled_for_run",
                            "diagnostic_code": LOCAL_STORAGE_BUSY_BEFORE_DISPATCH
                            if storage_busy
                            else "dispatch_not_started",
                        }
                    ),
                    None,
                )
            receipt = None
            try:
                raw = (
                    resolved.handler.handler(envelope)
                    if context is None
                    else resolved.handler.handler(
                        envelope,
                        context.provider_context
                        if type(context) is TypedToolExecutionContext
                        else context,
                    )
                )
                if type(context) is TypedToolExecutionContext:
                    context.close()
                    receipt = context.receipt()
                    if receipt is None:
                        self._unknown()
                if type(raw) is CapabilityInvocationResponseEnvelope:
                    if (
                        raw.invocation_id,
                        raw.provider_id,
                        raw.provider_plugin_id,
                        raw.capability_name,
                    ) != (
                        invocation_id,
                        resolved.provider.provider_id,
                        resolved.provider.provider_plugin_id,
                        resolved.provider.capability_name,
                    ):
                        self._unknown()
                    raw = raw.data
                raw = bounded_json_value(raw)
                projected = resolved.family.response_projection.project_result(raw)
                admission = (
                    context.admit_normalized(raw)
                    if type(context) is TypedToolOAuthContext
                    else None
                )
                settlement = LocalToolSettlement(**receipt) if receipt is not None else reader(raw)
                if type(settlement) is not LocalToolSettlement:
                    self._unknown()
                if (
                    resolved.effective_policy["effect_floor"] == "read_only"
                    and settlement.effect_certainty != "no_effect"
                ):
                    self._unknown()
                observation = settlement.observation(
                    model_call_id=model_call,
                    alias=binding.definition.payload["tool_alias"],
                )
                content = canonical_json_bytes(projected).decode("utf-8")
                frame = None
                if observation.payload["settlement"] == "succeeded":
                    if len(content.encode("utf-8")) > result_limit_bytes:
                        observation = LocalToolSettlement(
                            "failed",
                            "response_invalid",
                            recovery="stop"
                            if settlement.effect_certainty == "confirmed"
                            else "engine_may_replan",
                            diagnostic_code="response_invalid",
                            effect_certainty=settlement.effect_certainty,
                        ).observation(
                            model_call_id=model_call, alias=binding.definition.payload["tool_alias"]
                        )
                    else:
                        frame = ModelToolResultFrame(
                            {
                                "schema_version": 1,
                                "model_call_id": model_call,
                                "tool_alias": binding.definition.payload["tool_alias"],
                                "settlement": "succeeded",
                                "content_class": "canonical_json",
                                "canonical_json_content": content,
                            }
                        )
            except ToolInvocationOutcomeUnknown as error:
                report_run_failure(run_id=self._journal._run_id, stage="execution", error=error)
                raise
            except BaseException as error:
                report_run_failure(run_id=self._journal._run_id, stage="execution", error=error)
                if receipt is None or receipt["effect_certainty"] != "confirmed":
                    self._unknown()
                # The callback returned and its acknowledgement was validated.
                # Host result validation cannot erase the already known effect.
                observation = LocalToolSettlement(
                    "failed",
                    "response_invalid",
                    recovery="stop",
                    diagnostic_code="response_invalid",
                    effect_certainty="confirmed",
                ).observation(
                    model_call_id=model_call, alias=binding.definition.payload["tool_alias"]
                )
                frame, admission = None, None
            return self._settle(
                seal,
                proposal,
                move_id,
                observation,
                frame,
                response_admission_digest=admission,
                presentation=(binding, raw) if frame is not None else None,
            )
        finally:
            if context is not None:
                try:
                    context.close()
                except BaseException as error:
                    report_run_failure(run_id=self._journal._run_id, stage="execution", error=error)
                    self._unknown()
            self._busy = False

    def _settle(
        self,
        seal,
        proposal,
        move_id,
        observation,
        frame,
        *,
        response_admission_digest=None,
        presentation=None,
    ):
        try:
            staged = self._custody.prepare_known_result(
                proposal,
                source_move_id=move_id,
                frame=frame if frame is not None else observation.to_model_frame(),
                response_admission_digest=response_admission_digest if frame is not None else None,
            )
            settled = self._journal.settle(
                seal,
                observation=observation,
                result_bytes=0
                if frame is None
                else len(frame.payload["canonical_json_content"].encode("utf-8")),
                response_admission_digest=response_admission_digest,
            )
            result, transcript = self._custody.publish_known_result(staged)
            if presentation is not None and self._presentation_capture is not None:
                try:
                    binding, response = presentation
                    self._presentation_capture(binding=binding, settled=settled, response=response)
                except Exception:
                    # A chart failure cannot erase proved tool settlement or
                    # invite replay of a possibly effectful business operation.
                    import logging

                    logging.getLogger(__name__).warning("tool_presentation_capture_unavailable")
            return ToolInvocationResult(observation, result, transcript)
        except BaseException as error:
            report_run_failure(run_id=self._journal._run_id, stage="execution", error=error)
            self._closed = True
            self._custody.close()
            self._journal.close()
            raise LocalToolSettlementUnavailable("local_tool_settlement_unavailable") from None

    def _unknown(self):
        self._closed = True
        self._custody.close()
        self._journal.close()
        raise ToolInvocationOutcomeUnknown("tool_invocation_outcome_unknown") from None

    def close(self) -> None:
        if get_ident() != self._thread or self._busy:
            raise LocalToolExecutionError("local_tool_execution_unavailable")
        self._closed = True
        self._prepared.clear()

    def __repr__(self):
        return "<private local function tool executor>"

    def __reduce__(self):
        raise TypeError("local_tool_executor_is_nonserializable")

    def __copy__(self):
        raise TypeError("local_tool_executor_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("local_tool_executor_is_identity_only")
