from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.core.model_child import (
    validate_model_result,
)
from branespace.app.services.governance.capabilities.invocation_traces.commands import (
    trace_payload_from_result,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
)
from branespace.app.services.models.inference.commands import (
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.models.inference.invocation_events import (
    model_invocation_context_from_prepared,
    terminal_metadata_from_result,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JobState,
    Move,
    MoveState,
    RunState,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    ModelInferenceResponse,
)
from branespace.kernel.domain.substrate.branes import (
    RelationTargetType,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.system.agents.runs.dynamic_callbacks.controller import (
    DynamicAgentCallbackController,
    DynamicAgentCallbackResult,
)
from tests.system.agents.runs.dynamic_callbacks.operation import (
    DynamicAgentOperationPreparationDenied,
    PreparedDynamicAgentOperation,
    revalidate_dynamic_agent_operation,
)
from tests.system.agents.runs.dynamic_callbacks.proof_readback import (
    PROOF_COMPLETED_REASON,
    PROOF_COMPLETION_EVENT_TYPE,
    PROOF_EVENT_SOURCE,
    PROOF_FAILED_REASON,
    PROOF_FAILURE_EVENT_TYPE,
    PROOF_INTENT_EVENT_TYPE,
    PROOF_JOB_TYPE,
    PROOF_MOVE_TYPE,
    PROOF_OUTCOME_UNKNOWN_REASON,
    PROOF_RELATION_TYPE,
    PROOF_UNAVAILABLE_REASON,
    DynamicAgentProofChildAttempt,
    DynamicAgentProofInvocationResult,
    DynamicAgentProofKnownFailure,
    DynamicAgentProofLifecycle,
    DynamicAgentProofOutcomeUnknown,
    _DynamicAgentProofHostReadback,
    _proof_closure_payload,
    _proof_job_payload,
    _proof_relation_participants,
)

from .proof_events import (
    append_model_started_event,
    append_model_terminal_event,
    append_strict_event,
)

_MODEL_TERMINAL_STATES = frozenset({"succeeded", "provider_failed", "response_invalid"})

DynamicAgentProofFaultHook = Callable[[str, int | None], None]


class DynamicAgentProofHost(_DynamicAgentProofHostReadback):
    """Test-owned composition of existing Core primitives for one invocation."""

    __slots__ = (
        "_active_move",
        "_attempts",
        "_controller",
        "_fault_hook",
        "_fatal_state",
        "_prepared",
        "app_home",
        "lifecycle",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        prepared: PreparedDynamicAgentOperation,
        fault_hook: DynamicAgentProofFaultHook | None,
    ) -> None:
        self.app_home = app_home
        self._prepared = prepared
        self._fault_hook = fault_hook
        self._controller: DynamicAgentCallbackController | None = None
        self._active_move: Move | None = None
        self._attempts: list[DynamicAgentProofChildAttempt] = []
        self._fatal_state: str | None = None
        self.lifecycle: DynamicAgentProofLifecycle | None = None

    @property
    def attempts(self) -> tuple[DynamicAgentProofChildAttempt, ...]:
        return tuple(self._attempts)

    @property
    def fatal_state(self) -> str | None:
        return self._fatal_state

    def bind_controller(self, controller: DynamicAgentCallbackController) -> None:
        if self._controller is not None:
            raise RuntimeError("dynamic callback controller was already bound.")
        self._controller = controller

    def initialize(self) -> None:
        lifecycle: DynamicAgentProofLifecycle | None = None
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    job = runtime.create_job_in_current_transaction(
                        scope=scope,
                        job_type=PROOF_JOB_TYPE,
                        payload=_proof_job_payload(self._prepared),
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    runtime.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    run = runtime.create_run_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    runtime.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        state=RunState.RUNNING,
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    lifecycle = DynamicAgentProofLifecycle(job_id=job.id, run_id=run.id)
                    self._fault("initialize_body", None)
            except TransactionOutcomeUnknownError as exc:
                self.lifecycle = lifecycle
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                self.lifecycle = None
                raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON) from exc
        self.lifecycle = lifecycle
        if lifecycle is None:
            raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON)
        self._after_commit_fault("initialize_after_commit", None)
        try:
            self._readback_fault("initialize_readback", None)
            self._require_initialized_readback()
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc

    def host_callback(
        self,
        callback_ordinal: int,
        payload: Any,
    ) -> DynamicAgentCallbackResult:
        try:
            value = self._execute_callback(callback_ordinal, payload)
        except DynamicAgentProofOutcomeUnknown:
            self._fatal_state = "outcome_unknown"
            return DynamicAgentCallbackResult(
                callback_ordinal=callback_ordinal,
                value={"status": "outcome_unknown"},
                fatal=True,
            )
        except Exception:
            self._fatal_state = "failed"
            return DynamicAgentCallbackResult(
                callback_ordinal=callback_ordinal,
                value={"status": "failed"},
                fatal=True,
            )
        return DynamicAgentCallbackResult(
            callback_ordinal=callback_ordinal,
            value=value,
        )

    def finalize_success(self) -> None:
        lifecycle = self._required_lifecycle()
        self._require_completed_prefix()
        self._fault("before_finalization", None)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    events.append(
                        event_type=PROOF_COMPLETION_EVENT_TYPE,
                        actor_id=self._prepared.selection.agent_plugin_id,
                        source=PROOF_EVENT_SOURCE,
                        payload=_proof_closure_payload(
                            lifecycle,
                            reason=PROOF_COMPLETED_REASON,
                        ),
                    )
                    self._fault("completion_fact_body", None)
                    runtime.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=lifecycle.run_id,
                        state=RunState.COMPLETED,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("run_completion_body", None)
                    runtime.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=lifecycle.job_id,
                        state=JobState.COMPLETED,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("job_completion_body", None)
            except TransactionOutcomeUnknownError as exc:
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc
        self._after_commit_fault("success_after_commit", None)
        self._readback_fault("success_readback", None)
        self._require_terminal_readback(
            job_state=JobState.COMPLETED,
            run_state=RunState.COMPLETED,
            closure_event_type=PROOF_COMPLETION_EVENT_TYPE,
        )

    def finalize_failure(self) -> None:
        lifecycle = self._required_lifecycle()
        try:
            self._require_failure_prefix()
            with closing(connect_database(database_path(self.app_home))) as connection:
                runtime_store = SQLiteRuntimeStore(connection)
                events = SQLiteEventStore(connection)
                relations = SQLiteRelationStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                runtime = RuntimeService(
                    runtime=runtime_store,
                    events=events,
                    transactions=transactions,
                )
                branes = BraneRegistryService(
                    branes=SQLiteBraneStore(connection),
                    relations=relations,
                    events=events,
                    transactions=transactions,
                )
                scope: TransactionScope | None = None
                try:
                    with transactions.transaction() as scope:
                        run = runtime_store.get_run(lifecycle.run_id)
                        job = runtime_store.get_job(lifecycle.job_id)
                        prior_closures = events.list_events_by_type(
                            event_types=(
                                PROOF_COMPLETION_EVENT_TYPE,
                                PROOF_FAILURE_EVENT_TYPE,
                            )
                        )
                        if (
                            run is None
                            or job is None
                            or run.job_id != job.id
                            or run.state is not RunState.RUNNING
                            or job.state is not JobState.RUNNING
                            or any(
                                event.payload.get("job_id") == lifecycle.job_id
                                and event.payload.get("run_id") == lifecycle.run_id
                                for event in prior_closures
                            )
                        ):
                            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
                        active_move = (
                            None
                            if self._active_move is None
                            else runtime_store.get_move(self._active_move.id)
                        )
                        attempt = self._attempt_for_move(active_move)
                        existing_relation = (
                            ()
                            if active_move is None
                            else relations.list_relations_for_target_by_types(
                                target_type=RelationTargetType.MOVE.value,
                                target_id=active_move.id,
                                relation_types=(PROOF_RELATION_TYPE,),
                                limit=2,
                            )
                        )
                        if (
                            active_move is not None
                            and active_move.state is MoveState.RUNNING
                            and attempt is not None
                            and attempt.validated
                            and attempt.relation_id is None
                            and not existing_relation
                        ):
                            relation = branes.create_relation_in_current_transaction(
                                scope=scope,
                                relation_type=PROOF_RELATION_TYPE,
                                participants=_proof_relation_participants(attempt),
                                actor_id=self._prepared.selection.agent_plugin_id,
                            )
                            self._replace_attempt_relation(attempt, relation.id)
                            self._fault("failure_relation_body", active_move.sequence)
                        if active_move is not None and active_move.state is MoveState.RUNNING:
                            runtime.transition_move_in_current_transaction(
                                scope=scope,
                                move_id=active_move.id,
                                state=MoveState.FAILED,
                                actor_id=self._prepared.selection.agent_plugin_id,
                            )
                            self._fault("failure_move_body", active_move.sequence)
                        events.append(
                            event_type=PROOF_FAILURE_EVENT_TYPE,
                            actor_id=self._prepared.selection.agent_plugin_id,
                            source=PROOF_EVENT_SOURCE,
                            payload=_proof_closure_payload(
                                lifecycle,
                                reason=PROOF_FAILED_REASON,
                            ),
                        )
                        self._fault("failure_fact_body", None)
                        runtime.transition_run_in_current_transaction(
                            scope=scope,
                            run_id=run.id,
                            state=RunState.FAILED,
                            actor_id=self._prepared.selection.agent_plugin_id,
                        )
                        self._fault("failure_run_body", None)
                        runtime.transition_job_in_current_transaction(
                            scope=scope,
                            job_id=job.id,
                            state=JobState.FAILED,
                            actor_id=self._prepared.selection.agent_plugin_id,
                        )
                        self._fault("failure_job_body", None)
                except TransactionOutcomeUnknownError as exc:
                    raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
                except Exception as exc:
                    _require_confirmed_rollback(transactions, scope)
                    raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            self._after_commit_fault("failure_after_commit", None)
            self._readback_fault("failure_readback", None)
            self._require_failure_prefix()
            self._require_terminal_readback(
                job_state=JobState.FAILED,
                run_state=RunState.FAILED,
                closure_event_type=PROOF_FAILURE_EVENT_TYPE,
            )
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc

    def result(self, *, state: str, reason: str) -> DynamicAgentProofInvocationResult:
        lifecycle = self.lifecycle
        try:
            moves = self._read_moves() if lifecycle is not None else ()
        except Exception:
            if state not in {"outcome_unknown", "unavailable"}:
                raise
            moves = ()
        return DynamicAgentProofInvocationResult(
            app_home=self.app_home,
            invocation_state=state,
            invocation_reason=reason,
            job_id=None if lifecycle is None else lifecycle.job_id,
            run_id=None if lifecycle is None else lifecycle.run_id,
            move_ids=tuple(move.id for move in moves),
            completed_move_count=sum(move.state is MoveState.COMPLETED for move in moves),
        )

    def _execute_callback(
        self,
        callback_ordinal: int,
        payload: Any,
    ) -> Mapping[str, Any]:
        controller = self._required_controller()
        controller.revalidate_in_flight(callback_ordinal)
        self._fault("before_callback", callback_ordinal)
        controller.revalidate_in_flight(callback_ordinal)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )
        move = self._allocate_move(callback_ordinal)
        request_payload = _bound_model_request_payload(
            payload,
            model_id=self._prepared.selection.model_id,
        )
        controller.revalidate_in_flight(callback_ordinal)
        self._fault("after_move_started", callback_ordinal)
        controller.revalidate_in_flight(callback_ordinal)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )
        prepared_model = prepare_model_inference_provider_invocation(
            home=self.app_home,
            caller_plugin_id=self._prepared.selection.agent_plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=request_payload,
            provider_id=self._prepared.selection.model_provider_id,
            plugin_source_roots=(),
            runtime_loading_result=self._prepared.runtime_snapshot,
        )
        if prepared_model.preparation.preparation_state != "ready":
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        context = model_invocation_context_from_prepared(prepared_model)
        if context is None or context.invocation_id == "":
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        try:
            intent = append_strict_event(
                app_home=self.app_home,
                event_type=PROOF_INTENT_EVENT_TYPE,
                actor_id=self._prepared.selection.agent_plugin_id,
                source=PROOF_EVENT_SOURCE,
                payload={
                    "schema_version": 1,
                    "job_id": self._required_lifecycle().job_id,
                    "run_id": self._required_lifecycle().run_id,
                    "move_id": move.id,
                    "callback_ordinal": callback_ordinal,
                    "child_model_invocation_id": context.invocation_id,
                    "payload_persisted": False,
                    "response_data_persisted": False,
                },
            )
        except TransactionOutcomeUnknownError as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        except Exception as exc:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc
        controller.revalidate_in_flight(callback_ordinal)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )
        try:
            started = append_model_started_event(app_home=self.app_home, context=context)
        except TransactionOutcomeUnknownError as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        except Exception as exc:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc
        self._fault("before_provider", callback_ordinal)

        def pre_handler_check() -> str | None:
            try:
                controller.revalidate_in_flight(callback_ordinal)
                revalidate_dynamic_agent_operation(
                    app_home=self.app_home,
                    prepared=self._prepared,
                )
            except DynamicAgentOperationPreparationDenied as exc:
                return "unavailable" if exc.__cause__ is not None else "authority_denied"
            except Exception:
                return "unavailable"
            return None

        provider_result = _invoke_untyped_prepared_capability_provider(
            prepared_model,
            revalidate=False,
            pre_handler_check=pre_handler_check,
        )
        if provider_result.invocation_state not in _MODEL_TERMINAL_STATES:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        provider_result, terminal_reason = validate_model_result(provider_result)
        metadata = terminal_metadata_from_result(
            provider_result,
            terminal_reason=terminal_reason,
        )
        try:
            terminal = append_model_terminal_event(
                app_home=self.app_home,
                context=context,
                terminal_state=metadata.terminal_state,
                terminal_reason=metadata.terminal_reason,
                provider_error_type=metadata.provider_error_type,
                provider_error_reason=metadata.provider_error_reason,
                response_error=metadata.response_error,
            )
            trace = append_strict_event(
                app_home=self.app_home,
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=context.caller_plugin_id,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload=trace_payload_from_result(provider_result),
            )
        except TransactionOutcomeUnknownError as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        except Exception as exc:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        attempt = DynamicAgentProofChildAttempt(
            move=move,
            child_invocation_id=context.invocation_id,
            intent_event=intent,
            started_event=started,
            terminal_event=terminal,
            trace_event=trace,
            provider_result=provider_result,
        )
        self._attempts.append(attempt)
        self._fault("after_child_before_validation", callback_ordinal)
        self._require_exact_child_attempt(attempt)
        attempt = self._mark_attempt_validated(attempt)
        terminal_move_state = (
            MoveState.COMPLETED
            if provider_result.invocation_state == "succeeded"
            else MoveState.FAILED
        )
        self._relate_and_terminalize_move(
            attempt,
            terminal_move_state=terminal_move_state,
        )
        if terminal_move_state is MoveState.FAILED:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        return _sanitized_model_result(provider_result)

    def _allocate_move(self, callback_ordinal: int) -> Move:
        lifecycle = self._required_lifecycle()
        move: Move | None = None
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    job = runtime_store.get_job(lifecycle.job_id)
                    run = runtime_store.get_run(lifecycle.run_id)
                    if (
                        job is None
                        or run is None
                        or job.state is not JobState.RUNNING
                        or run.state is not RunState.RUNNING
                    ):
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    move = runtime.create_move_in_current_transaction(
                        scope=scope,
                        run_id=lifecycle.run_id,
                        move_type=PROOF_MOVE_TYPE,
                        payload={
                            "schema_version": 1,
                            "callback_ordinal": callback_ordinal,
                            "binding_digest": self._prepared.binding_digest,
                            "payload_persisted": False,
                            "response_data_persisted": False,
                        },
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    if move.sequence != callback_ordinal:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.RUNNING,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("move_allocation_body", callback_ordinal)
            except TransactionOutcomeUnknownError as exc:
                self._active_move = move
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                self._active_move = None
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        if move is None:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        self._active_move = move
        self._after_commit_fault("move_allocation_after_commit", callback_ordinal)
        try:
            self._readback_fault("move_allocation_readback", callback_ordinal)
            readback = self._read_move(move.id)
            if readback != replace(move, state=MoveState.RUNNING, updated_at=readback.updated_at):
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        return readback

    def _relate_and_terminalize_move(
        self,
        attempt: DynamicAgentProofChildAttempt,
        *,
        terminal_move_state: MoveState,
    ) -> None:
        relation_id: str | None = None
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            branes = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relations,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    move = runtime_store.get_move(attempt.move.id)
                    if move is None or move.state is not MoveState.RUNNING:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    existing = relations.list_relations_for_target_by_types(
                        target_type=RelationTargetType.MOVE.value,
                        target_id=move.id,
                        relation_types=(PROOF_RELATION_TYPE,),
                        limit=2,
                    )
                    if existing:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    relation = branes.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=PROOF_RELATION_TYPE,
                        participants=_proof_relation_participants(attempt),
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    relation_id = relation.id
                    self._fault("relation_body", move.sequence)
                    runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=terminal_move_state,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("move_transition_body", move.sequence)
            except TransactionOutcomeUnknownError as exc:
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        self._after_commit_fault("relation_after_commit", attempt.move.sequence)
        try:
            self._readback_fault("relation_readback", attempt.move.sequence)
            if relation_id is None:
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
            self._replace_attempt_relation(attempt, relation_id)
            self._require_relation_and_move_readback(
                attempt,
                relation_id=relation_id,
                terminal_move_state=terminal_move_state,
            )
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        self._active_move = None if terminal_move_state is MoveState.COMPLETED else attempt.move


def _bound_model_request_payload(payload: Any, *, model_id: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
    if "model" in payload:
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
    request_payload = dict(payload)
    request_payload["model"] = {"requested_model_id": model_id}
    return request_payload


def _sanitized_model_result(provider_result: Any) -> Mapping[str, Any]:
    response_envelope = provider_result.response_envelope
    if provider_result.invocation_state != "succeeded" or response_envelope is None:
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
    response = ModelInferenceResponse.from_payload(response_envelope.data)
    return freeze_json_like(
        {
            "status": "succeeded",
            "output": tuple(response.text_outputs),
            "stop_reason": response.payload.get("stop_reason"),
        }
    )


def _require_confirmed_rollback(
    transactions: SQLiteUnitOfWork,
    scope: TransactionScope | None,
) -> None:
    try:
        transactions.require_rolled_back(scope)
    except TransactionScopeError as exc:
        raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
