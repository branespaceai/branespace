"""One-Run ADR-123 just-in-time Memory/model/computer Move lifecycle custody."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from threading import RLock, get_ident
from typing import Any, NoReturn, final

from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.ports.substrate.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .lifecycle_types import (
    SEQUENTIAL_MOVE_LIFECYCLE_UNAVAILABLE_REASON,
    SEQUENTIAL_MOVE_OUTCOME_UNKNOWN_REASON,
    SequentialComputerArtifactAcquisitionExecutor,
    SequentialComputerArtifactAcquisitionMoveFacts,
    SequentialComputerExecutionExecutor,
    SequentialComputerExecutionMoveFacts,
    SequentialImageGenerationExecutor,
    SequentialImageGenerationMoveFacts,
    SequentialMemoryRecallExecutor,
    SequentialMemoryRecallMoveFacts,
    SequentialModelInferenceExecutor,
    SequentialModelInferenceMoveFacts,
    SequentialMoveCallbackResult,
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRecord,
    SequentialMoveRole,
    SequentialMoveSessionPredicate,
    SequentialMoveTerminalEvidence,
    SequentialWebSearchExecutor,
    SequentialWebSearchMoveFacts,
    validate_retained_move_metadata_payload,
)

_AppendIntent = Callable[..., SequentialMoveIntentEvidence]
_ReadIntent = Callable[..., None]
_AppendTerminal = Callable[..., SequentialMoveTerminalEvidence]
_ReadTerminal = Callable[..., None]
_ExecuteEffect = Callable[..., SequentialMoveEffect[Any]]


class _SequentialMoveStructuralInvalid(RuntimeError):
    pass


@final
class SequentialAgentMoveLifecycleOwner:
    """Own sequential Memory/model/computer callback admission for one live Run.

    Function-tool composition supplies a logical Run storage owner; repositories
    are acquired inside intent, terminal and delivery phases. Exact receipts
    are validated before commit and acknowledged only after native cleanup.
    Legacy sequential composition retains its explicit participant path. The
    session predicate serializes delegation admission within the owned phase.
    Provider selection, role effects, role facts, and aggregate terminalization
    remain outside this class.
    """

    __slots__ = (
        "_active",
        "_actor_id",
        "_attempt_count",
        "_callback_return_count",
        "_cancellation_revoked",
        "_effect_started",
        "_frozen_snapshot",
        "_in_flight",
        "_job",
        "_lock",
        "_memory_recall_attempted",
        "_outcome_unknown",
        "_owner_thread_id",
        "_poisoned",
        "_records",
        "_read_acknowledged_prefix",
        "_run",
        "_runtime",
        "_runtime_store",
        "_session",
        "_storage",
        "_transactions",
    )

    def __init__(
        self,
        *,
        job: Job,
        run: Run,
        actor_id: str,
        runtime_store: RuntimeStore | None = None,
        runtime: RuntimeService | None = None,
        transactions: RollbackVerifyingTransactionManager | None = None,
        storage=None,
        session: SequentialMoveSessionPredicate,
        read_acknowledged_prefix=None,
    ) -> None:
        if (
            type(job) is not Job
            or type(run) is not Run
            or job.job_type != AGENT_RUN_JOB_TYPE
            or job.state is not JobState.RUNNING
            or run.job_id != job.id
            or run.state is not RunState.RUNNING
        ):
            raise _unavailable()
        if not isinstance(actor_id, str) or not actor_id or actor_id != actor_id.strip():
            raise _unavailable()
        if storage is None and (
            type(runtime) is not RuntimeService
            or runtime._runtime is not runtime_store
            or runtime._transactions is not transactions
        ):
            raise _unavailable()
        if storage is not None and (
            any(value is not None for value in (runtime_store, runtime, transactions))
            or not all(
                callable(getattr(storage, name, None))
                for name in ("read", "write", "require_phase")
            )
        ):
            raise _unavailable()
        if not all(
            callable(candidate)
            for candidate in (
                getattr(session, "require_callback_admission_in_current_transaction", None),
                getattr(session, "callback_delivery_is_current", None),
            )
        ):
            raise _unavailable()
        if storage is None and not all(
            callable(getattr(owner, name, None))
            for owner, name in (
                (runtime_store, "get_job"),
                (runtime_store, "get_run"),
                (runtime_store, "get_move"),
                (runtime_store, "list_moves_for_run"),
                (transactions, "transaction"),
                (transactions, "require_active"),
                (transactions, "require_rolled_back"),
            )
        ):
            raise _unavailable()

        self._job = job
        self._run = run
        self._actor_id = actor_id
        self._runtime_store = runtime_store
        self._runtime = runtime
        self._transactions = transactions
        self._storage = storage
        self._session = session
        if read_acknowledged_prefix is not None and not callable(read_acknowledged_prefix):
            raise _unavailable()
        self._read_acknowledged_prefix = read_acknowledged_prefix
        self._lock = RLock()
        self._owner_thread_id = get_ident()
        self._active = True
        self._in_flight = False
        self._effect_started = False
        self._poisoned = False
        self._outcome_unknown = False
        self._cancellation_revoked = False
        self._attempt_count = 0
        self._callback_return_count = 0
        self._memory_recall_attempted = False
        self._records: list[SequentialMoveRecord] = []
        self._frozen_snapshot: SequentialMoveLifecycleSnapshot | None = None

    def invoke_memory_recall[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: SequentialMemoryRecallMoveFacts,
        execute_effect: SequentialMemoryRecallExecutor[ValueT],
    ) -> SequentialMoveCallbackResult[ValueT]:
        """Admit and terminalize one optional bound-Memory Recall Move."""
        return self._invoke_role(
            role=SequentialMoveRole.MEMORY_RECALL,
            move_metadata=move_metadata,
            append_intent=getattr(
                facts,
                "append_memory_recall_intent_in_current_transaction",
                None,
            ),
            read_intent=getattr(facts, "require_memory_recall_intent_readback", None),
            append_terminal=getattr(
                facts,
                "append_memory_recall_terminal_in_current_transaction",
                None,
            ),
            read_terminal=getattr(facts, "require_memory_recall_terminal_readback", None),
            execute_effect=execute_effect,
            bind_admission_revision=getattr(facts, "bind_admission_revision", False),
            after_intent_commit=getattr(facts, "acknowledge_intent_commit", False),
        )

    def invoke_model_move[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: SequentialModelInferenceMoveFacts,
        execute_effect: SequentialModelInferenceExecutor[ValueT],
    ) -> SequentialMoveCallbackResult[ValueT]:
        """Admit and terminalize one exact bound leaf-model Move."""
        return self._invoke_role(
            role=SequentialMoveRole.MODEL_INFERENCE,
            move_metadata=move_metadata,
            append_intent=getattr(
                facts,
                "append_model_inference_intent_in_current_transaction",
                None,
            ),
            read_intent=getattr(facts, "require_model_inference_intent_readback", None),
            append_terminal=getattr(
                facts,
                "append_model_inference_terminal_in_current_transaction",
                None,
            ),
            read_terminal=getattr(facts, "require_model_inference_terminal_readback", None),
            execute_effect=execute_effect,
        )

    def invoke_computer_execution[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: SequentialComputerExecutionMoveFacts,
        execute_effect: SequentialComputerExecutionExecutor[ValueT],
    ) -> SequentialMoveCallbackResult[ValueT]:
        """Admit and terminalize one exact bound computer-execution Move."""
        return self._invoke_role(
            role=SequentialMoveRole.COMPUTER_EXECUTION,
            move_metadata=move_metadata,
            append_intent=getattr(
                facts,
                "append_computer_execution_intent_in_current_transaction",
                None,
            ),
            read_intent=getattr(
                facts,
                "require_computer_execution_intent_readback",
                None,
            ),
            append_terminal=getattr(
                facts,
                "append_computer_execution_terminal_in_current_transaction",
                None,
            ),
            read_terminal=getattr(
                facts,
                "require_computer_execution_terminal_readback",
                None,
            ),
            execute_effect=execute_effect,
            after_intent_commit=getattr(facts, "acknowledge_intent_commit", False),
            after_terminal_commit=getattr(facts, "acknowledge_terminal_commit", False),
        )

    def invoke_image_generation[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: SequentialImageGenerationMoveFacts,
        execute_effect: SequentialImageGenerationExecutor[ValueT],
    ) -> SequentialMoveCallbackResult[ValueT]:
        """Admit and terminalize one exact bound image-generation Move."""
        return self._invoke_role(
            role=SequentialMoveRole.IMAGE_GENERATION,
            move_metadata=move_metadata,
            append_intent=getattr(
                facts,
                "append_image_generation_intent_in_current_transaction",
                None,
            ),
            read_intent=getattr(facts, "require_image_generation_intent_readback", None),
            append_terminal=getattr(
                facts,
                "append_image_generation_terminal_in_current_transaction",
                None,
            ),
            read_terminal=getattr(facts, "require_image_generation_terminal_readback", None),
            execute_effect=execute_effect,
        )

    def invoke_web_search[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: SequentialWebSearchMoveFacts,
        execute_effect: SequentialWebSearchExecutor[ValueT],
    ) -> SequentialMoveCallbackResult[ValueT]:
        """Admit and terminalize one exact bound web-search Move."""
        return self._invoke_role(
            role=SequentialMoveRole.WEB_SEARCH,
            move_metadata=move_metadata,
            append_intent=getattr(
                facts,
                "append_web_search_intent_in_current_transaction",
                None,
            ),
            read_intent=getattr(facts, "require_web_search_intent_readback", None),
            append_terminal=getattr(
                facts,
                "append_web_search_terminal_in_current_transaction",
                None,
            ),
            read_terminal=getattr(facts, "require_web_search_terminal_readback", None),
            execute_effect=execute_effect,
        )

    def invoke_computer_artifact_acquisition[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: SequentialComputerArtifactAcquisitionMoveFacts,
        execute_effect: SequentialComputerArtifactAcquisitionExecutor[ValueT],
    ) -> SequentialMoveCallbackResult[ValueT]:
        """Admit and terminalize one exact bound computer-artifact acquisition Move."""
        return self._invoke_role(
            role=SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
            move_metadata=move_metadata,
            append_intent=getattr(
                facts,
                "append_computer_artifact_acquisition_intent_in_current_transaction",
                None,
            ),
            read_intent=getattr(
                facts, "require_computer_artifact_acquisition_intent_readback", None
            ),
            append_terminal=getattr(
                facts,
                "append_computer_artifact_acquisition_terminal_in_current_transaction",
                None,
            ),
            read_terminal=getattr(
                facts, "require_computer_artifact_acquisition_terminal_readback", None
            ),
            execute_effect=execute_effect,
            after_terminal_commit=getattr(facts, "acknowledge_terminal_commit", False),
        )

    def freeze(self) -> SequentialMoveLifecycleSnapshot:
        """Revoke all callbacks and return one idempotent content-free snapshot."""
        with self._lock:
            if self._frozen_snapshot is not None:
                return self._frozen_snapshot
            if get_ident() != self._owner_thread_id or self._in_flight:
                self._poison_locked(outcome_unknown=self._effect_started)
                raise _unavailable()
            self._active = False
            self._frozen_snapshot = SequentialMoveLifecycleSnapshot(
                callback_attempt_count=self._attempt_count,
                callback_return_count=self._callback_return_count,
                records=tuple(self._records),
                poisoned=self._poisoned,
                outcome_unknown=self._outcome_unknown,
                cancellation_revoked=self._cancellation_revoked,
            )
            return self._frozen_snapshot

    def revoke_for_cancellation(self) -> None:
        """Thread-safe callback freeze after the coordinator's cancellation CAS.

        Revocation makes no claim that an admitted role effect stopped.  An
        already-running callback may still commit its one known T2, while this
        gate suppresses its return and rejects every later callback.
        """
        with self._lock:
            if self._frozen_snapshot is not None or self._cancellation_revoked:
                return
            self._cancellation_revoked = True
            self._active = False

    def _invoke_role[ValueT](
        self,
        *,
        role: SequentialMoveRole,
        move_metadata: Mapping[str, Any],
        append_intent: _AppendIntent | None,
        read_intent: _ReadIntent | None,
        append_terminal: _AppendTerminal | None,
        read_terminal: _ReadTerminal | None,
        execute_effect: _ExecuteEffect | None,
        bind_admission_revision=None,
        after_intent_commit=None,
        after_terminal_commit=None,
    ) -> SequentialMoveCallbackResult[ValueT]:
        callback_ordinal = self._enter_callback(role)
        try:
            methods = (
                append_intent,
                read_intent,
                append_terminal,
                read_terminal,
                execute_effect,
            )
            if not all(callable(method) for method in methods) or any(
                hook is not None and not callable(hook)
                for hook in (bind_admission_revision, after_intent_commit, after_terminal_commit)
            ):
                self._raise_unavailable()
            try:
                normalized_metadata = validate_retained_move_metadata_payload(move_metadata)
            except Exception:
                self._raise_unavailable()
            if normalized_metadata["move_role"] != role.value:
                self._raise_unavailable()

            assert append_intent is not None
            assert read_intent is not None
            assert append_terminal is not None
            assert read_terminal is not None
            assert execute_effect is not None
            move, intent = self._commit_t1(
                role=role,
                callback_ordinal=callback_ordinal,
                move_metadata=normalized_metadata,
                append_intent=append_intent,
                read_intent=read_intent,
                bind_admission_revision=bind_admission_revision,
                after_commit=after_intent_commit,
            )
            with self._lock:
                record = SequentialMoveRecord(
                    callback_ordinal=callback_ordinal,
                    role=role,
                    move=move,
                    intent=intent,
                )
                self._records.append(record)
                if self._poisoned or (not self._active and not self._cancellation_revoked):
                    self._poison_locked(outcome_unknown=True)
                    raise _outcome_unknown()
                self._effect_started = True
            try:
                effect = execute_effect(move=move, intent=intent)
            except Exception:
                self._raise_outcome_unknown()
            finally:
                with self._lock:
                    self._effect_started = False
            with self._lock:
                if self._poisoned or (not self._active and not self._cancellation_revoked):
                    self._poison_locked(outcome_unknown=True)
                    raise _outcome_unknown()
            if type(effect) is not SequentialMoveEffect or (
                role
                in {
                    SequentialMoveRole.COMPUTER_EXECUTION,
                    SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
                }
                and effect.terminal_state is not MoveState.COMPLETED
            ):
                self._raise_outcome_unknown()

            terminal_move, terminal = self._commit_t2(
                role=role,
                callback_ordinal=callback_ordinal,
                running_move=move,
                intent=intent,
                effect=effect,
                append_terminal=append_terminal,
                read_terminal=read_terminal,
                after_commit=after_terminal_commit,
            )
            with self._lock:
                self._records[-1] = SequentialMoveRecord(
                    callback_ordinal=callback_ordinal,
                    role=role,
                    move=terminal_move,
                    intent=intent,
                    terminal=terminal,
                )
            with self._lock:
                if self._cancellation_revoked:
                    raise _unavailable()
                try:
                    delivery_current = self._session.callback_delivery_is_current(
                        role=role,
                        callback_ordinal=callback_ordinal,
                        move_id=terminal_move.id,
                    )
                except Exception:
                    self._poison_locked(outcome_unknown=True)
                    raise _outcome_unknown() from None
                if type(delivery_current) is not bool:
                    self._poison_locked(outcome_unknown=True)
                    raise _outcome_unknown()
                if not delivery_current:
                    self._poison_locked(outcome_unknown=False)
                    raise _unavailable()
                result = SequentialMoveCallbackResult(
                    callback_ordinal=callback_ordinal,
                    role=role,
                    move=terminal_move,
                    intent=intent,
                    terminal=terminal,
                    value=effect.value,
                )
                self._callback_return_count += 1
                if effect.fatal:
                    self._poison_locked(outcome_unknown=False)
            return result
        finally:
            with self._lock:
                self._in_flight = False
                self._effect_started = False

    def _commit_t1(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move_metadata: Mapping[str, Any],
        append_intent: _AppendIntent,
        read_intent: _ReadIntent,
        bind_admission_revision=None,
        after_commit=None,
    ) -> tuple[Move, SequentialMoveIntentEvidence]:
        started: Move | None = None
        intent: SequentialMoveIntentEvidence | None = None
        scope: TransactionScope | None = None
        storage_phase = None
        try:
            command = self._native_intent_command(append_intent, role, move_metadata)
            with self._write_storage("move.intent", native_command=command) as (storage_phase, scope):
                runtime = self._runtime_for(storage_phase)
                with self._receipt_validation(storage_phase, scope):
                    self._require_completed_prefix_in_current_transaction(storage_phase)
                proven_revision = self._session.require_callback_admission_in_current_transaction(
                    scope=scope,
                    role=role,
                    callback_ordinal=callback_ordinal,
                    **self._phase_arguments(storage_phase),
                )
                if bind_admission_revision is not None:
                    admitted_metadata = validate_retained_move_metadata_payload(
                        bind_admission_revision(proven_revision)
                    )
                    if admitted_metadata != dict(move_metadata) | {
                        "delegation_revision_at_admission": proven_revision,
                    }:
                        raise _SequentialMoveStructuralInvalid
                    move_metadata = admitted_metadata
                if (
                    type(proven_revision) is not int
                    or proven_revision < 1
                    or move_metadata["delegation_revision_at_admission"] != proven_revision
                ):
                    raise _SequentialMoveStructuralInvalid
                if command is not None:
                    append_intent.__self__._phase_ledger(storage_phase, scope=scope).require_active(scope)
                    result = self._storage.start_native_move(command, phase=storage_phase)
                    started = result.move
                    intent = append_intent.__self__.accept_started_intent(
                        result, role=role, callback_ordinal=callback_ordinal,
                    )
                else:
                    pending = runtime.create_move_in_current_transaction(
                        scope=scope,
                        run_id=self._run.id,
                        move_type=role.move_type,
                        payload=move_metadata,
                        actor_id=self._actor_id,
                    )
                    if pending.sequence != callback_ordinal:
                        raise _SequentialMoveStructuralInvalid
                    started = runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=pending.id,
                        state=MoveState.RUNNING,
                        actor_id=self._actor_id,
                    )
                    intent = append_intent(
                        scope=scope,
                        move=started,
                        callback_ordinal=callback_ordinal,
                        **self._phase_arguments(storage_phase),
                    )
                if type(intent) is not SequentialMoveIntentEvidence or intent.role is not role:
                    raise _SequentialMoveStructuralInvalid
                with self._receipt_validation(storage_phase, scope):
                    self._require_t1_readback(started=started, storage_phase=storage_phase)
                    read_intent(move=started, evidence=intent,
                                **self._phase_arguments(storage_phase))
        except TransactionOutcomeUnknownError:
            self._raise_outcome_unknown()
        except Exception:
            self._require_confirmed_rollback_or_unknown(scope, storage_phase)
            self._raise_unavailable()
        if started is None or intent is None:
            self._raise_outcome_unknown()
        try:
            if after_commit is not None:
                after_commit(move=started, intent=intent)
        except Exception:
            self._raise_outcome_unknown()
        return started, intent

    def _native_intent_command(self, append_intent, role, move_metadata):
        return None

    def _prepare_native_intent_command(self, append_intent, role, move_metadata):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
            SequentialNativeToolMoveFacts,
        )
        from branespace.app.services.agents.tools.execution.model_moves import (
            FunctionToolModelMoves,
        )

        method = {
            SequentialMoveRole.WEB_SEARCH:
                SequentialNativeToolMoveFacts.append_web_search_intent_in_current_transaction,
            SequentialMoveRole.IMAGE_GENERATION:
                SequentialNativeToolMoveFacts.append_image_generation_intent_in_current_transaction,
        }.get(role)
        facts = getattr(append_intent, "__self__", None)
        ledger = None if type(facts) is not SequentialNativeToolMoveFacts else facts._ledger_for_phase
        ledger_owner = getattr(ledger, "__self__", None)
        if (type(self._storage) is not RunStorage or type(facts) is not SequentialNativeToolMoveFacts
                or facts._storage is not self._storage
                or type(ledger_owner) is not FunctionToolModelMoves
                or ledger_owner._storage is not self._storage
                or getattr(ledger, "__func__", None) is not FunctionToolModelMoves._ledger
                or method is None or getattr(append_intent, "__func__", None) is not method):
            return None
        return facts.prepare_start_command(
            history=self._storage.history, job=self._job, run=self._run,
            prefix=tuple(record.move for record in self._records), actor_id=self._actor_id,
            move_metadata=move_metadata,
        )

    def _commit_t2(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
        running_move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        append_terminal: _AppendTerminal,
        read_terminal: _ReadTerminal,
        after_commit=None,
    ) -> tuple[Move, SequentialMoveTerminalEvidence]:
        terminal_move: Move | None = None
        terminal: SequentialMoveTerminalEvidence | None = None
        scope: TransactionScope | None = None
        storage_phase = None
        try:
            with self._write_storage("move.terminal") as (storage_phase, scope):
                self._require_t2_prefix_in_current_transaction(running_move, storage_phase)
                terminal = append_terminal(
                    scope=scope,
                    move=running_move,
                    intent=intent,
                    effect=effect,
                    **self._phase_arguments(storage_phase),
                )
                self._validate_terminal_evidence(role=role, effect=effect, terminal=terminal)
                terminal_move = self._runtime_for(
                    storage_phase
                ).transition_move_in_current_transaction(
                    scope=scope,
                    move_id=running_move.id,
                    state=effect.terminal_state,
                    actor_id=self._actor_id,
                )
                with self._receipt_validation(storage_phase, scope):
                    self._require_t2_readback(expected=terminal_move, storage_phase=storage_phase)
                    read_terminal(move=terminal_move, intent=intent, effect=effect,
                                  terminal=terminal, **self._phase_arguments(storage_phase))
        except TransactionOutcomeUnknownError:
            self._raise_outcome_unknown()
        except Exception:
            self._require_confirmed_rollback_or_unknown(scope, storage_phase)
            self._raise_outcome_unknown()
        if terminal_move is None or terminal is None:
            self._raise_outcome_unknown()
        try:
            if after_commit is not None:
                after_commit(move=terminal_move, intent=intent, terminal=terminal)
        except Exception:
            self._raise_outcome_unknown()
        return terminal_move, terminal

    def _enter_callback(self, role: SequentialMoveRole) -> int:
        with self._lock:
            # General tool Moves belong to the separately admitted tool journal.
            # Their shared snapshot role cannot enable this legacy effect path.
            if role is SequentialMoveRole.TOOL_INVOCATION:
                raise _unavailable()
            if role is SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION and self._job.payload.get(
                "execution_profile"
            ) not in {
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            }:
                raise _unavailable()
            if not self._active:
                raise _unavailable()
            if get_ident() != self._owner_thread_id or self._in_flight:
                self._poison_locked(outcome_unknown=self._effect_started)
                raise _unavailable()
            if self._read_acknowledged_prefix is not None:
                # Stage acknowledged host records without opening storage. T1
                # compares the complete prefix inside its serialized writer.
                try:
                    records = self._read_acknowledged_prefix()
                    if (
                        type(records) is not tuple
                        or records[: len(self._records)] != tuple(self._records)
                        or any(
                            type(record) is not SequentialMoveRecord
                            or record.move.state is not MoveState.COMPLETED
                            or record.terminal is None
                            or record.move.run_id != self._run.id
                            or record.move.sequence != ordinal
                            for ordinal, record in enumerate(records, 1)
                        )
                    ):
                        raise ValueError
                    self._records = list(records)
                    self._attempt_count = self._callback_return_count = len(records)
                except Exception:
                    self._poison_locked(outcome_unknown=False)
                    raise _unavailable() from None
            if role is SequentialMoveRole.MEMORY_RECALL:
                if self._memory_recall_attempted:
                    self._poison_locked(outcome_unknown=False)
                    raise _unavailable()
                self._memory_recall_attempted = True
            self._attempt_count += 1
            self._in_flight = True
            return self._attempt_count

    def _require_completed_prefix_in_current_transaction(self, storage_phase=None) -> None:
        store = self._store_for(storage_phase)
        job = store.get_job(self._job.id)
        run = store.get_run(self._run.id)
        if job != self._job or run != self._run:
            raise _SequentialMoveStructuralInvalid
        if self._read_acknowledged_prefix is not None and self._read_acknowledged_prefix(
            **self._phase_arguments(storage_phase)
        ) != tuple(self._records):
            raise _SequentialMoveStructuralInvalid
        if tuple(store.list_moves_for_run(self._run.id)) != tuple(
            record.move for record in self._records
        ):
            raise _SequentialMoveStructuralInvalid
        if any(
            record.move.state is not MoveState.COMPLETED or record.terminal is None
            for record in self._records
        ):
            raise _SequentialMoveStructuralInvalid
        if self._records:
            last = store.get_move(self._records[-1].move.id)
            if last != self._records[-1].move:
                raise _SequentialMoveStructuralInvalid

    def _require_t1_readback(self, *, started: Move, storage_phase=None) -> None:
        store = self._store_for(storage_phase)
        job = store.get_job(self._job.id)
        run = store.get_run(self._run.id)
        move = store.get_move(started.id)
        if job != self._job or run != self._run or move != started:
            raise _SequentialMoveStructuralInvalid
        if started.state is not MoveState.RUNNING or started.sequence != len(self._records) + 1:
            raise _SequentialMoveStructuralInvalid
        if self._records:
            prior = store.get_move(self._records[-1].move.id)
            if prior != self._records[-1].move:
                raise _SequentialMoveStructuralInvalid

    def _require_t2_prefix_in_current_transaction(
        self, running_move: Move, storage_phase=None
    ) -> None:
        store = self._store_for(storage_phase)
        job = store.get_job(self._job.id)
        run = store.get_run(self._run.id)
        move = store.get_move(running_move.id)
        if job != self._job or run != self._run or move != running_move:
            raise _SequentialMoveStructuralInvalid
        if (
            running_move.state is not MoveState.RUNNING
            or not self._records
            or self._records[-1].move != running_move
        ):
            raise _SequentialMoveStructuralInvalid
        if len(self._records) > 1:
            prior = store.get_move(self._records[-2].move.id)
            if prior != self._records[-2].move:
                raise _SequentialMoveStructuralInvalid

    def _require_t2_readback(self, *, expected: Move, storage_phase=None) -> None:
        store = self._store_for(storage_phase)
        job = store.get_job(self._job.id)
        run = store.get_run(self._run.id)
        move = store.get_move(expected.id)
        if job != self._job or run != self._run or move != expected:
            raise _SequentialMoveStructuralInvalid
        if expected.sequence != len(self._records):
            raise _SequentialMoveStructuralInvalid
        if len(self._records) > 1:
            prior = store.get_move(self._records[-2].move.id)
            if prior != self._records[-2].move:
                raise _SequentialMoveStructuralInvalid

    @staticmethod
    def _validate_terminal_evidence(
        *,
        role: SequentialMoveRole,
        effect: SequentialMoveEffect[Any],
        terminal: object,
    ) -> None:
        if type(terminal) is not SequentialMoveTerminalEvidence or terminal.role is not role:
            raise _SequentialMoveStructuralInvalid
        if (
            role
            in {
                SequentialMoveRole.COMPUTER_EXECUTION,
                SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
            }
            and effect.terminal_state is not MoveState.COMPLETED
        ):
            raise _SequentialMoveStructuralInvalid
        expected_count = 2 if role is SequentialMoveRole.MODEL_INFERENCE else 1
        if effect.terminal_state is MoveState.COMPLETED:
            if len(terminal.terminal_event_ids) != expected_count or terminal.relation_id is None:
                raise _SequentialMoveStructuralInvalid
        elif terminal.relation_id is not None:
            raise _SequentialMoveStructuralInvalid

    @contextmanager
    def _receipt_validation(self, storage_phase, scope):
        """Validate provisional facts without allowing the reader to mutate them."""
        manager = self._transactions if storage_phase is None else storage_phase.session.transactions
        checkpoint = manager.phase_checkpoint(scope)
        yield
        manager.require_phase_unchanged(scope, checkpoint)

    @contextmanager
    def _write_storage(self, operation, *, native_command=None):
        if self._storage is None:
            with runtime_currentness_transaction(self._transactions) as scope:
                yield None, scope
        else:
            writer = (
                self._storage.write(operation) if native_command is None
                else self._storage.native_intent_writer()
            )
            with writer as storage_phase:
                yield storage_phase, storage_phase.scope

    def _store_for(self, storage_phase):
        if self._storage is None:
            if storage_phase is not None:
                raise _unavailable()
            return self._runtime_store
        self._storage.require_phase(storage_phase)
        return storage_phase.session.runtime

    def _runtime_for(self, storage_phase):
        if self._storage is None:
            return self._runtime
        self._storage.require_phase(storage_phase)
        session = storage_phase.session
        return RuntimeService(
            runtime=session.runtime, events=session.events, transactions=session.transactions
        )

    def _phase_arguments(self, storage_phase):
        if self._storage is None:
            return {}
        self._storage.require_phase(storage_phase)
        return {"storage_phase": storage_phase}

    def _require_confirmed_rollback_or_unknown(
        self, scope: TransactionScope | None, storage_phase=None
    ) -> None:
        try:
            if self._storage is None:
                self._transactions.require_rolled_back(scope)
            elif storage_phase is None:
                raise _outcome_unknown()
            else:
                storage_phase.require_rolled_back()
        except Exception:
            self._raise_outcome_unknown()

    def _raise_unavailable(self) -> NoReturn:
        with self._lock:
            self._poison_locked(outcome_unknown=False)
        raise _unavailable()

    def _raise_outcome_unknown(self) -> NoReturn:
        with self._lock:
            self._poison_locked(outcome_unknown=True)
        raise _outcome_unknown()

    def _poison_locked(self, *, outcome_unknown: bool) -> None:
        self._active = False
        self._poisoned = True
        self._outcome_unknown = self._outcome_unknown or outcome_unknown


def _unavailable() -> SequentialMoveLifecycleUnavailable:
    return SequentialMoveLifecycleUnavailable(SEQUENTIAL_MOVE_LIFECYCLE_UNAVAILABLE_REASON)


def _outcome_unknown() -> SequentialMoveOutcomeUnknown:
    return SequentialMoveOutcomeUnknown(SEQUENTIAL_MOVE_OUTCOME_UNKNOWN_REASON)
