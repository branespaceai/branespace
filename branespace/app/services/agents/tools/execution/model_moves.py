"""Serial tool-aware model Moves with private response release after strict readback.

RuntimeService owns state transitions. This application composition joins its
transactions to existing model facts and the tool journal's completed prefix.
The production v2 session must supply all retained-role and egress currentness.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from threading import get_ident
from typing import Any

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentResolvedModelLayout,
    model_inference_intent_fields,
    model_input_selection_fields,
    model_move_metadata,
    validate_generation,
    validate_layout_for_identity,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.facts import (
    require_relation_targets_unused,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveIntentEvidence,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRecord,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.execution.model import (
    _BoundFunctionToolModel,
)
from branespace.app.services.governance.capabilities.invocation_traces.commands import (
    trace_payload_from_result,
)
from branespace.app.services.models.inference.invocation_events import (
    ModelInvocationTerminalMetadata,
    _started_event_payload,
    _terminal_event_payload,
    record_model_invocation_terminal_event_in_current_transaction,
    terminal_metadata_from_result,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    MOVE_TYPES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import JobState, Move, MoveState, RunState
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicySnapshot
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.models.model_inference_tools import ModelInferenceToolsResponse
from branespace.kernel.domain.models.model_invocations import (
    MODEL_CONTEXT_PREPARATION_FAILED_REASON,
    MODEL_INVOCATION_RECORD_FAILED_REASON,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
)
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolTranscriptHandle
from branespace.kernel.domain.tools.agent.values.primitives import tool_timestamp
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.ports.tools.currentness import ModelMoveReceiptRequest
from branespace.kernel.ports.tools.model_settlement import (
    FunctionToolModelSettlementCommand,
    FunctionToolModelSettlementResult,
)
from branespace.kernel.ports.tools.model_start import (
    FunctionToolModelStartCommand,
)

__all__: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolModelResult:
    """Host-only settled proposal/output. The worker receives a separately admitted frame."""

    move: Move
    response: ModelInferenceToolsResponse


class FunctionToolModelMoves:
    def __init__(
        self,
        *,
        connection: Any = None,
        bound: _BoundFunctionToolModel,
        deadline: str,
        phase,
        model_policy: AgentRunPolicySnapshot | None = None,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC).replace(microsecond=0),
        monotonic_now: Callable[[], float] = time.monotonic,
    ):
        if type(bound) is not _BoundFunctionToolModel or not callable(
            getattr(bound.session, "accept_callback_settlement", None)
        ):
            raise ValueError("function_tool_model_session_invalid")
        self._bound = bound
        self._connection = connection
        self._storage, self._history = bound._storage, bound._history
        bound.admission.require_model_session(
            connection=connection,
            transactions=None,
            storage=self._storage,
            expected_history=self._history,
            binding_digest=bound.identity.binding_digest,
            job_id=bound.identity.job_id,
            run_id=bound.identity.run_id,
            worker_generation=bound.identity.worker_generation_id,
        )
        self._require_policy_capture = self._storage is not None or model_policy is not None
        self._require_storage(phase)
        self._model_policy = self._captured_policy(phase)
        self._require_storage(phase)
        if model_policy is not None and model_policy != self._model_policy:
            raise ValueError("function_tool_model_policy_changed")
        if bound.custody._maximum_model_rounds != self._model_policy.policy.maximum_model_rounds:
            raise ValueError("function_tool_model_policy_changed")
        self._thread, self._busy, self._closed, self._calls = get_ident(), False, False, 0
        self._utc_now, self._monotonic_now = utc_now, monotonic_now
        self._last_monotonic = self._monotonic_now()
        self._deadline = deadline
        remaining = (tool_timestamp(deadline) - tool_timestamp(self._now())).total_seconds()
        if remaining <= 0 or not math.isfinite(self._last_monotonic):
            raise ValueError("function_tool_model_deadline_invalid")
        self._deadline_monotonic = self._last_monotonic + remaining
        self._prefix: tuple[Move, ...] = ()
        self._records: list[SequentialMoveRecord] = []

    def __repr__(self):
        return "<private function-tool model Moves>"

    def __reduce__(self):
        raise TypeError("function_tool_model_moves_are_nonserializable")

    def _require_storage(self, phase):
        if self._bound._storage is not self._storage or self._bound._history != self._history:
            raise ValueError("function_tool_model_storage_changed")
        self._storage.require_phase(phase)

    @contextmanager
    def _snapshot(self):
        """Lifecycle and rejection inspection; model start has no receipt read."""
        with self._storage.read("model_move_readback") as phase:
            self._require_storage(phase)
            yield phase
            self._require_storage(phase)

    def _captured_policy(self, phase):
        return phase.session.agent_run_policy.read_captured(
            run_id=self._bound.identity.run_id, require_capture=True
        )

    def _runtime(self, phase):
        session = phase.session
        return session.runtime_commands

    def _ledger(self, phase):
        self._require_storage(phase)
        return SequentialAgentModelFactLedgerAdapter(storage_phase=phase)

    def _now(self):
        value = self._utc_now()
        if type(value) is not datetime or value.tzinfo is not UTC or value.microsecond:
            raise ValueError("function_tool_model_clock_invalid")
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _clock(self):
        current = self._monotonic_now()
        now = self._now()
        if (
            type(current) not in (int, float)
            or not math.isfinite(current)
            or not self._last_monotonic <= current < self._deadline_monotonic
            or not tool_timestamp(now) < tool_timestamp(self._deadline)
        ):
            raise SequentialAgentModelCallbackUnavailable("unavailable")
        self._last_monotonic = current
        return now

    def invoke(
        self,
        *,
        layout: SequentialAgentResolvedModelLayout,
        generation: Mapping[str, Any],
        transcript: ToolTranscriptHandle,
    ) -> FunctionToolModelResult:
        if self._closed or self._busy or get_ident() != self._thread:
            self._closed = True
            raise SequentialAgentModelCallbackUnavailable("unavailable")
        self._busy = True
        try:
            self._model_policy.policy.require_permits(model_round_ordinal=self._calls + 1)
            self._clock()
            identity = self._bound.identity
            layout, generation = (
                validate_layout_for_identity(layout, identity),
                validate_generation(generation),
            )
            # Validate all host input before a Move or transcript release exists.
            self._bound.request(
                layout.text_inputs,
                self._bound.artifacts,
                generation,
                None,
                text_composition=layout.text_composition,
                instructions="\n\n".join(layout.instruction_texts)
                if layout.instruction_texts
                else None,
            )
            context = self._bound.context()
            move, prefix, parents, intent, started, steering_pending = self._start(layout, context)
            self._calls += 1

            def require_move(phase, expected):
                phase.require()
                self._require_storage(phase)
                if self._closed:
                    raise SequentialAgentModelCallbackUnavailable("unavailable")
                self._clock()
                self._require_snapshot(phase, prefix + (expected,), parents)

            def require_closed_current(
                *, read_steering_inputs=False, context_request=None, provider_entry=False
            ):
                if (
                    self._closed
                    or get_ident() != self._thread
                    or self._storage.history != self._history
                ):
                    raise SequentialAgentModelCallbackUnavailable("unavailable")
                self._clock()
                facts = self._bound._require_closed_currentness(
                    moves=prefix + (move,),
                    parents=parents,
                    model_policy=self._model_policy,
                    model_round_ordinal=self._calls,
                    read_steering_inputs=read_steering_inputs,
                    context_request=context_request,
                    provider_entry=provider_entry,
                )
                self._clock()
                return facts

            result = response = reason = callback_reason = None
            try:
                result, response, reason = self._bound.invoke_in_move(
                    move=move,
                    context=context,
                    layout=layout,
                    generation=generation,
                    transcript=transcript,
                    ordinal=self._calls,
                    now=self._clock(),
                    deadline=self._deadline,
                    require_move=require_move,
                    require_closed_current=require_closed_current,
                    steering_pending=steering_pending,
                )
            except (
                SequentialMoveOutcomeUnknown,
                TransactionOutcomeUnknownError,
                TransactionCommittedCleanupError,
            ):
                raise
            except ContextBudgetError:
                reason = MODEL_CONTEXT_PREPARATION_FAILED_REASON
            except FunctionToolAdmissionError as error:
                callback_reason = _admission_failure_reason(error)
                reason = MODEL_INVOCATION_RECORD_FAILED_REASON
            except SequentialAgentModelCallbackUnavailable as error:
                callback_reason = error.reason_code
                reason = MODEL_INVOCATION_RECORD_FAILED_REASON
            except Exception:
                # The effect membrane returns only known failure or explicitly
                # unknown outcome. Failures outside it have dispatched no call.
                reason = MODEL_INVOCATION_RECORD_FAILED_REASON
            terminal = self._settle(
                move, prefix, parents, context, started, intent, result, response, reason
            )
            self._prefix = prefix + (terminal,)
            if response is None:
                raise SequentialAgentModelCallbackUnavailable(
                    callback_reason
                    or (
                        result.invocation_state
                        if result is not None
                        and result.invocation_state in {"provider_failed", "response_invalid"}
                        else "unavailable"
                    )
                )
            self._clock()
            accepted = self._bound.session.accept_callback_settlement(
                role=SequentialMoveRole.MODEL_INFERENCE,
                callback_ordinal=terminal.sequence,
                move=terminal,
            )
            if accepted is not True or self._closed:
                raise SequentialAgentModelCallbackUnavailable("unavailable")
            return FunctionToolModelResult(terminal, response)
        except (
            SequentialMoveOutcomeUnknown,
            TransactionOutcomeUnknownError,
            TransactionCommittedCleanupError,
        ):
            self.close()
            raise SequentialMoveOutcomeUnknown("function_tool_model_outcome_unknown") from None
        except SequentialAgentModelCallbackUnavailable:
            self.close()
            raise
        except Exception:
            self.close()
            raise SequentialAgentModelCallbackUnavailable("unavailable") from None
        except BaseException:
            self.close()
            raise
        finally:
            self._busy = False

    def _start(self, layout, context):
        """Check and claim in the same serialized writer for every Run profile."""
        from .model_claim_inputs import capture_claim_inputs, owned_claim_inputs

        captured_inputs = capture_claim_inputs(self._bound)
        phase = None
        try:
            with (
                self._storage.model_start_writer() as phase,
                owned_claim_inputs(captured_inputs, phase) as claim_inputs,
            ):
                self._require_storage(phase)
                self._bound.require_current(phase)
                identity = self._bound.identity
                revision = self._bound.session.require_callback_delegation_revision(
                    run_id=identity.run_id,
                    delegation_id=identity.delegation_id,
                    delegation_scope_digest=identity.delegation_scope_digest,
                    binding_digest=identity.binding_digest,
                    worker_generation_id=identity.worker_generation_id,
                    storage_phase=phase,
                )
                identity = replace(identity, delegation_revision_at_admission=revision)
                facts = phase.session.prepare_function_tool_model_start(
                    job_id=identity.job_id,
                    run_id=identity.run_id,
                    delegation_id=identity.delegation_id,
                    scope=phase.scope,
                )
                delegation = facts.delegation
                if delegation is None or delegation.revision != revision:
                    raise ValueError("function_tool_model_delegation_changed")
                prefix = self._require_completed_prefix(phase, facts.prefix)
                parents = self._require_parent_values(facts.job, facts.run)
                captured = facts.captured_policy
                if captured != self._model_policy:
                    raise ValueError("function_tool_model_policy_changed")
                ordinal = 1 + sum(
                    item.move_type == AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
                    for item in prefix
                )
                if ordinal != self._calls + 1:
                    raise ValueError("function_tool_model_prefix_changed")
                captured.policy.require_permits(model_round_ordinal=ordinal)
                current_policy = facts.current_policy
                current_policy.policy.require_permits(model_round_ordinal=ordinal)
                steering_pending = self._bound.model_steering_pending(phase)
                if claim_inputs is not None:
                    claim_inputs.retire()
                command = FunctionToolModelStartCommand(
                    self._history,
                    *parents,
                    delegation,
                    prefix,
                    captured,
                    current_policy,
                    ordinal,
                    identity.agent_provider_plugin_id,
                    model_move_metadata(identity),
                    model_input_selection_fields(identity=identity, layout=layout),
                    model_inference_intent_fields(
                        identity=identity,
                        child_model_invocation_id=context.invocation_id,
                    ),
                    _started_event_payload(context),
                )
                self._require_start_lifetime(identity)
                result = self._storage.start_model_move(command, phase=phase)
                self._require_storage(phase)
        except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
            raise
        except Exception as error:
            if phase is not None:
                phase.require_rolled_back()
            if isinstance(error, SequentialAgentModelCallbackUnavailable):
                raise
            if isinstance(error, FunctionToolAdmissionError):
                raise SequentialAgentModelCallbackUnavailable(
                    _admission_failure_reason(error)
                ) from None
            raise SequentialAgentModelCallbackUnavailable("unavailable") from None
        return (*self._acknowledge_start(result, prefix, parents), steering_pending)

    def _require_start_lifetime(self, identity):
        """Original local guards after writer admission; no database callbacks."""
        self._clock()
        admission = self._bound.admission
        if admission._closed or admission._owner_thread != get_ident() or admission._checking:
            raise SequentialAgentModelCallbackUnavailable("unavailable")
        self._bound.custody.result_source_binding_digests()
        if self._bound._configured_profile is not None:
            self._bound._require_configured_model_identity()
        self._bound.prepared._require_loaded_route(self._bound.document, metadata_only=True)
        self._bound.session.require_model_start_lifetime(identity)

    def _read_receipt(
        self, move, prefix, parents, invocation_id, *, phase, settled=False, relation=None
    ):
        if self._bound._storage is not self._storage or self._bound._history != self._history:
            raise ValueError("function_tool_model_storage_changed")
        request = ModelMoveReceiptRequest(
            self._history,
            parents[0].id,
            parents[1].id,
            move.id,
            invocation_id,
            prefix + (move,),
            settled,
            relation,
        )
        facts = self._storage.inspect_model_move_receipt(request, phase=phase)
        if (
            self._bound._storage is not self._storage
            or self._bound._history != self._history
            or (facts.job, facts.run) != parents
            or facts.moves != request.expected_moves
        ):
            raise ValueError("function_tool_model_prefix_changed")
        return facts

    def _acknowledge_start(self, result, prefix, parents):
        """Validate the committed command result without opening another reader."""
        try:
            result.require_exact_result()
            move, selection, intent, started = (
                result.move,
                result.selection,
                result.intent,
                result.started,
            )
            if (
                result.command.prefix != prefix
                or (result.command.job, result.command.run) != parents
            ):
                raise ValueError("function_tool_model_start_receipt_invalid")
            self._records.append(
                SequentialMoveRecord(
                    callback_ordinal=move.sequence,
                    role=SequentialMoveRole.MODEL_INFERENCE,
                    move=move,
                    intent=SequentialMoveIntentEvidence(
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        intent_event_id=intent.id,
                        supporting_event_ids=(selection.id,),
                    ),
                )
            )
        except Exception:
            raise SequentialMoveOutcomeUnknown(
                "function_tool_model_start_result_unavailable"
            ) from None
        return move, prefix, parents, intent, started

    def _parents(self, phase):
        identity = self._bound.identity
        job, run = (
            phase.session.runtime.get_job(identity.job_id),
            phase.session.runtime.get_run(identity.run_id),
        )
        return self._require_parent_values(job, run)

    def _require_parent_values(self, job, run):
        if (
            job is None
            or run is None
            or run.job_id != job.id
            or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
            or job.state is not JobState.RUNNING
            or run.state is not RunState.RUNNING
        ):
            raise ValueError("function_tool_model_parents_invalid")
        return job, run

    def _completed_prefix(self, phase):
        moves = tuple(phase.session.runtime.list_moves_for_run(self._bound.identity.run_id))
        return self._require_completed_prefix(phase, moves)

    def _require_completed_prefix(self, phase, moves):
        move_types = MOVE_TYPES
        if self._bound.identity.execution_profile in {
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        }:
            move_types = (*move_types, COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE)
        if moves[: len(self._prefix)] != self._prefix:
            raise ValueError("function_tool_model_prefix_changed")
        identities = tuple(
            move.payload["invocation_id"]
            for move in moves
            if move.move_type == TOOL_INVOCATION_MOVE_TYPE
        )
        get_many = getattr(phase.session.tool_invocations, "get_many", None) if identities else None
        records = None
        if callable(get_many):
            acquired = get_many(identities)
            if type(acquired) is not tuple or len(acquired) != len(identities):
                raise ValueError("function_tool_model_tool_prefix_invalid")
            records = iter(acquired)
        for ordinal, move in enumerate(moves, 1):
            if move.sequence != ordinal or move.state is not MoveState.COMPLETED:
                raise ValueError("function_tool_model_prefix_incomplete")
            if move.move_type == TOOL_INVOCATION_MOVE_TYPE:
                record = (
                    next(records)
                    if records is not None
                    else phase.session.tool_invocations.get(move.payload["invocation_id"])
                )
                if (
                    record is None
                    or record.settlement is None
                    or record.reservation.payload["invocation_id"] != move.payload["invocation_id"]
                    or record.reservation.payload["move_id"] != move.id
                    or record.reservation.approval.payload["run_id"] != self._bound.identity.run_id
                    or record.reservation.approval.payload["job_id"] != self._bound.identity.job_id
                    or record.reservation.approval.payload["worker_generation"]
                    != self._bound.identity.worker_generation_id
                    or record.reservation.approval.payload["saved_profile_tool_binding_set_digest"]
                    != self._bound.document.function_tool_bindings.digest
                ):
                    raise ValueError("function_tool_model_tool_prefix_invalid")
            elif (
                move.move_type not in move_types
                or move.payload.get("binding_digest") != self._bound.identity.binding_digest
                or move.payload.get("execution_profile") != self._bound.identity.execution_profile
            ):
                raise ValueError("function_tool_model_role_prefix_invalid")
        return moves

    def _require_snapshot(self, phase, moves, parents):
        if (
            self._parents(phase) != parents
            or tuple(phase.session.runtime.list_moves_for_run(self._bound.identity.run_id)) != moves
        ):
            raise ValueError("function_tool_model_prefix_changed")

    def _settlement_writes(
        self, phase, move, prefix, parents, context, started, intent, result, response, reason
    ):
        apply = getattr(phase.session, "apply_function_tool_model_settlement", None)
        if response is not None and result is not None and started is not None and callable(apply):
            metadata = terminal_metadata_from_result(result, terminal_reason=reason)
            if metadata.terminal_state == "completed":
                command = FunctionToolModelSettlementCommand(
                    history=self._history,
                    job=parents[0],
                    run=parents[1],
                    prefix=prefix + (move,),
                    actor_id=context.caller_plugin_id,
                    intent_id=intent.id,
                    started_id=started.id,
                    terminal_payload=_terminal_event_payload(
                        context=context,
                        terminal_state=metadata.terminal_state,
                        terminal_reason=metadata.terminal_reason,
                        provider_error_type=metadata.provider_error_type,
                        provider_error_reason=metadata.provider_error_reason,
                        response_error=metadata.response_error,
                    ),
                    trace_payload=trace_payload_from_result(result),
                )
                settled = apply(command, scope=phase.scope)
                if settled is not None:
                    if (
                        type(settled) is not FunctionToolModelSettlementResult
                        or settled.command is not command
                    ):
                        raise ValueError("function_tool_model_settlement_command_invalid")
                    self._require_storage(phase)
                    return settled.move, (settled.terminal, settled.trace), settled.relation
        # Only a pre-write decline takes the ordinary path. A failed or uncertain
        # command is never retried, and substituted participants keep their guards.
        self._require_snapshot(phase, prefix + (move,), parents)
        events, relation = (), None
        if started is not None:
            metadata = (
                terminal_metadata_from_result(result, terminal_reason=reason)
                if result is not None
                else ModelInvocationTerminalMetadata(
                    "failed",
                    reason or MODEL_INVOCATION_RECORD_FAILED_REASON,
                    None,
                    None,
                    None,
                )
            )
            event = record_model_invocation_terminal_event_in_current_transaction(
                events=self._ledger(phase),
                context=context,
                terminal_state=metadata.terminal_state,
                terminal_reason=metadata.terminal_reason,
                provider_error_type=metadata.provider_error_type,
                provider_error_reason=metadata.provider_error_reason,
                response_error=metadata.response_error,
            )
            events = (event,)
        if result is not None or started is not None:
            # A known rejection before provider dispatch still closes
            # the admitted child with its exact trace identity. Do not
            # weaken inspection's terminal/trace pairing requirement.
            payload = (
                trace_payload_from_result(result)
                if result is not None
                else (
                    capability_invocation_trace_payload(
                        invocation_id=context.invocation_id,
                        command_name=context.command_name,
                        command_origin=context.command_origin,
                        caller_plugin_id=context.caller_plugin_id,
                        capability_name="model.infer",
                        requested_provider_id=context.selected_provider_id,
                        selected_provider_id=context.selected_provider_id,
                        selected_provider_plugin_id=context.selected_provider_plugin_id,
                        selected_capability_name="model.infer",
                        selected_risk_class="high",
                        invocation_state="unavailable",
                        invocation_reason=reason or MODEL_INVOCATION_RECORD_FAILED_REASON,
                        provider_error_type=None,
                        provider_error_reason=None,
                        response_error=None,
                    )
                )
            )
            trace = phase.session.events.append_in_current_transaction(
                scope=phase.scope,
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=context.caller_plugin_id,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload=payload,
            )
            events += (trace,)
        if response is not None:
            if started is None or len(events) != 2:
                raise ValueError
            participants = agent_run_model_inference_relation_participants(
                move_id=move.id,
                model_inference_intent_event_id=intent.id,
                model_invocation_started_event_id=started.id,
                model_invocation_terminal_event_id=events[0].id,
                model_inference_trace_event_id=events[1].id,
            )
            require_relation_targets_unused(self._ledger(phase), participants)
            relation = self._ledger(phase).create_relation_in_current_transaction(
                scope=phase.scope,
                relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                participants=participants,
                actor_id=context.caller_plugin_id,
            )
        terminal = self._runtime(phase).transition_move_in_current_transaction(
            scope=phase.scope,
            move_id=move.id,
            state=MoveState.COMPLETED if response is not None else MoveState.FAILED,
            actor_id=context.caller_plugin_id,
        )
        return terminal, events, relation

    def _settle(self, move, prefix, parents, context, started, intent, result, response, reason):
        try:
            with self._storage.write("model_move_settle") as phase:
                scope = phase.scope
                self._require_storage(phase)
                terminal, events, relation = self._settlement_writes(
                    phase,
                    move,
                    prefix,
                    parents,
                    context,
                    started,
                    intent,
                    result,
                    response,
                    reason,
                )
                self._bound.record_context_use(
                    context, terminal=events[0] if events else None, phase=phase
                )
                self._require_storage(phase)
                checkpoint = phase.session.transactions.phase_checkpoint(scope)
                facts = self._read_receipt(
                    terminal,
                    prefix,
                    parents,
                    context.invocation_id,
                    phase=phase,
                    settled=True,
                    relation=relation,
                )
                expected_relations = () if relation is None else (relation,)
                if (
                    facts.started != (() if started is None else (started,))
                    or facts.terminal != events[:1]
                    or facts.trace != events[1:]
                    or any(values != expected_relations for _, _, values in facts.relations)
                ):
                    raise ValueError("function_tool_model_settlement_receipt_invalid")
                record = self._records[-1]
                if record.move != move or record.intent.intent_event_id != intent.id:
                    raise ValueError("function_tool_model_settlement_custody_changed")
                phase.session.transactions.require_phase_unchanged(scope, checkpoint)
            self._records[-1] = replace(
                record,
                move=terminal,
                terminal=SequentialMoveTerminalEvidence(
                    role=SequentialMoveRole.MODEL_INFERENCE,
                    terminal_event_ids=tuple(event.id for event in events),
                    relation_id=None if relation is None else relation.id,
                ),
            )
            return terminal
        except Exception:
            raise SequentialMoveOutcomeUnknown(
                "function_tool_model_settlement_readback_unknown"
            ) from None

    def close(self):
        self._closed = True
        if get_ident() == self._thread:
            self._bound.custody.close()
            if self._bound.artifact_custody is not None:
                self._bound.artifact_custody.close()


def _admission_failure_reason(error: FunctionToolAdmissionError) -> str:
    # An unavailable observation is not an observed grant denial.
    return (
        "authority_denied"
        if error.args
        in (
            ("tool_scoped_grant_required",),
            ("tool_scoped_grant_invalid",),
        )
        else "unavailable"
    )
