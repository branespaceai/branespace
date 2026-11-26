from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.sequential.execution.coordinator.model import (
    _model_fact_ledger,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.extensions.runtime import JobState, Move, MoveState, RunState
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.agents.sequential.storage import run_storage
from tests.support.substrate.home import initialized_home

_ACTOR_ID = "ai.example.agent"
_INVOCATION_ID = "11111111-1111-4111-8111-111111111111"
_DELEGATION_ID = "22222222-2222-4222-8222-222222222222"
_BINDING_DIGEST = "sha256:" + ("1" * 64)
_AUTHORITY_DIGEST = "sha256:" + ("2" * 64)
_DELEGATION_DIGEST = "sha256:" + ("3" * 64)
_MODEL_AUTHORITY_DIGEST = "sha256:" + ("4" * 64)
_MEMORY_AUTHORITY_DIGEST = "sha256:" + ("5" * 64)
_RESOURCE_REFERENCE = "33333333-3333-4333-8333-333333333333"


class _SessionPredicate:
    def __init__(self, storage, *, memory_allowed: bool = True) -> None:
        self._storage = storage
        self.memory_allowed = memory_allowed
        self.current = True
        self.revision = 1
        self.admissions: list[tuple[SequentialMoveRole, int]] = []
        self.delivery_checks: list[tuple[SequentialMoveRole, int, str]] = []

    def require_callback_admission_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
        storage_phase,
    ) -> int:
        self._storage.require_phase(storage_phase, scope=scope)
        if not self.current or (
            role is SequentialMoveRole.MEMORY_RECALL and not self.memory_allowed
        ):
            raise RuntimeError("fixture session is not current")
        self.admissions.append((role, callback_ordinal))
        return self.revision

    def accept_callback_settlement(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move: Move,
    ) -> bool:
        self.delivery_checks.append((role, callback_ordinal, move.id))
        return self.current


class _RoleFacts:
    def bind_admission_revision(self, revision):
        return _move_metadata(self.role) | {
            "delegation_revision_at_admission": revision,
        }

    def __init__(self, storage, *, role=SequentialMoveRole.MODEL_INFERENCE) -> None:
        self.role = role
        self._storage = storage
        self.fail_intent_body = False
        self.fail_terminal_body = False
        self.fail_intent_readback = False
        self.fail_terminal_readback = False
        self.intent_readback_count = 0
        self.terminal_readback_count = 0

    def append_memory_recall_intent_in_current_transaction(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence:
        event = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.memory.intent",
            move=move,
            callback_ordinal=callback_ordinal,
        )
        if self.fail_intent_body:
            raise RuntimeError("fixture intent body failure")
        return SequentialMoveIntentEvidence(
            role=SequentialMoveRole.MEMORY_RECALL,
            intent_event_id=event.id,
        )

    def append_model_inference_intent_in_current_transaction(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence:
        selection = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.model.selection",
            move=move,
            callback_ordinal=callback_ordinal,
        )
        intent = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.model.intent",
            move=move,
            callback_ordinal=callback_ordinal,
        )
        if self.fail_intent_body:
            raise RuntimeError("fixture intent body failure")
        return SequentialMoveIntentEvidence(
            role=SequentialMoveRole.MODEL_INFERENCE,
            intent_event_id=intent.id,
            supporting_event_ids=(selection.id,),
        )

    def append_computer_execution_intent_in_current_transaction(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence:
        intent = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.computer.intent",
            move=move,
            callback_ordinal=callback_ordinal,
        )
        if self.fail_intent_body:
            raise RuntimeError("fixture intent body failure")
        return SequentialMoveIntentEvidence(
            role=SequentialMoveRole.COMPUTER_EXECUTION,
            intent_event_id=intent.id,
        )

    def require_memory_recall_intent_readback(
        self,
        *,
        storage_phase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None:
        self._require_intent(storage_phase=storage_phase, move=move, evidence=evidence)

    def require_model_inference_intent_readback(
        self,
        *,
        storage_phase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None:
        self._require_intent(storage_phase=storage_phase, move=move, evidence=evidence)

    def require_computer_execution_intent_readback(
        self,
        *,
        storage_phase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None:
        self._require_intent(storage_phase=storage_phase, move=move, evidence=evidence)

    def acknowledge_intent_commit(self, **_values):
        assert self._storage._phase is None

    def acknowledge_terminal_commit(self, **_values):
        assert self._storage._phase is None

    def append_memory_recall_terminal_in_current_transaction(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence:
        outcome = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.memory.outcome",
            move=move,
            callback_ordinal=move.sequence,
        )
        relation_id = (
            self._append_relation(
                storage_phase=storage_phase,
                scope=scope,
                role=SequentialMoveRole.MEMORY_RECALL,
                move=move,
                intent=intent,
                terminal_event_ids=(outcome.id,),
            )
            if effect.terminal_state is MoveState.COMPLETED
            else None
        )
        if self.fail_terminal_body:
            raise RuntimeError("fixture terminal body failure")
        return SequentialMoveTerminalEvidence(
            role=SequentialMoveRole.MEMORY_RECALL,
            terminal_event_ids=(outcome.id,),
            relation_id=relation_id,
        )

    def append_model_inference_terminal_in_current_transaction(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence:
        terminal = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.model.terminal",
            move=move,
            callback_ordinal=move.sequence,
        )
        trace = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.model.trace",
            move=move,
            callback_ordinal=move.sequence,
        )
        terminal_ids = (terminal.id, trace.id)
        relation_id = (
            self._append_relation(
                storage_phase=storage_phase,
                scope=scope,
                role=SequentialMoveRole.MODEL_INFERENCE,
                move=move,
                intent=intent,
                terminal_event_ids=terminal_ids,
            )
            if effect.terminal_state is MoveState.COMPLETED
            else None
        )
        if self.fail_terminal_body:
            raise RuntimeError("fixture terminal body failure")
        return SequentialMoveTerminalEvidence(
            role=SequentialMoveRole.MODEL_INFERENCE,
            terminal_event_ids=terminal_ids,
            relation_id=relation_id,
        )

    def append_computer_execution_terminal_in_current_transaction(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence:
        terminal = self._append_event(
            storage_phase=storage_phase,
            scope=scope,
            event_type="tests.sequential.computer.terminal",
            move=move,
            callback_ordinal=move.sequence,
        )
        relation_id = self._append_relation(
            storage_phase=storage_phase,
            scope=scope,
            role=SequentialMoveRole.COMPUTER_EXECUTION,
            move=move,
            intent=intent,
            terminal_event_ids=(terminal.id,),
        )
        if self.fail_terminal_body:
            raise RuntimeError("fixture terminal body failure")
        return SequentialMoveTerminalEvidence(
            role=SequentialMoveRole.COMPUTER_EXECUTION,
            terminal_event_ids=(terminal.id,),
            relation_id=relation_id,
        )

    def require_memory_recall_terminal_readback(
        self,
        *,
        storage_phase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None:
        self._require_terminal(
            storage_phase=storage_phase, move=move, effect=effect, terminal=terminal
        )

    def require_model_inference_terminal_readback(
        self,
        *,
        storage_phase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None:
        self._require_terminal(
            storage_phase=storage_phase, move=move, effect=effect, terminal=terminal
        )

    def require_computer_execution_terminal_readback(
        self,
        *,
        storage_phase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None:
        self._require_terminal(
            storage_phase=storage_phase, move=move, effect=effect, terminal=terminal
        )

    def _append_event(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        event_type: str,
        move: Move,
        callback_ordinal: int,
    ):
        self._storage.require_phase(storage_phase, scope=scope)
        return _model_fact_ledger(storage_phase).append(
            event_type=event_type,
            actor_id=_ACTOR_ID,
            source="tests.sequential.agent",
            payload={
                "schema_version": 1,
                "move_id": move.id,
                "callback_ordinal": callback_ordinal,
                "payload_persisted": False,
                "response_data_persisted": False,
            },
        )

    def _append_relation(
        self,
        *,
        storage_phase,
        scope: TransactionScope,
        role: SequentialMoveRole,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        terminal_event_ids: tuple[str, ...],
    ) -> str:
        participants = [
            RelationParticipant(
                role="move",
                target_type=RelationTargetType.MOVE,
                target_id=move.id,
                position=1,
            ),
            RelationParticipant(
                role="intent_event",
                target_type=RelationTargetType.EVENT,
                target_id=intent.intent_event_id,
                position=2,
            ),
        ]
        participants.extend(
            RelationParticipant(
                role=f"terminal_event_{position - 2}",
                target_type=RelationTargetType.EVENT,
                target_id=event_id,
                position=position,
            )
            for position, event_id in enumerate(terminal_event_ids, start=3)
        )
        relation_type = {
            SequentialMoveRole.MEMORY_RECALL: "core.move.attempted_memory_recall",
            SequentialMoveRole.MODEL_INFERENCE: "core.move.attempted_model_inference",
            SequentialMoveRole.COMPUTER_EXECUTION: "core.move.attempted_computer_execution",
        }[role]
        relation = self._phase(storage_phase).brane_commands.create_relation_in_current_transaction(
            scope=scope,
            relation_type=relation_type,
            participants=participants,
            actor_id=_ACTOR_ID,
        )
        return relation.id

    def _require_intent(
        self,
        *,
        storage_phase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None:
        self.intent_readback_count += 1
        if self.fail_intent_readback:
            raise RuntimeError("fixture intent readback failure")
        for event_id in evidence.event_ids:
            event = self._phase(storage_phase).events.get_event(event_id)
            if event is None or event.payload.get("move_id") != move.id:
                raise AssertionError("intent evidence did not read back")

    def _require_terminal(
        self,
        *,
        storage_phase,
        move: Move,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None:
        self.terminal_readback_count += 1
        if self.fail_terminal_readback:
            raise RuntimeError("fixture terminal readback failure")
        for event_id in terminal.terminal_event_ids:
            event = self._phase(storage_phase).events.get_event(event_id)
            if event is None or event.payload.get("move_id") != move.id:
                raise AssertionError("terminal evidence did not read back")
        if effect.terminal_state is MoveState.COMPLETED:
            if (
                terminal.relation_id is None
                or self._phase(storage_phase).relations.get_relation(terminal.relation_id) is None
            ):
                raise AssertionError("terminal relation did not read back")
        elif terminal.relation_id is not None:
            raise AssertionError("failed Move cannot own a completion relation")

    def _phase(self, phase):
        self._storage.require_phase(phase)
        return phase.session


@dataclass(slots=True)
class _Harness:
    connection: Any
    run_id: str
    runtime_store: SQLiteRuntimeStore
    owner: SequentialAgentMoveLifecycleOwner
    facts: _RoleFacts
    session: _SessionPredicate


@contextmanager
def _lifecycle_harness(
    root: Path,
    *,
    memory_allowed: bool = True,
    execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
):
    app_home = initialized_home(root)
    connection = connect_existing_database(database_path(app_home))
    runtime_store = SQLiteRuntimeStore(connection)
    events = SQLiteEventStore(connection)
    transactions = SQLiteUnitOfWork(connection)
    runtime = RuntimeService(
        runtime=runtime_store,
        events=events,
        transactions=transactions,
    )
    with transactions.transaction() as scope:
        job = runtime.create_job_in_current_transaction(
            scope=scope,
            job_type=AGENT_RUN_JOB_TYPE,
            payload={
                "schema_version": 1,
                "execution_profile": execution_profile,
                "payload_persisted": False,
                "response_data_persisted": False,
            },
            actor_id="local.node.operator",
        )
        job = runtime.transition_job_in_current_transaction(
            scope=scope,
            job_id=job.id,
            state=JobState.RUNNING,
            actor_id="local.node.operator",
        )
        run = runtime.create_run_in_current_transaction(
            scope=scope,
            job_id=job.id,
            actor_id=_ACTOR_ID,
        )
        run = runtime.transition_run_in_current_transaction(
            scope=scope,
            run_id=run.id,
            state=RunState.RUNNING,
            actor_id=_ACTOR_ID,
        )
    try:
        with run_storage(app_home) as storage:
            session = _SessionPredicate(storage, memory_allowed=memory_allowed)
            yield _Harness(
                connection=connection,
                run_id=run.id,
                runtime_store=runtime_store,
                owner=SequentialAgentMoveLifecycleOwner(
                    job=job,
                    run=run,
                    actor_id=_ACTOR_ID,
                    storage=storage,
                    session=session,
                ),
                facts=_RoleFacts(storage),
                session=session,
            )
    finally:
        connection.close()


def _move_metadata(role: SequentialMoveRole) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_id": "agent.run.sequential.move_metadata.v1",
        "schema_version": 1,
        "invocation_id": _INVOCATION_ID,
        "agent_provider_id": "ai.example.agent.default",
        "agent_provider_plugin_id": _ACTOR_ID,
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "binding_digest": _BINDING_DIGEST,
        "authority_scope_schema_id": "agent.run.sequential.authority_scope.v1",
        "authority_scope_digest": _AUTHORITY_DIGEST,
        "delegation_id": _DELEGATION_ID,
        "delegation_scope_digest": _DELEGATION_DIGEST,
        "delegation_revision_at_admission": 1,
        "move_role": role.value,
        "role_binding_digest": (
            _MEMORY_AUTHORITY_DIGEST
            if role is SequentialMoveRole.MEMORY_RECALL
            else _BINDING_DIGEST
        ),
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if role is SequentialMoveRole.MEMORY_RECALL:
        payload.update(
            {
                "memory_provider_id": "ai.example.memory.recall",
                "memory_plugin_id": "ai.example.memory",
                "memory_authority_scope_digest": _MEMORY_AUTHORITY_DIGEST,
            }
        )
    elif role is SequentialMoveRole.MODEL_INFERENCE:
        payload.update(
            {
                "model_provider_id": "ai.example.model.default",
                "model_provider_plugin_id": "ai.example.model",
                "model_id": "example-model",
                "model_authority_scope_digest": _MODEL_AUTHORITY_DIGEST,
            }
        )
    else:
        payload.update(
            {
                "computer_provider_id": "ai.example.computer.default",
                "computer_provider_plugin_id": "ai.example.computer",
                "resource_reference": _RESOURCE_REFERENCE,
                "allowance_ordinal": 1,
            }
        )
    return payload


def _completed_effect(value: Any) -> SequentialMoveEffect[Any]:
    return SequentialMoveEffect(terminal_state=MoveState.COMPLETED, value=value)


class SequentialAgentMoveLifecycleTests(unittest.TestCase):
    def test_tool_snapshot_role_cannot_enter_legacy_move_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner._enter_callback(SequentialMoveRole.TOOL_INVOCATION)
            self.assertEqual(harness.runtime_store.list_moves_for_run(harness.run_id), ())
            self.assertEqual(harness.owner.freeze().callback_attempt_count, 0)

    def test_zero_one_two_seventeen_and_one_thousand_moves_have_no_core_ceiling(self) -> None:
        for count in (0, 1, 2, 17, 1_000):
            with (
                self.subTest(count=count),
                tempfile.TemporaryDirectory() as tmpdir,
                _lifecycle_harness(Path(tmpdir)) as harness,
            ):
                effect_calls = 0

                def execute_effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                    nonlocal effect_calls
                    effect_calls += 1
                    return _completed_effect({"transient": effect_calls})

                results = [
                    harness.owner.invoke_model_move(
                        move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                        facts=harness.facts,
                        execute_effect=execute_effect,
                    )
                    for _ in range(count)
                ]
                snapshot = harness.owner.freeze()
                moves = harness.runtime_store.list_moves_for_run(harness.run_id)

                self.assertEqual(effect_calls, count)
                self.assertEqual(
                    [result.callback_ordinal for result in results], list(range(1, count + 1))
                )
                self.assertEqual([move.sequence for move in moves], list(range(1, count + 1)))
                self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
                self.assertEqual(snapshot.callback_attempt_count, count)
                self.assertEqual(snapshot.callback_return_count, count)
                self.assertEqual(snapshot.completed_move_count, count)
                self.assertFalse(snapshot.poisoned)
                self.assertFalse(snapshot.outcome_unknown)

    def test_memory_is_at_most_once_and_can_precede_repeated_model_moves(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            memory = harness.owner.invoke_memory_recall(
                move_metadata=_move_metadata(SequentialMoveRole.MEMORY_RECALL),
                facts=_RoleFacts(harness.owner._storage, role=SequentialMoveRole.MEMORY_RECALL),
                execute_effect=lambda **_kwargs: _completed_effect(("memory",)),
            )
            model = harness.owner.invoke_model_move(
                move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                facts=harness.facts,
                execute_effect=lambda **_kwargs: _completed_effect(("model",)),
            )
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_memory_recall(
                    move_metadata=_move_metadata(SequentialMoveRole.MEMORY_RECALL),
                    facts=_RoleFacts(harness.owner._storage, role=SequentialMoveRole.MEMORY_RECALL),
                    execute_effect=lambda **_kwargs: _completed_effect(("second",)),
                )
            snapshot = harness.owner.freeze()

            self.assertEqual((memory.move.sequence, model.move.sequence), (1, 2))
            self.assertEqual(snapshot.completed_move_count, 2)
            self.assertTrue(snapshot.poisoned)

    def test_disabled_memory_and_cancel_first_create_no_move_or_effect(self) -> None:
        for memory_allowed in (False, True):
            with (
                self.subTest(memory_allowed=memory_allowed),
                tempfile.TemporaryDirectory() as tmpdir,
                _lifecycle_harness(
                    Path(tmpdir),
                    memory_allowed=memory_allowed,
                ) as harness,
            ):
                if memory_allowed:
                    harness.session.current = False
                    revoke = threading.Thread(target=harness.owner.revoke_for_cancellation)
                    revoke.start()
                    revoke.join()
                effect_calls = 0

                def effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                    nonlocal effect_calls
                    effect_calls += 1
                    return _completed_effect(None)

                with self.assertRaises(SequentialMoveLifecycleUnavailable):
                    harness.owner.invoke_memory_recall(
                        move_metadata=_move_metadata(SequentialMoveRole.MEMORY_RECALL),
                        facts=_RoleFacts(
                            harness.owner._storage, role=SequentialMoveRole.MEMORY_RECALL
                        ),
                        execute_effect=effect,
                    )
                self.assertEqual(effect_calls, 0)
                self.assertEqual(
                    harness.runtime_store.list_moves_for_run(harness.run_id),
                    (),
                )

    def test_known_provider_failure_forms_one_failed_tail_and_never_retries(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            harness.owner.invoke_model_move(
                move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                facts=harness.facts,
                execute_effect=lambda **_kwargs: _completed_effect("first"),
            )
            effect_calls = 0

            def failed_effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                nonlocal effect_calls
                effect_calls += 1
                return SequentialMoveEffect(
                    terminal_state=MoveState.FAILED,
                    value={"known": "provider_failed"},
                )

            failed = harness.owner.invoke_model_move(
                move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                facts=harness.facts,
                execute_effect=failed_effect,
            )
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_model_move(
                    move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                    facts=harness.facts,
                    execute_effect=failed_effect,
                )
            snapshot = harness.owner.freeze()
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)

            self.assertTrue(failed.fatal)
            self.assertEqual(effect_calls, 1)
            self.assertEqual(
                [move.state for move in moves], [MoveState.COMPLETED, MoveState.FAILED]
            )
            self.assertEqual(snapshot.failed_tail, moves[-1])
            self.assertEqual(snapshot.failed_tail.sequence, snapshot.completed_move_count + 1)

    def test_t1_fact_failure_rolls_back_move_and_intent_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            baseline_events = len(SQLiteEventStore(harness.connection).list_events())
            harness.facts.fail_intent_body = True
            effect_calls = 0

            def effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                nonlocal effect_calls
                effect_calls += 1
                return _completed_effect(None)

            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_model_move(
                    move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                    facts=harness.facts,
                    execute_effect=effect,
                )

            self.assertEqual(effect_calls, 0)
            self.assertEqual(
                harness.runtime_store.list_moves_for_run(harness.run_id),
                (),
            )
            self.assertEqual(
                len(SQLiteEventStore(harness.connection).list_events()), baseline_events
            )

    def test_hidden_trailing_move_is_detected_by_next_sequence_before_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            harness.owner.invoke_model_move(
                move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                facts=harness.facts,
                execute_effect=lambda **_kwargs: _completed_effect("first"),
            )
            hidden = harness.runtime_store.create_move(
                run_id=harness.run_id,
                move_type=SequentialMoveRole.MODEL_INFERENCE.move_type,
                payload=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
            )
            effect_calls = 0

            def effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                nonlocal effect_calls
                effect_calls += 1
                return _completed_effect("must not run")

            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_model_move(
                    move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                    facts=harness.facts,
                    execute_effect=effect,
                )
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)

            self.assertEqual(effect_calls, 0)
            self.assertEqual([move.sequence for move in moves], [1, 2])
            self.assertEqual(moves[-1], hidden)
            self.assertIs(moves[-1].state, MoveState.PENDING)

    def test_stale_caller_fixed_delegation_revision_rolls_back_before_move_or_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            harness.facts.bind_admission_revision = None  # This caller supplies fixed metadata.
            stale_metadata = _move_metadata(SequentialMoveRole.MODEL_INFERENCE)
            stale_metadata["delegation_revision_at_admission"] = 2
            effect_calls = 0

            def effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                nonlocal effect_calls
                effect_calls += 1
                return _completed_effect("must not run")

            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_model_move(
                    move_metadata=stale_metadata,
                    facts=harness.facts,
                    execute_effect=effect,
                )

            self.assertEqual(effect_calls, 0)
            self.assertEqual(harness.runtime_store.list_moves_for_run(harness.run_id), ())

    def test_effect_or_t2_uncertainty_is_poisoned_and_never_retried(self) -> None:
        for stage in ("effect", "terminal_body", "terminal_readback"):
            with (
                self.subTest(stage=stage),
                tempfile.TemporaryDirectory() as tmpdir,
                _lifecycle_harness(Path(tmpdir)) as harness,
            ):
                effect_calls = 0
                harness.facts.fail_terminal_body = stage == "terminal_body"
                harness.facts.fail_terminal_readback = stage == "terminal_readback"

                def effect(
                    *,
                    stage: str = stage,
                    **_kwargs: Any,
                ) -> SequentialMoveEffect[Any]:
                    nonlocal effect_calls
                    effect_calls += 1
                    if stage == "effect":
                        raise RuntimeError("private effect failure")
                    return _completed_effect("private result")

                with self.assertRaises(SequentialMoveOutcomeUnknown):
                    harness.owner.invoke_model_move(
                        move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                        facts=harness.facts,
                        execute_effect=effect,
                    )
                with self.assertRaises(SequentialMoveLifecycleUnavailable):
                    harness.owner.invoke_model_move(
                        move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                        facts=harness.facts,
                        execute_effect=effect,
                    )
                snapshot = harness.owner.freeze()
                moves = harness.runtime_store.list_moves_for_run(harness.run_id)

                self.assertEqual(effect_calls, 1)
                self.assertEqual(len(moves), 1)
                self.assertEqual(
                    moves[0].state,
                    MoveState.RUNNING,
                )
                self.assertTrue(snapshot.poisoned)
                self.assertTrue(snapshot.outcome_unknown)

    def test_callback_first_then_cancel_terminalizes_but_suppresses_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            effect_calls = 0

            def cancel_during_effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                nonlocal effect_calls
                effect_calls += 1
                harness.session.current = False
                revoke = threading.Thread(target=harness.owner.revoke_for_cancellation)
                revoke.start()
                revoke.join()
                return _completed_effect("transient result")

            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_model_move(
                    move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                    facts=harness.facts,
                    execute_effect=cancel_during_effect,
                )
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)
            snapshot = harness.owner.freeze()

            self.assertEqual(effect_calls, 1)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.COMPLETED)
            self.assertEqual(snapshot.completed_move_count, 1)
            self.assertFalse(snapshot.outcome_unknown)
            self.assertFalse(snapshot.poisoned)
            self.assertTrue(snapshot.cancellation_revoked)

    def test_cross_thread_and_reentrant_use_poison_without_second_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            errors: list[BaseException] = []

            def foreign_callback() -> None:
                try:
                    harness.owner.invoke_model_move(
                        move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                        facts=harness.facts,
                        execute_effect=lambda **_kwargs: _completed_effect(None),
                    )
                except BaseException as exc:
                    errors.append(exc)

            thread = threading.Thread(target=foreign_callback)
            thread.start()
            thread.join()
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_model_move(
                    move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                    facts=harness.facts,
                    execute_effect=lambda **_kwargs: _completed_effect(None),
                )

            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], SequentialMoveLifecycleUnavailable)
            self.assertEqual(
                harness.runtime_store.list_moves_for_run(harness.run_id),
                (),
            )

        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            inner_errors: list[BaseException] = []

            def reentrant_effect(**_kwargs: Any) -> SequentialMoveEffect[Any]:
                try:
                    harness.owner.invoke_model_move(
                        move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                        facts=harness.facts,
                        execute_effect=lambda **_kwargs: _completed_effect(None),
                    )
                except BaseException as exc:
                    inner_errors.append(exc)
                return _completed_effect(None)

            with self.assertRaises(SequentialMoveOutcomeUnknown):
                harness.owner.invoke_model_move(
                    move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                    facts=harness.facts,
                    execute_effect=reentrant_effect,
                )
            snapshot = harness.owner.freeze()

            self.assertEqual(len(inner_errors), 1)
            self.assertIsInstance(inner_errors[0], SequentialMoveLifecycleUnavailable)
            self.assertIsNotNone(snapshot.active_move)
            self.assertTrue(snapshot.outcome_unknown)

    def test_freeze_is_idempotent_and_transient_values_are_not_durable(self) -> None:
        sentinel = "PRIVATE-TRANSIENT-CALLBACK-VALUE"
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            harness.owner.invoke_model_move(
                move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                facts=harness.facts,
                execute_effect=lambda **_kwargs: _completed_effect({"text": sentinel}),
            )
            first = harness.owner.freeze()
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                harness.owner.invoke_model_move(
                    move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
                    facts=harness.facts,
                    execute_effect=lambda **_kwargs: _completed_effect(None),
                )
            second = harness.owner.freeze()
            durable_rows = harness.connection.execute(
                "SELECT payload_json FROM events "
                "UNION ALL SELECT payload_json FROM jobs "
                "UNION ALL SELECT payload_json FROM moves"
            ).fetchall()

            self.assertIs(first, second)
            self.assertNotIn(sentinel, repr(tuple(row[0] for row in durable_rows)))


if __name__ == "__main__":
    unittest.main()
