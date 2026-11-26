from __future__ import annotations

import asyncio
import tempfile
import unittest
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from threading import Event as ThreadEvent
from threading import Thread
from typing import Any
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SequentialMoveCallbackResult,
    SequentialMoveEffect,
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
    SequentialADR121MemoryRecallOwner,
    SequentialMemoryRecallCallback,
    SequentialMemoryRecallEffectResult,
    SequentialMemoryRecallFacts,
    SequentialMemoryRecallFailed,
    SequentialMemoryRecallIdentity,
    SequentialMemoryRecallIntentDraft,
    SequentialMemoryRecallItem,
    SequentialMemoryRecallUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.extensions.runtime import JobState, Move, MoveState, RunState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.agents.sequential.storage import run_storage
from tests.support.memory.profiles.profile_coordination import _prepare_joined
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
    _marker,
    _seed_corpus_item,
)

from .callback_storage_fixture import MemoryCallbackStorageFixture

_INVOCATION_ID = "00000000-0000-4000-8000-000000000001"
_RUN_ID = "00000000-0000-4000-8000-000000000002"
_MOVE_ID = "00000000-0000-4000-8000-000000000003"
_OPERATION_ID = "00000000-0000-4000-8000-000000000004"
_INTENT_ID = "00000000-0000-4000-8000-000000000005"
_OUTCOME_ID = "00000000-0000-4000-8000-000000000006"
_RELATION_ID = "00000000-0000-4000-8000-000000000007"
_RELATION_SOURCE_ID = "00000000-0000-4000-8000-000000000008"
_DELEGATION_ID = "00000000-0000-4000-8000-000000000009"
_WORKER_GENERATION_ID = "00000000-0000-4000-8000-00000000000a"
_DIGEST = "sha256:" + ("a" * 64)
_RUNTIME_REVISION = "sha256:" + ("b" * 64)
_NOW = "2026-08-01T12:00:00Z"


class SequentialAgentMemoryCallbackTests(unittest.TestCase):
    def test_recall_binds_delegation_revision_from_move_admission(self) -> None:
        ledger = _Ledger()
        owner = _Owner(state="empty", items=())
        lifecycle = _Lifecycle()
        callback = _bound_callback(
            owner=owner,
            ledger=ledger,
            lifecycle=lifecycle,
            delegation_revision=3,
        )

        callback.recall()

        self.assertEqual(
            lifecycle.move_metadata["delegation_revision_at_admission"],
            3,
        )

    def test_real_adr121_custody_uses_one_sqlite_t1_and_t2_fact_pair(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall_coordination = observe_coordination = None
            connection = None
            try:
                _grant_plan_authorities(joined)
                participant = joined.recall_admitted.plan.participants[0]
                _seed_corpus_item(
                    joined,
                    participant.provider.provider_plugin_id,
                    _marker(1),
                )
                recall_coordination, observe_coordination = _prepare_joined(joined)
                app_home = joined.fixture.memory.app_home
                connection = connect_existing_database(database_path(app_home))
                events = SQLiteEventStore(connection)
                relations = SQLiteRelationStore(connection)
                runtime_store = SQLiteRuntimeStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                runtime = RuntimeService(
                    runtime=runtime_store,
                    events=events,
                    transactions=transactions,
                )
                actor_id = participant.binding.caller_plugin_id
                with transactions.transaction() as scope:
                    job = runtime.create_job_in_current_transaction(
                        scope=scope,
                        job_type=AGENT_RUN_JOB_TYPE,
                        payload={
                            "schema_version": 1,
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
                        actor_id=actor_id,
                    )
                    run = runtime.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        state=RunState.RUNNING,
                        actor_id=actor_id,
                    )

                def revalidate() -> None:
                    return None

                storage = self.enterContext(run_storage(app_home))
                session = _SQLiteSession(storage)
                lifecycle = SequentialAgentMoveLifecycleOwner(
                    job=job,
                    run=run,
                    actor_id=actor_id,
                    storage=storage,
                    session=session,
                )
                identity = SequentialMemoryRecallIdentity(
                    invocation_id=_INVOCATION_ID,
                    run_id=run.id,
                    agent_provider_id="agent.provider",
                    agent_provider_plugin_id=actor_id,
                    binding_digest=_DIGEST,
                    authority_scope_schema_id="agent.run.sequential.authority_scope.v1",
                    authority_scope_digest=_DIGEST,
                    delegation_id=_DELEGATION_ID,
                    delegation_scope_digest=_DIGEST,
                    delegation_revision_at_admission=1,
                    memory_provider_id=participant.provider.provider_id,
                    memory_plugin_id=participant.provider.provider_plugin_id,
                    memory_binding_digest=participant.binding.digest,
                    memory_authority_scope_digest=participant.authority_scope.digest,
                )
                owner = SequentialADR121MemoryRecallOwner(
                    app_home=app_home,
                    plugin_source_roots=(joined.fixture.memory.source_root,),
                    mounted_runtime=joined.fixture.mounted_runtime,
                    prepared_owner=recall_coordination,
                    storage=storage,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    revalidate=revalidate,
                )
                facts = SequentialMemoryRecallFacts(
                    identity=identity,
                    owner=owner,
                    storage=storage,
                )
                callback = SequentialMemoryRecallCallback(
                    memory_mode="bound",
                    identity=identity,
                    original_input=("real SQLite original input",),
                    owner=owner,
                    lifecycle=lifecycle,
                    facts=facts,
                    revalidate=revalidate,
                )

                acknowledge = SequentialMemoryRecallFacts.acknowledge_intent_commit
                acknowledgements = []

                def require_exact_committed_intent(current, *, move, intent):
                    self.assertIs(current, facts)
                    with self.assertRaises(SequentialMemoryRecallUnavailable):
                        owner.invoke_once(
                            original_input=("premature disclosure",),
                            move_id=move.id,
                            intent_event_id=intent.intent_event_id,
                            revalidate=revalidate,
                        )
                    with self.assertRaises(SequentialMemoryRecallUnavailable):
                        acknowledge(
                            current, move=move, intent=replace(intent, intent_event_id=_INTENT_ID)
                        )
                    acknowledge(current, move=move, intent=intent)
                    with self.assertRaises(SequentialMemoryRecallUnavailable):
                        acknowledge(current, move=move, intent=intent)
                    acknowledgements.append(intent.intent_event_id)

                with patch.object(
                    SequentialMemoryRecallFacts,
                    "acknowledge_intent_commit",
                    require_exact_committed_intent,
                ):
                    result = callback.recall()
                self.assertEqual(len(acknowledgements), 1)

                memory_events = events.list_events_by_type(
                    event_types=(
                        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    )
                )
                moves = runtime_store.list_moves_for_run(run.id)
                memory_relations = tuple(
                    relation
                    for relation in relations.list_relations_for_target_by_types(
                        target_type="move",
                        target_id=moves[0].id,
                        relation_types=(SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,),
                        limit=10,
                    )
                    if relation.relation_type == SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE
                )
                self.assertEqual(result.state, "contributed")
                self.assertEqual(tuple(item.text for item in result.items), (_marker(1),))
                self.assertEqual(
                    tuple(event.event_type for event in memory_events),
                    (
                        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    ),
                )
                self.assertEqual(len(moves), 1)
                self.assertIs(moves[0].state, MoveState.COMPLETED)
                self.assertEqual(len(memory_relations), 1)
                self.assertNotIn("real SQLite original input", repr(memory_events))
            finally:
                if connection is not None:
                    connection.close()
                if recall_coordination is not None:
                    recall_coordination._revoke()
                if observe_coordination is not None:
                    observe_coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_contributed_recall_uses_original_input_and_atomic_fact_hooks(self) -> None:
        ledger = _Ledger()
        owner = _Owner(
            state="contributed",
            items=(
                SequentialMemoryRecallItem(item_ordinal=0, text="first memory"),
                SequentialMemoryRecallItem(item_ordinal=1, text="second memory"),
            ),
        )
        lifecycle = _Lifecycle()
        callback = _bound_callback(owner=owner, ledger=ledger, lifecycle=lifecycle)
        self.assertIsNone(callback.completed_move)
        self.assertIsNone(callback.terminal_move)

        result = callback.recall()

        self.assertEqual(result.state, "contributed")
        self.assertEqual(
            tuple(item.text for item in result.items), ("first memory", "second memory")
        )
        self.assertEqual(owner.original_input, ("original first", "original second"))
        self.assertEqual(owner.invocation_count, 1)
        self.assertIsNotNone(callback.completed_move)
        assert callback.completed_move is not None
        self.assertEqual(callback.completed_move.id, _MOVE_ID)
        self.assertIs(callback.completed_move.state, MoveState.COMPLETED)
        self.assertIs(callback.terminal_move, callback.completed_move)
        self.assertTrue(owner.revoked)
        self.assertEqual(
            ledger.calls,
            [
                "append_intent",
                "get_event:intent",
                "append_outcome",
                "create_relation",
                "get_event:outcome",
                "get_relation",
            ],
        )
        relation = ledger.relations[_RELATION_ID]
        self.assertEqual(relation.relation_type, SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE)
        self.assertEqual(
            tuple((item.position, item.role, item.target_id) for item in relation.participants),
            (
                (1, "move", _MOVE_ID),
                (2, "memory_recall_intent_event", _INTENT_ID),
                (3, "memory_recall_outcome_event", _OUTCOME_ID),
            ),
        )
        durable_repr = repr(tuple(event.payload for event in ledger.events.values()))
        self.assertNotIn("original first", durable_repr)
        self.assertNotIn("first memory", durable_repr)
        with self.assertRaises(SequentialMemoryRecallUnavailable):
            callback.recall()
        self.assertEqual(owner.invocation_count, 1)

    def test_valid_empty_recall_completes_with_zero_provider_items(self) -> None:
        ledger = _Ledger()
        owner = _Owner(state="empty", items=())

        result = _bound_callback(
            owner=owner,
            ledger=ledger,
            lifecycle=_Lifecycle(),
        ).recall()

        self.assertEqual(result.state, "empty")
        self.assertEqual(result.items, ())
        self.assertEqual(
            ledger.events[_OUTCOME_ID].payload["recall_item_count"],
            0,
        )
        self.assertIn(_RELATION_ID, ledger.relations)

    def test_disabled_recall_creates_no_owner_move_intent_effect_or_empty_result(self) -> None:
        callback = SequentialMemoryRecallCallback(
            memory_mode="disabled",
            identity=None,
            original_input=("disabled sentinel",),
            owner=None,
            lifecycle=None,
            facts=None,
            revalidate=None,
        )

        with self.assertRaisesRegex(
            SequentialMemoryRecallUnavailable,
            "sequential Memory Recall unavailable",
        ):
            callback.recall()

    def test_known_provider_failure_records_outcome_fails_move_and_has_no_relation(self) -> None:
        ledger = _Ledger()
        owner = _Owner(
            state="known_failure",
            items=(),
            failure_reason="provider_failed",
        )

        with self.assertRaisesRegex(SequentialMemoryRecallFailed, "Recall failed") as raised:
            callback = _bound_callback(owner=owner, ledger=ledger, lifecycle=_Lifecycle())
            callback.recall()

        self.assertEqual(raised.exception.reason, "provider_failed")
        self.assertIsNone(callback.completed_move)
        self.assertIsNotNone(callback.terminal_move)
        assert callback.terminal_move is not None
        self.assertIs(callback.terminal_move.state, MoveState.FAILED)
        self.assertEqual(
            ledger.events[_OUTCOME_ID].payload["outcome_reason"],
            MEMORY_OPERATION_PROVIDER_FAILED_REASON,
        )
        self.assertEqual(ledger.relations, {})
        self.assertTrue(owner.revoked)

    def test_public_revoke_is_cross_thread_idempotent_and_freezes_uncalled_callback(
        self,
    ) -> None:
        ledger = _Ledger()
        owner = _Owner(state="empty", items=())
        lifecycle = _Lifecycle()
        callback = _bound_callback(owner=owner, ledger=ledger, lifecycle=lifecycle)
        failures: list[BaseException] = []

        def revoke() -> None:
            try:
                callback.revoke()
            except BaseException as exc:
                failures.append(exc)

        thread = Thread(target=revoke)
        thread.start()
        thread.join()
        callback.revoke()

        self.assertEqual(failures, [])
        self.assertTrue(owner.revoked)
        self.assertEqual(ledger.calls, [])
        self.assertIsNone(callback.terminal_move)
        self.assertIsNone(callback.completed_move)
        with self.assertRaises(SequentialMemoryRecallUnavailable):
            callback.recall()
        self.assertEqual(owner.invocation_count, 0)

    def test_host_freeze_retires_an_unused_callback_without_creating_a_move(self) -> None:
        ledger = _Ledger()
        owner = _Owner(state="empty", items=())
        callback = _bound_callback(owner=owner, ledger=ledger, lifecycle=_Lifecycle())

        callback.retire_for_host_freeze()

        self.assertTrue(owner.retired_unused)
        self.assertEqual(ledger.calls, [])
        self.assertIsNone(callback.terminal_move)
        with self.assertRaises(SequentialMemoryRecallUnavailable):
            callback.recall()

    def test_cancellation_freeze_does_not_revoke_an_active_recall_effect(self) -> None:
        ledger = _Ledger()
        owner = _BlockingOwner()
        callback = _bound_callback(owner=owner, ledger=ledger, lifecycle=_Lifecycle())
        failures: list[BaseException] = []

        def cancel() -> None:
            try:
                if not owner.effect_started.wait(timeout=5):
                    raise AssertionError("Recall effect did not start")
                callback.retire_for_host_freeze()
                if owner.revoked:
                    raise AssertionError("active Recall custody was revoked")
            except BaseException as exc:
                failures.append(exc)
            finally:
                owner.release_effect.set()

        thread = Thread(target=cancel)
        thread.start()
        result = callback.recall()
        thread.join(timeout=5)

        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(result.state, "empty")
        self.assertTrue(owner.revoked)
        self.assertIsNotNone(callback.completed_move)

    def test_intent_readback_failure_precedes_original_input_disclosure(self) -> None:
        ledger = _Ledger(tamper_intent_readback=True)
        owner = _Owner(state="empty", items=())

        with self.assertRaises(SequentialMemoryRecallUnavailable):
            _bound_callback(owner=owner, ledger=ledger, lifecycle=_Lifecycle()).recall()

        self.assertEqual(owner.invocation_count, 0)
        self.assertNotIn("append_outcome", ledger.calls)
        self.assertNotIn("create_relation", ledger.calls)
        self.assertTrue(owner.revoked)

    def test_unclassified_owner_exception_never_guesses_t2_or_relation(self) -> None:
        ledger = _Ledger()
        owner = _Owner(state="empty", items=(), raise_during_effect=True)

        with self.assertRaisesRegex(RuntimeError, "outcome is unknown"):
            callback = _bound_callback(owner=owner, ledger=ledger, lifecycle=_Lifecycle())
            callback.recall()

        self.assertEqual(owner.invocation_count, 1)
        self.assertNotIn("append_outcome", ledger.calls)
        self.assertEqual(ledger.relations, {})
        self.assertTrue(owner.revoked)
        self.assertIsNone(callback.terminal_move)


class _Lifecycle:
    def __init__(self) -> None:
        self.move_metadata: Mapping[str, Any] = {}
        self.revision = 1

    def invoke_memory_recall(
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: Any,
        execute_effect: Callable[..., SequentialMoveEffect[Any]],
    ) -> SequentialMoveCallbackResult[Any]:
        move_metadata = facts.bind_admission_revision(self.revision)
        self.move_metadata = move_metadata
        running = _move(MoveState.RUNNING, payload=move_metadata)
        with self.storage.write("fixture.recall.intent") as phase:
            intent = facts.append_memory_recall_intent_in_current_transaction(
                scope=phase.scope,
                storage_phase=phase,
                move=running,
                callback_ordinal=1,
            )
            facts.require_memory_recall_intent_readback(
                move=running,
                evidence=intent,
                storage_phase=phase,
            )
        facts.acknowledge_intent_commit(move=running, intent=intent)
        effect = execute_effect(move=running, intent=intent)
        closed = replace(running, state=effect.terminal_state)
        with self.storage.write("fixture.recall.terminal") as phase:
            terminal = facts.append_memory_recall_terminal_in_current_transaction(
                scope=phase.scope,
                storage_phase=phase,
                move=running,
                intent=intent,
                effect=effect,
            )
            facts.require_memory_recall_terminal_readback(
                move=closed,
                intent=intent,
                effect=effect,
                terminal=terminal,
                storage_phase=phase,
            )
        return SequentialMoveCallbackResult(
            callback_ordinal=1,
            role=SequentialMoveRole.MEMORY_RECALL,
            move=closed,
            intent=intent,
            terminal=terminal,
            value=effect.value,
        )


class _SQLiteSession:
    def __init__(self, storage) -> None:
        self._storage = storage

    def require_callback_admission_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
        storage_phase,
    ) -> int:
        self._storage.require_phase(storage_phase, scope=scope)
        if role is not SequentialMoveRole.MEMORY_RECALL or callback_ordinal != 1:
            raise RuntimeError("fixture callback admission mismatch")
        return 1

    def require_callback_delegation_revision(
        self,
        *,
        run_id: str,
        delegation_id: str,
        delegation_scope_digest: str,
        binding_digest: str,
        worker_generation_id: str,
    ) -> int:
        if (
            not run_id
            or delegation_id != _DELEGATION_ID
            or delegation_scope_digest != _DIGEST
            or binding_digest != _DIGEST
            or worker_generation_id != _WORKER_GENERATION_ID
        ):
            raise RuntimeError("fixture callback delegation changed")
        return 1

    def accept_callback_settlement(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move: Move,
    ) -> bool:
        return (
            role is SequentialMoveRole.MEMORY_RECALL
            and callback_ordinal == 1
            and type(move.id) is str
        )


class _Owner:
    def __init__(
        self,
        *,
        state: str,
        items: tuple[SequentialMemoryRecallItem, ...],
        failure_reason: str | None = None,
        raise_during_effect: bool = False,
    ) -> None:
        self.state = state
        self.items = items
        self.failure_reason = failure_reason
        self.raise_during_effect = raise_during_effect
        self.draft: SequentialMemoryRecallIntentDraft | None = None
        self.original_input: tuple[str, ...] | None = None
        self.invocation_count = 0
        self.revoked = False
        self.retired_unused = False
        self.acknowledged_intent = None

    def prepare_intent(
        self,
        *,
        parent_operation_id: str,
        storage_phase=None,
    ) -> SequentialMemoryRecallIntentDraft:
        payload = {
            "schema_version": 1,
            "operation_id": _OPERATION_ID,
            "parent_operation_id": parent_operation_id,
            "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
            "provider_ordinal": 0,
            "provider_required": True,
            "selected_provider_id": "memory.recall.provider",
            "selected_provider_plugin_id": "plugin.memory",
            "contract_steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_RECALL_CONTRACT_ID,
            "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
            "activated_manifest_digest": _DIGEST,
            "runtime_artifact_revision": _RUNTIME_REVISION,
            "binding_schema_id": "memory.recall.binding.v1",
            "binding_digest": _DIGEST,
            "authority_scope_schema_id": "memory.recall.authority_scope.v1",
            "authority_scope_digest": _DIGEST,
            "payload_persisted": False,
            "response_data_persisted": False,
        }
        self.draft = SequentialMemoryRecallIntentDraft(
            actor_id="plugin.agent",
            payload=payload,
        )
        return self.draft

    def acknowledge_intent_commit(self, *, move_id, intent_event):
        if (
            self.acknowledged_intent is not None
            or self.draft is None
            or intent_event.payload != self.draft.payload
        ):
            raise AssertionError("Exact intent must be acknowledged only once")
        self.acknowledged_intent = (move_id, intent_event.id)

    def invoke_once(
        self,
        *,
        original_input: tuple[str, ...],
        move_id: str,
        intent_event_id: str,
        revalidate: Callable[[], str | None],
    ) -> SequentialMemoryRecallEffectResult:
        self.invocation_count += 1
        self.original_input = original_input
        if self.raise_during_effect:
            raise RuntimeError("private provider detail")
        if (
            self.acknowledged_intent != (move_id, intent_event_id)
            or move_id != _MOVE_ID
            or intent_event_id != _INTENT_ID
            or revalidate() is not None
        ):
            raise AssertionError("effect identity was not current")
        if self.draft is None:
            raise AssertionError("intent was not prepared")
        success = self.state in {"empty", "contributed"}
        payload = dict(self.draft.payload) | {
            "outcome_state": "success" if success else "failed",
            "outcome_reason": (
                MEMORY_RECALL_SUCCEEDED_REASON
                if success
                else MEMORY_OPERATION_PROVIDER_FAILED_REASON
            ),
            "recall_item_count": len(self.items) if success else None,
            "observe_disposition": None,
        }
        return SequentialMemoryRecallEffectResult(
            state=self.state,
            items=self.items,
            outcome_payload=payload,
            failure_reason=self.failure_reason,
        )

    def revoke(self) -> None:
        self.revoked = True

    def retire_unused_for_host_freeze(self) -> None:
        self.retired_unused = True
        self.revoked = True


class _BlockingOwner(_Owner):
    def __init__(self) -> None:
        super().__init__(state="empty", items=())
        self.effect_started = ThreadEvent()
        self.release_effect = ThreadEvent()

    def invoke_once(
        self,
        *,
        original_input: tuple[str, ...],
        move_id: str,
        intent_event_id: str,
        revalidate: Callable[[], str | None],
    ) -> SequentialMemoryRecallEffectResult:
        self.effect_started.set()
        if not self.release_effect.wait(timeout=5):
            raise AssertionError("cancellation freeze did not release Recall")
        return super().invoke_once(
            original_input=original_input,
            move_id=move_id,
            intent_event_id=intent_event_id,
            revalidate=revalidate,
        )


class _Ledger:
    def __init__(self, *, tamper_intent_readback: bool = False) -> None:
        self.tamper_intent_readback = tamper_intent_readback
        self.events: dict[str, Event] = {}
        self.relations: dict[str, Relation] = {}
        self.calls: list[str] = []

    def require_active(self, scope: TransactionScope) -> None:
        self._require_scope(scope)

    def append_in_current_transaction(self, *, scope, **fields):
        self._require_scope(scope)
        return self.append(**fields)

    def append(
        self,
        *,
        event_type: str,
        actor_id: str,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        if source != MEMORY_OPERATION_EVENT_SOURCE:
            raise AssertionError("wrong event source")
        if event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
            event_id, sequence, call = _INTENT_ID, 1, "append_intent"
        elif event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE:
            event_id, sequence, call = _OUTCOME_ID, 2, "append_outcome"
        else:
            raise AssertionError("wrong event type")
        self.calls.append(call)
        event = _event(
            event_id=event_id,
            sequence=sequence,
            event_type=event_type,
            actor_id=actor_id,
            payload=payload,
        )
        self.events[event.id] = event
        return event

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: tuple[Any, ...],
        actor_id: str,
    ) -> Relation:
        self._require_scope(scope)
        self.calls.append("create_relation")
        if actor_id != "plugin.agent":
            raise AssertionError("wrong relation actor")
        relation = Relation(
            id=_RELATION_ID,
            relation_type=relation_type,
            participants=participants,
            source_event_id=_RELATION_SOURCE_ID,
            created_at=_NOW,
        )
        self.relations[relation.id] = relation
        return relation

    def get_event(self, event_id: str) -> Event | None:
        if event_id == _INTENT_ID:
            self.calls.append("get_event:intent")
            if self.tamper_intent_readback:
                return None
        else:
            self.calls.append("get_event:outcome")
        return self.events.get(event_id)

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        operation_id: str | None = None,
        limit: int | None = None,
    ) -> tuple[Event, ...]:
        return tuple(
            event
            for event in self.events.values()
            if event.event_type in event_types
            and (operation_id is None or event.payload.get("operation_id") == operation_id)
        )[:limit]

    def get_relation(self, relation_id: str) -> Relation | None:
        self.calls.append("get_relation")
        return self.relations.get(relation_id)

    @staticmethod
    def _require_scope(scope: TransactionScope) -> None:
        if type(scope) is not TransactionScope:
            raise AssertionError("transaction scope was absent")


def _bound_callback(
    *,
    owner: _Owner,
    ledger: _Ledger,
    lifecycle: _Lifecycle,
    delegation_revision: int = 1,
) -> SequentialMemoryRecallCallback:
    lifecycle.revision = delegation_revision
    provider = MemoryCallbackStorageFixture(ledger)
    lifecycle.storage = RunStorage(provider, provider.history)
    identity = SequentialMemoryRecallIdentity(
        invocation_id=_INVOCATION_ID,
        run_id=_RUN_ID,
        agent_provider_id="agent.provider",
        agent_provider_plugin_id="plugin.agent",
        binding_digest=_DIGEST,
        authority_scope_schema_id="agent.run.sequential.authority_scope.v1",
        authority_scope_digest=_DIGEST,
        delegation_id=_DELEGATION_ID,
        delegation_scope_digest=_DIGEST,
        delegation_revision_at_admission=1,
        memory_provider_id="memory.recall.provider",
        memory_plugin_id="plugin.memory",
        memory_binding_digest=_DIGEST,
        memory_authority_scope_digest=_DIGEST,
    )
    facts = SequentialMemoryRecallFacts(
        identity=identity,
        owner=owner,
        storage=lifecycle.storage,
    )
    return SequentialMemoryRecallCallback(
        memory_mode="bound",
        identity=identity,
        original_input=("original first", "original second"),
        owner=owner,
        lifecycle=lifecycle,
        facts=facts,
        revalidate=lambda: None,
    )


def _move(
    state: MoveState,
    *,
    payload: Mapping[str, Any],
) -> Move:
    return Move(
        id=_MOVE_ID,
        run_id=_RUN_ID,
        sequence=1,
        move_type=SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
        state=state,
        payload=payload,
        created_at=_NOW,
        updated_at=_NOW,
    )


def _event(
    *,
    event_id: str,
    sequence: int,
    event_type: str,
    actor_id: str,
    payload: Mapping[str, Any],
) -> Event:
    return Event(
        sequence=sequence,
        id=event_id,
        event_type=event_type,
        actor_id=actor_id,
        source=MEMORY_OPERATION_EVENT_SOURCE,
        payload=payload,
        created_at=_NOW,
    )


if __name__ == "__main__":
    unittest.main()
