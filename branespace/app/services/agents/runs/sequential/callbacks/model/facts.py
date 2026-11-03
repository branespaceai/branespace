"""Model-specific T1/effect/T2 facts for one ADR-123 sequential Move."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from branespace.app.services.agents.debugging.values import capture_model_input
from branespace.app.services.agents.runs.core.model_child import validate_model_result
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.governance.capabilities.invocation_traces.commands import (
    trace_payload_from_result,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_typed_model_inference_provider,
)
from branespace.app.services.models.inference.bound_invocations import (
    _CurrentInferenceChildState,
    _event_context,
    _exact_grant_state,
    _host_authored_request,
    _inspect_current_inference_child,
    _prepared_child_invocation,
    _replace_runtime,
    _validated_provider_response,
)
from branespace.app.services.models.inference.invocation_events import (
    ModelInvocationEventContext,
    record_model_invocation_started_event,
    record_model_invocation_terminal_event_in_current_transaction,
    terminal_metadata_from_result,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialContractValidationError,
    AgentRunSequentialModelCallbackResult,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.models.model_inference import (
    ModelInferenceResponse,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentModelFactsLedger,
    SequentialAgentResolvedModelLayout,
    SequentialBoundModelEffectCustody,
    SequentialBoundModelSessionCustody,
    model_inference_intent_payload,
    model_input_selection_payload,
    require_running_model_move,
)

_MODEL_CALLBACK_RESULT_MAX_CANONICAL_BYTES = 2_097_152
_SESSION_FAILURE_REASONS = frozenset(
    {
        "cancelled",
        "authority_denied",
        "binding_changed",
        "unavailable",
        "outcome_unknown",
    }
)
_MODEL_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


@dataclass(frozen=True, slots=True, repr=False)
class KnownModelEffect:
    """Private child facts and transient provider-free value for one known effect."""

    move_id: str
    callback_ordinal: int
    intent_event_id: str
    callback_error_reason: str | None
    terminal_reason: str | None
    event_context: ModelInvocationEventContext
    started_event: Event | None
    provider_result: CapabilityProviderInvocationResult | None = field(repr=False)
    callback_result: AgentRunSequentialModelCallbackResult | None = field(repr=False)


class SequentialModelMoveFacts:
    """One callback-affine implementation of the lifecycle model-facts protocol."""

    __slots__ = (
        "_captured_intent",
        "_captured_selection",
        "_captured_terminal",
        "_custody",
        "_event_context",
        "_generation",
        "_identity",
        "_layout",
        "_ledger",
        "_storage",
        "_ledger_for_phase",
        "_prepared",
        "_request",
        "_session",
        "_model_input_capture",
        "_capture_profile",
        "_context_prepared",
        "_context_journal",
        "_context_connection",
        "_retained_context",
        "_own_runtime",
    )

    def __init__(
        self,
        *,
        identity: SequentialAgentModelCallbackIdentity,
        custody: SequentialBoundModelEffectCustody,
        session: SequentialBoundModelSessionCustody,
        ledger: SequentialAgentModelFactsLedger,
        layout: SequentialAgentResolvedModelLayout,
        generation: Mapping[str, Any],
        model_input_capture=None,
        capture_profile=None,
        retained_context=None,
        _own_runtime,
        storage=None,
        ledger_for_phase=None,
    ) -> None:
        self._own_runtime = _own_runtime
        self._storage, self._ledger_for_phase = storage, ledger_for_phase
        if storage is not None and (ledger is not None or not callable(ledger_for_phase)):
            raise TypeError("model facts require one explicit phase ledger factory.")
        current = _inspect_current_inference_child(
            app_home=custody.app_home,
            plugin_source_roots=custody.plugin_source_roots,
            child=custody.child,
            _own_runtime=self._own_runtime,
        )
        if current.state is not _CurrentInferenceChildState.READY:
            raise SequentialAgentModelCallbackUnavailable(
                "authority_denied"
                if current.state is _CurrentInferenceChildState.DENIED
                else "unavailable"
            )
        request = _host_authored_request(
            child=custody.child,
            text_inputs=layout.text_inputs,
            artifact_inputs=custody.artifact_inputs,
            max_output_tokens=generation.get("max_output_tokens"),
        )
        prepared = _prepared_child_invocation(
            app_home=custody.app_home,
            plugin_source_roots=custody.plugin_source_roots,
            runtime=current.runtime,
            child=custody.child,
            request=request,
            command_origin=identity.command_origin,
            vault=custody.vault,
        )
        self._context_prepared = self._context_journal = self._context_connection = None
        self._retained_context = retained_context
        self._identity = identity
        self._custody = custody
        self._session = session
        self._ledger = ledger
        self._layout = layout
        self._generation = generation
        self._model_input_capture, self._capture_profile = model_input_capture, capture_profile
        self._prepared = prepared
        self._request = request
        self._event_context = _event_context(
            request_envelope=prepared.request_envelope,
            child=custody.child,
        )
        self._captured_selection: Event | None = None
        self._captured_intent: Event | None = None
        self._captured_terminal: tuple[Event, ...] = ()

    def append_model_inference_intent_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
        storage_phase=None,
    ) -> SequentialMoveIntentEvidence:
        ledger = self._phase_ledger(storage_phase, scope=scope)
        ledger.require_active(scope)
        require_running_model_move(
            move,
            identity=self._identity,
            callback_ordinal=callback_ordinal,
        )
        selection = ledger.append(
            event_type=SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
            actor_id=self._identity.agent_provider_plugin_id,
            source=AGENT_RUN_EVENT_SOURCE,
            payload=model_input_selection_payload(
                identity=self._identity,
                move=move,
                layout=self._layout,
            ),
        )
        intent = ledger.append(
            event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            actor_id=self._identity.agent_provider_plugin_id,
            source=AGENT_RUN_EVENT_SOURCE,
            payload=model_inference_intent_payload(
                identity=self._identity,
                move=move,
                child_model_invocation_id=self._event_context.invocation_id,
                selection_event_id=selection.id,
            ),
        )
        self._captured_selection = selection
        self._captured_intent = intent
        return SequentialMoveIntentEvidence(
            role=SequentialMoveRole.MODEL_INFERENCE,
            intent_event_id=intent.id,
            supporting_event_ids=(selection.id,),
        )

    def require_model_inference_intent_readback(
        self,
        *,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
        storage_phase=None,
    ) -> None:
        ledger = self._phase_ledger(storage_phase)
        selection = self._captured_selection
        intent = self._captured_intent
        if (
            type(selection) is not Event
            or type(intent) is not Event
            or evidence.role is not SequentialMoveRole.MODEL_INFERENCE
            or evidence.supporting_event_ids != (selection.id,)
            or evidence.intent_event_id != intent.id
            or not selection.sequence < intent.sequence
            or ledger.get_event(selection.id) != selection
            or ledger.get_event(intent.id) != intent
            or matching_events(
                ledger,
                event_types=(SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,),
                move_id=move.id,
            )
            != (selection,)
            or matching_events(
                ledger,
                event_types=(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,),
                move_id=move.id,
            )
            != (intent,)
        ):
            raise SequentialMoveOutcomeUnknown("sequential model T1 readback is uncertain.")

    def execute_effect(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[KnownModelEffect]:
        if (
            self._captured_intent is None
            or intent.intent_event_id != self._captured_intent.id
            or move.state is not MoveState.RUNNING
        ):
            raise SequentialMoveOutcomeUnknown("sequential model effect custody is uncertain.")
        try:
            started = record_model_invocation_started_event(
                app_home=self._custody.app_home,
                context=self._event_context,
                runtime_snapshot=self._prepared.runtime_loading_result,
            )
        except (TransactionOutcomeUnknownError, TransactionCommittedCleanupError) as exc:
            raise SequentialMoveOutcomeUnknown(
                "sequential model started fact is uncertain."
            ) from exc
        except Exception:
            return self._failed_effect(
                move=move,
                intent=intent,
                reason="unavailable",
                started=None,
            )

        current = _inspect_current_inference_child(
            app_home=self._custody.app_home,
            plugin_source_roots=self._custody.plugin_source_roots,
            child=self._custody.child,
            _own_runtime=self._own_runtime,
        )
        if current.state is not _CurrentInferenceChildState.READY:
            return self._failed_effect(
                move=move,
                intent=intent,
                reason=(
                    "authority_denied"
                    if current.state is _CurrentInferenceChildState.DENIED
                    else "unavailable"
                ),
                started=started,
            )
        session_state = self._session_currentness(move)
        if session_state is not None:
            if session_state not in _SESSION_FAILURE_REASONS:
                session_state = "unavailable"
            if session_state == "outcome_unknown":
                raise SequentialMoveOutcomeUnknown(
                    "sequential model session currentness is uncertain."
                )
            return self._failed_effect(
                move=move,
                intent=intent,
                reason=session_state,
                started=started,
            )
        current = _inspect_current_inference_child(
            app_home=self._custody.app_home,
            plugin_source_roots=self._custody.plugin_source_roots,
            child=self._custody.child,
            _own_runtime=self._own_runtime,
        )
        if current.state is not _CurrentInferenceChildState.READY:
            return self._failed_effect(
                move=move,
                intent=intent,
                reason=(
                    "authority_denied"
                    if current.state is _CurrentInferenceChildState.DENIED
                    else "unavailable"
                ),
                started=started,
            )
        grant_state = _exact_grant_state(
            app_home=self._custody.app_home,
            child=self._custody.child,
            runtime_snapshot=current.runtime,
        )
        if grant_state is not _CurrentInferenceChildState.READY:
            return self._failed_effect(
                move=move,
                intent=intent,
                reason=(
                    "authority_denied"
                    if grant_state is _CurrentInferenceChildState.DENIED
                    else "unavailable"
                ),
                started=started,
            )
        try:
            self._prepare_context(move, current.runtime)
        except Exception as exc:
            from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown

            if isinstance(exc, (CompactionOutcomeUnknown, TransactionOutcomeUnknownError)):
                raise SequentialMoveOutcomeUnknown("summary model outcome is uncertain") from exc
            return self._failed_effect(
                move=move, intent=intent, reason="unavailable", started=started
            )
        try:
            raw_result = _invoke_typed_model_inference_provider(
                _replace_runtime(self._prepared, runtime=current.runtime),
                expected_command_origin=self._identity.command_origin,
                expected_authority_scope=self._custody.child.authority_scope,
                native_model_request=(
                    None
                    if self._context_prepared is None
                    else self._context_prepared.native_request
                ),
                operation_authority_guard=(
                    None
                    if self._context_prepared is None
                    else self._context_prepared.require_dispatch
                ),
                connection_record_validator=self._context_connection,
                before_provider_dispatch=lambda: capture_model_input(
                    self._model_input_capture,
                    profile=self._capture_profile,
                    identity=self._identity,
                    move=move,
                    request=self._request.payload,
                    layout=self._layout,
                    request_schema_id=self._event_context.request_schema_id,
                    model_contract_id=self._custody.child.provider_contract.contract_id,
                    model_contract_digest=self._custody.child.provider_contract.contract_digest,
                ),
            )
        except Exception as exc:
            raise SequentialMoveOutcomeUnknown(
                "sequential model provider outcome is uncertain."
            ) from exc
        return self._classify_provider_result(
            move=move,
            intent=intent,
            started=started,
            raw_result=raw_result,
        )

    def _prepare_context(self, move, runtime):
        source = self._custody.conversation_source
        if source is None:
            return
        from branespace.app.services.models.context.agent_layout import AgentContextLayout
        from branespace.app.services.models.context.composition import prepare_conversation_request
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown
        from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope

        def current():
            state = self._session_currentness(move)
            if state == "outcome_unknown":
                raise CompactionOutcomeUnknown("model session outcome is uncertain")
            if state is not None:
                raise ContextBudgetError("model session changed")
            observed = _inspect_current_inference_child(
                app_home=self._custody.app_home,
                plugin_source_roots=self._custody.plugin_source_roots,
                child=self._custody.child,
                _own_runtime=self._own_runtime,
            )
            if (
                observed.state is not _CurrentInferenceChildState.READY
                or _exact_grant_state(
                    app_home=self._custody.app_home,
                    child=self._custody.child,
                    runtime_snapshot=observed.runtime,
                )
                is not _CurrentInferenceChildState.READY
            ):
                raise ContextBudgetError("model authority changed")

        layout = AgentContextLayout.capture(
            source=source,
            layout=self._layout,
            build_request=lambda texts: _host_authored_request(
                child=self._custody.child,
                text_inputs=texts,
                artifact_inputs=self._custody.artifact_inputs,
                max_output_tokens=self._generation.get("max_output_tokens"),
            ),
        )
        import json

        exchange = tuple(
            entry
            for _, text in self._layout.settled_results
            for entry in json.loads(text)["tool_exchange"]
        )
        retained = self._retained_context
        native, journal, connection = prepare_conversation_request(
            layout=layout,
            home=self._custody.app_home,
            roots=self._custody.plugin_source_roots,
            runtime=runtime,
            request=self._prepared.request_envelope,
            model_scope=self._custody.child.authority_scope,
            require_model_current=current,
            vault=self._custody.vault,
            retain_sources=None
            if not exchange
            else lambda require_authority: retained.units(
                exchange,
                disclosure_move_id=move.id,
                disclosure_invocation_id=self._event_context.invocation_id,
                require_authority=require_authority,
            ),
            usage_scope=AgentRunStatsScope(
                self._identity.invocation_id, self._identity.job_id, self._identity.run_id
            ),
        )
        request = type(self._request)(native.payload)
        self._prepared = _prepared_child_invocation(
            app_home=self._custody.app_home,
            plugin_source_roots=self._custody.plugin_source_roots,
            runtime=runtime,
            child=self._custody.child,
            request=request,
            command_origin=self._identity.command_origin,
            vault=self._custody.vault,
            invocation_id=self._event_context.invocation_id,
        )
        self._request = request
        self._context_prepared, self._context_journal, self._context_connection = (
            native,
            journal,
            connection,
        )

    def record_context_use(self):
        if self._context_prepared is not None and self._captured_terminal:
            try:
                self._context_journal.record_model_use(
                    self._context_prepared, self._captured_terminal[0]
                )
            except Exception as exc:
                # The model already completed. Losing its lineage receipt cannot
                # turn this into a known pre-effect failure that permits replay.
                raise SequentialMoveOutcomeUnknown("context_model_lineage_unknown") from exc

    def append_model_inference_terminal_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        storage_phase=None,
    ) -> SequentialMoveTerminalEvidence:
        ledger = self._phase_ledger(storage_phase, scope=scope)
        ledger.require_active(scope)
        known = require_known_effect(effect, move=move, intent=intent)
        terminal_events: tuple[Event, ...] = ()
        if known.provider_result is not None:
            metadata = terminal_metadata_from_result(
                known.provider_result,
                terminal_reason=known.terminal_reason,
            )
            terminal = record_model_invocation_terminal_event_in_current_transaction(
                events=ledger,
                context=known.event_context,
                terminal_state=metadata.terminal_state,
                terminal_reason=metadata.terminal_reason,
                provider_error_type=metadata.provider_error_type,
                provider_error_reason=metadata.provider_error_reason,
                response_error=metadata.response_error,
            )
            trace = ledger.append(
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=self._identity.agent_provider_plugin_id,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload=trace_payload_from_result(known.provider_result),
            )
            terminal_events = (terminal, trace)

        relation: Relation | None = None
        if effect.terminal_state is MoveState.COMPLETED:
            if known.started_event is None or len(terminal_events) != 2:
                raise ValueError("successful model effect lacks exact child facts.")
            participants = agent_run_model_inference_relation_participants(
                move_id=move.id,
                model_inference_intent_event_id=intent.intent_event_id,
                model_invocation_started_event_id=known.started_event.id,
                model_invocation_terminal_event_id=terminal_events[0].id,
                model_inference_trace_event_id=terminal_events[1].id,
            )
            require_relation_targets_unused(ledger, participants)
            relation = ledger.create_relation_in_current_transaction(
                scope=scope,
                relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                participants=participants,
                actor_id=self._identity.agent_provider_plugin_id,
            )
        self._captured_terminal = terminal_events
        return SequentialMoveTerminalEvidence(
            role=SequentialMoveRole.MODEL_INFERENCE,
            terminal_event_ids=tuple(event.id for event in terminal_events),
            relation_id=None if relation is None else relation.id,
        )

    def require_model_inference_terminal_readback(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
        storage_phase=None,
    ) -> None:
        ledger = self._phase_ledger(storage_phase)
        known = require_known_effect(effect, move=move, intent=intent)
        events = self._captured_terminal
        if terminal.terminal_event_ids != tuple(event.id for event in events) or any(
            ledger.get_event(event.id) != event for event in events
        ):
            raise SequentialMoveOutcomeUnknown("sequential model T2 event readback is uncertain.")
        child_terminal = matching_events(
            ledger,
            event_types=_MODEL_TERMINAL_EVENT_TYPES,
            child_invocation_id=self._event_context.invocation_id,
        )
        if child_terminal != events[:1]:
            raise SequentialMoveOutcomeUnknown(
                "sequential model terminal cardinality is uncertain."
            )
        started_matches = matching_events(
            ledger,
            event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            child_invocation_id=self._event_context.invocation_id,
        )
        trace_matches = matching_events(
            ledger,
            event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
            child_invocation_id=self._event_context.invocation_id,
        )
        if (
            (known.started_event is None and started_matches)
            or (
                known.started_event is not None
                and (
                    started_matches != (known.started_event,)
                    or ledger.get_event(known.started_event.id) != known.started_event
                )
            )
            or trace_matches != events[1:]
        ):
            raise SequentialMoveOutcomeUnknown("sequential model child cardinality is uncertain.")
        relation_matches = ledger.list_relations_for_target_by_types(
            target_type="move",
            target_id=move.id,
            relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
            limit=2,
        )
        if effect.terminal_state is MoveState.FAILED:
            if terminal.relation_id is not None or relation_matches:
                raise SequentialMoveOutcomeUnknown("failed model Move gained a relation.")
            return
        if (
            known.started_event is None
            or len(events) != 2
            or terminal.relation_id is None
            or len(relation_matches) != 1
            or relation_matches[0].id != terminal.relation_id
            or ledger.get_relation(terminal.relation_id) != relation_matches[0]
            or relation_matches[0].participants
            != agent_run_model_inference_relation_participants(
                move_id=move.id,
                model_inference_intent_event_id=intent.intent_event_id,
                model_invocation_started_event_id=known.started_event.id,
                model_invocation_terminal_event_id=events[0].id,
                model_inference_trace_event_id=events[1].id,
            )
        ):
            raise SequentialMoveOutcomeUnknown("sequential model relation readback is uncertain.")
        for participant in relation_matches[0].participants:
            if (
                ledger.list_relations_for_target_by_types(
                    target_type=participant.target_type.value,
                    target_id=participant.target_id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=2,
                )
                != relation_matches
            ):
                raise SequentialMoveOutcomeUnknown(
                    "sequential model relation target readback is uncertain."
                )

    def _phase_ledger(self, storage_phase, *, scope=None):
        if self._storage is None:
            if storage_phase is not None:
                raise ValueError("legacy model facts cannot borrow another storage phase.")
            return self._ledger
        if scope is None:
            self._storage.require_phase(storage_phase)
        else:
            self._storage.require_phase(storage_phase, scope=scope)
        from .ledger import SequentialAgentModelFactLedgerAdapter

        ledger = self._ledger_for_phase(storage_phase)
        if type(ledger) is not SequentialAgentModelFactLedgerAdapter:
            raise TypeError("model fact ledger must bind the exact callback phase.")
        ledger.require_phase(storage_phase)
        return ledger

    def _session_currentness(self, move):
        values = dict(
            run_id=self._identity.run_id,
            move_id=move.id,
            callback_ordinal=move.sequence,
            binding_digest=self._identity.binding_digest,
            worker_generation_id=self._identity.worker_generation_id,
        )
        if self._storage is None:
            return self._session.model_effect_currentness(**values)
        with self._storage.read("sequential_model_effect_current") as storage_phase:
            return self._session.model_effect_currentness(**values, storage_phase=storage_phase)

    def _failed_effect(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        reason: str,
        started: Event | None,
        provider_result: CapabilityProviderInvocationResult | None = None,
        terminal_reason: str | None = None,
    ) -> SequentialMoveEffect[KnownModelEffect]:
        return SequentialMoveEffect(
            terminal_state=MoveState.FAILED,
            value=KnownModelEffect(
                move_id=move.id,
                callback_ordinal=move.sequence,
                intent_event_id=intent.intent_event_id,
                callback_error_reason=reason,
                terminal_reason=terminal_reason,
                event_context=self._event_context,
                started_event=started,
                provider_result=provider_result,
                callback_result=None,
            ),
        )

    def _classify_provider_result(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        started: Event,
        raw_result: CapabilityProviderInvocationResult,
    ) -> SequentialMoveEffect[KnownModelEffect]:
        if type(raw_result) is not CapabilityProviderInvocationResult:
            return self._failed_effect(
                move=move,
                intent=intent,
                reason="unavailable",
                started=started,
            )
        if raw_result.invocation_state == "outcome_unknown":
            raise SequentialMoveOutcomeUnknown("sequential model provider outcome is uncertain.")
        result, terminal_reason = validate_model_result(raw_result)
        state, response, _trace_state = _validated_provider_response(
            result=result,
            request_schema_id=self._event_context.request_schema_id,
            request=self._request,
        )
        if state == "outcome_unknown":
            raise SequentialMoveOutcomeUnknown("sequential model provider outcome is uncertain.")
        if state == "response_invalid" and result.invocation_state != "response_invalid":
            result, terminal_reason = validate_model_result(
                replace(
                    result,
                    invocation_state="response_invalid",
                    response_envelope=None,
                )
            )
            state = "response_invalid"
        if state == "succeeded" and type(response) is ModelInferenceResponse:
            try:
                callback_result = AgentRunSequentialModelCallbackResult(
                    {
                        "schema_id": "agent.run.sequential.model_callback_result.v1",
                        "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
                        "output": response.payload["output"],
                        "stop_reason": response.payload.get("stop_reason"),
                    }
                )
            except AgentRunSequentialContractValidationError:
                result, terminal_reason = validate_model_result(
                    replace(
                        result,
                        invocation_state="response_invalid",
                        response_envelope=None,
                    )
                )
                state = "response_invalid"
                callback_result = None
            if (
                callback_result is not None
                and len(canonical_json_bytes(callback_result.payload))
                > _MODEL_CALLBACK_RESULT_MAX_CANONICAL_BYTES
            ):
                result, terminal_reason = validate_model_result(
                    replace(
                        result,
                        invocation_state="response_invalid",
                        response_envelope=None,
                    )
                )
                state = "response_invalid"
            elif callback_result is not None:
                return SequentialMoveEffect(
                    terminal_state=MoveState.COMPLETED,
                    value=KnownModelEffect(
                        move_id=move.id,
                        callback_ordinal=move.sequence,
                        intent_event_id=intent.intent_event_id,
                        callback_error_reason=None,
                        terminal_reason=terminal_reason,
                        event_context=self._event_context,
                        started_event=started,
                        provider_result=result,
                        callback_result=callback_result,
                    ),
                )
        if state in {"provider_failed", "response_invalid"}:
            return self._failed_effect(
                move=move,
                intent=intent,
                reason=state,
                started=started,
                provider_result=result,
                terminal_reason=terminal_reason,
            )
        return self._failed_effect(
            move=move,
            intent=intent,
            reason=(
                "authority_denied"
                if raw_result.invocation_state == "admission_denied"
                else "unavailable"
            ),
            started=started,
        )


def require_known_effect(
    effect: SequentialMoveEffect[Any],
    *,
    move: Move,
    intent: SequentialMoveIntentEvidence,
) -> KnownModelEffect:
    if type(effect) is not SequentialMoveEffect or type(effect.value) is not KnownModelEffect:
        raise TypeError("model effect is not exact.")
    known = effect.value
    if (
        known.move_id != move.id
        or known.callback_ordinal != move.sequence
        or known.intent_event_id != intent.intent_event_id
        or (effect.terminal_state is MoveState.COMPLETED) != (known.callback_result is not None)
    ):
        raise ValueError("model effect does not match its Move and intent.")
    return known


def matching_events(
    ledger: SequentialAgentModelFactsLedger,
    *,
    event_types: tuple[str, ...],
    move_id: str | None = None,
    child_invocation_id: str | None = None,
) -> tuple[Event, ...]:
    if move_id is None and child_invocation_id is None:
        raise ValueError("model fact correlation is required")
    # Acknowledgement requires exactly zero or one fact. Two witnesses prove
    # ambiguity; additional rows cannot restore uniqueness.
    return ledger.list_events_by_type(
        event_types=event_types, limit=2, move_id=move_id, invocation_id=child_invocation_id
    )


def require_relation_targets_unused(
    ledger: SequentialAgentModelFactsLedger,
    participants: Sequence[RelationParticipant],
) -> None:
    for participant in participants:
        if ledger.list_relations_for_target_by_types(
            target_type=participant.target_type.value,
            target_id=participant.target_id,
            relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
            limit=2,
        ):
            raise ValueError("model relation participant is already used.")


__all__ = ["KnownModelEffect", "SequentialModelMoveFacts"]
