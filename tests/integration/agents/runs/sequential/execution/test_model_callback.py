from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model import (
    facts as model_callback_facts,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.callback import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    SequentialAgentModelCallback,
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentModelLayoutReference,
    SequentialAgentResolvedModelLayout,
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.model import (
    _model_fact_ledger,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.models.inference.bound_invocations import (
    _preseal_model_inference_child,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.extensions.runtime import JobState, Move, MoveState, RunState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _build_dependency_fixture,
    _retention_dependency,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID
from tests.support.models.inference_provider import grant_scoped_model_infer

_INVOCATION_ID = "11111111-1111-4111-8111-111111111111"
_DELEGATION_ID = "22222222-2222-4222-8222-222222222222"
_WORKER_GENERATION_ID = "33333333-3333-4333-8333-333333333333"
_BINDING_DIGEST = "sha256:" + ("1" * 64)
_AUTHORITY_DIGEST = "sha256:" + ("2" * 64)
_DELEGATION_DIGEST = "sha256:" + ("3" * 64)
_INPUT_SENTINEL = "private input must remain process-local"
_RAW_PROVIDER_SECRET = "raw-provider-secret-must-not-persist"

_MODEL_FACT_EVENT_TYPES = (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)


class SequentialAgentModelCallbackTests(unittest.TestCase):
    def test_model_metadata_uses_owned_phases_without_reloading_runtime(self):
        from branespace.app.services.models.inference import bound_invocations

        inspect = model_callback_facts._inspect_current_inference_child
        with tempfile.TemporaryDirectory() as root, _model_harness(Path(root)) as harness:
            phases = []

            def observe(**arguments):
                phase = harness.callback._storage._phase
                self.assertIsNotNone(phase)
                self.assertIs(arguments["storage_session"], phase.session)
                phases.append(phase.operation)
                return inspect(**arguments)

            with (
                patch.object(model_callback_facts, "_inspect_current_inference_child", observe),
                patch.object(
                    bound_invocations,
                    "load_plugin_runtime_providers",
                    side_effect=AssertionError("unowned runtime reload"),
                ),
            ):
                result = harness.callback.invoke(layout=_layout(), generation={})
            self.assertEqual(result["output"], [{"type": "text", "text": "retain"}])
            self.assertEqual(harness.provider_call_count, 1)
            self.assertEqual(phases, ["move.intent", "sequential_model_effect_current"])

    def test_callback_refreshes_delegation_revision_before_move_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _model_harness(Path(tmpdir)) as harness:
            harness.session.delegation_revision = 3

            harness.callback.invoke(layout=_layout(), generation={})

            moves = harness.runtime_store.list_moves_for_run(harness.run_id)
            self.assertEqual(len(moves), 1)
            self.assertEqual(moves[0].payload["delegation_revision_at_admission"], 3)

    def test_success_invokes_one_exact_leaf_and_persists_only_content_free_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _model_harness(Path(tmpdir)) as harness:
            captured_requests: list[Any] = []
            exact_sink = model_callback_facts._invoke_typed_model_inference_provider

            def capture_sink(prepared: Any, **kwargs: Any) -> Any:
                captured_requests.append(prepared.request_envelope.payload)
                return exact_sink(prepared, **kwargs)

            with patch.object(
                model_callback_facts,
                "_invoke_typed_model_inference_provider",
                side_effect=capture_sink,
            ):
                result = harness.callback.invoke(
                    layout=_layout(),
                    generation={"max_output_tokens": 73},
                )

            self.assertEqual(
                result,
                {
                    "schema_id": "agent.run.sequential.model_callback_result.v1",
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "retain"}],
                    "stop_reason": None,
                },
            )
            self.assertEqual(harness.provider_call_count, 1)
            self.assertEqual(len(captured_requests), 1)
            self.assertEqual(
                captured_requests[0]["input"],
                [
                    {"type": "text", "text": _INPUT_SENTINEL},
                    {"type": "text", "text": "private transient input"},
                ],
            )
            self.assertEqual(captured_requests[0]["generation"], {"max_output_tokens": 73})
            self.assertEqual(
                captured_requests[0]["model"]["requested_model_id"], RETENTION_MODEL_ID
            )

            moves = harness.runtime_store.list_moves_for_run(harness.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.COMPLETED)
            facts = harness.events.list_events_by_type(event_types=_MODEL_FACT_EVENT_TYPES)
            self.assertEqual(
                tuple(event.event_type for event in facts),
                (
                    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                ),
            )
            selection = facts[0]
            self.assertEqual(
                selection.payload["layout_entries"],
                [
                    {"position": 1, "kind": "base", "handle_ordinal": 0},
                    {"position": 2, "kind": "transient", "handle_ordinal": 7},
                ],
            )
            relation = harness.relations.list_relations_for_target_by_types(
                target_type="move",
                target_id=moves[0].id,
                relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                limit=2,
            )
            self.assertEqual(len(relation), 1)
            self.assertEqual(
                tuple((part.position, part.role) for part in relation[0].participants),
                (
                    (1, "move"),
                    (2, "model_inference_intent_event"),
                    (3, "model_invocation_started_event"),
                    (4, "model_invocation_terminal_event"),
                    (5, "model_inference_trace_event"),
                ),
            )
            durable_repr = repr((moves, tuple(event.payload for event in facts), relation))
            self.assertNotIn(_INPUT_SENTINEL, durable_repr)
            self.assertNotIn("private transient input", durable_repr)
            self.assertNotIn("retain", durable_repr)

    def test_success_callback_repeats_with_contiguous_moves_and_same_bound_leaf(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _model_harness(Path(tmpdir)) as harness:
            selected_leaves: list[tuple[str, str, str]] = []
            exact_sink = model_callback_facts._invoke_typed_model_inference_provider

            def capture_leaf(prepared: Any, **kwargs: Any) -> Any:
                request = prepared.request_envelope
                selected_leaves.append(
                    (
                        request.selected_provider_id,
                        request.selected_provider_plugin_id,
                        request.payload["model"]["requested_model_id"],
                    )
                )
                return exact_sink(prepared, **kwargs)

            with patch.object(
                model_callback_facts,
                "_invoke_typed_model_inference_provider",
                side_effect=capture_leaf,
            ):
                first = harness.callback.invoke(layout=_layout(), generation={})
                second = harness.callback.invoke(
                    layout=_layout(),
                    generation={"max_output_tokens": 19},
                )

            self.assertEqual(first, second)
            self.assertEqual(harness.provider_call_count, 2)
            self.assertEqual(
                selected_leaves,
                [
                    (MODEL_INFER_PROVIDER_ID, MODEL_PROVIDER_PLUGIN_ID, RETENTION_MODEL_ID),
                    (MODEL_INFER_PROVIDER_ID, MODEL_PROVIDER_PLUGIN_ID, RETENTION_MODEL_ID),
                ],
            )
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)
            self.assertEqual([move.sequence for move in moves], [1, 2])
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
            self.assertEqual(
                [check[2] for check in harness.session.currentness_checks],
                [1, 2],
            )
            self.assertTrue(
                all(check[0] == harness.run_id for check in harness.session.currentness_checks)
            )
            self.assertTrue(
                all(check[3] == _BINDING_DIGEST for check in harness.session.currentness_checks)
            )
            self.assertTrue(
                all(
                    check[4] == _WORKER_GENERATION_ID
                    for check in harness.session.currentness_checks
                )
            )

    def test_memory_recall_linkage_rejection_precedes_move_and_private_disclosure(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _model_harness(Path(tmpdir), memory_mode="bound") as harness,
        ):
            unrelated_recall = Move(
                id="44444444-4444-4444-8444-444444444444",
                run_id="55555555-5555-4555-8555-555555555555",
                sequence=1,
                move_type="agent.run.memory_recall.v1",
                state=MoveState.COMPLETED,
                payload={},
                created_at="2026-08-01T12:00:00Z",
                updated_at="2026-08-01T12:00:00Z",
            )
            layout = SequentialAgentResolvedModelLayout(
                references=(SequentialAgentModelLayoutReference(kind="memory", handle_ordinal=0),),
                text_inputs=(_INPUT_SENTINEL,),
                memory_recall_move=unrelated_recall,
            )

            with self.assertRaises(SequentialAgentModelCallbackUnavailable):
                harness.callback.invoke(layout=layout, generation={})

            self.assertEqual(harness.provider_call_count, 0)
            self.assertEqual(harness.runtime_store.list_moves_for_run(harness.run_id), ())
            self.assertEqual(
                harness.events.list_events_by_type(event_types=_MODEL_FACT_EVENT_TYPES),
                (),
            )

    def test_currentness_and_grant_drift_fail_before_the_bound_leaf_effect(self) -> None:
        scenarios = ("session", "grant")
        for scenario in scenarios:
            with (
                self.subTest(scenario=scenario),
                tempfile.TemporaryDirectory() as tmpdir,
                _model_harness(Path(tmpdir)) as harness,
            ):
                original = model_callback_facts.SequentialModelMoveFacts.execute_effect
                child = harness.callback._custody.child
                if scenario == "session":
                    harness.session.effect_state = "binding_changed"
                expected_reason = "binding_changed" if scenario == "session" else "authority_denied"

                def before_effect(
                    owner,
                    *,
                    scenario=scenario,
                    child=child,
                    original=original,
                    harness=harness,
                    **values,
                ):
                    if scenario == "grant":
                        with harness.callback._storage.provider.session() as writer:
                            result = ScopedPermissionGrantService(
                                grants=writer.scoped_permissions,
                                events=writer.events,
                                transactions=writer,
                            ).revoke(
                                caller_plugin_id=child.caller_activation.plugin_id,
                                capability_name=MODEL_INFER_CAPABILITY_NAME,
                                risk_class=RiskClass.HIGH,
                                authority_scope_schema_id=child.authority_scope.schema_id,
                                authority_scope_digest=child.authority_scope.digest,
                                actor_id="fixture.operator",
                            )
                            self.assertTrue(result.grant_found)
                    return original(owner, **values)

                with (
                    patch.object(
                        model_callback_facts.SequentialModelMoveFacts,
                        "execute_effect",
                        before_effect,
                    ),
                    self.assertRaises(SequentialAgentModelCallbackUnavailable) as raised,
                ):
                    harness.callback.invoke(layout=_layout(), generation={})

                self.assertEqual(raised.exception.reason_code, expected_reason)
                self.assertEqual(harness.provider_call_count, 0)
                moves = harness.runtime_store.list_moves_for_run(harness.run_id)
                self.assertEqual(len(moves), 1)
                self.assertIs(moves[0].state, MoveState.FAILED)
                facts = harness.events.list_events_by_type(event_types=_MODEL_FACT_EVENT_TYPES)
                self.assertEqual(
                    tuple(event.event_type for event in facts),
                    (
                        SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                        AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                        MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    ),
                )
                self.assertEqual(
                    harness.relations.list_relations_for_target_by_types(
                        target_type="move",
                        target_id=moves[0].id,
                        relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                        limit=2,
                    ),
                    (),
                )

    def test_known_provider_failure_forms_one_failed_tail_without_relation_or_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _model_harness(Path(tmpdir)) as harness:
            calls = 0

            def provider_failed(prepared: Any, **_kwargs: Any) -> Any:
                nonlocal calls
                calls += 1
                preparation = prepared.preparation
                return CapabilityProviderInvocationResult(
                    app_home=preparation.app_home,
                    command_name=preparation.command_name,
                    command_origin=preparation.command_origin,
                    command_allowed=preparation.command_allowed,
                    command_reason=preparation.command_reason,
                    caller_plugin_id=preparation.caller_plugin_id,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    requested_provider_id=preparation.requested_provider_id,
                    invocation_state="provider_failed",
                    invocation_reason=_RAW_PROVIDER_SECRET,
                    preparation=preparation,
                    request_envelope=prepared.request_envelope,
                    response_envelope=None,
                    provider_error_type=_RAW_PROVIDER_SECRET,
                    provider_error_reason=_RAW_PROVIDER_SECRET,
                    response_error=None,
                )

            with patch.object(
                model_callback_facts,
                "_invoke_typed_model_inference_provider",
                side_effect=provider_failed,
            ):
                with self.assertRaises(SequentialAgentModelCallbackUnavailable) as raised:
                    harness.callback.invoke(layout=_layout(), generation={})
                with self.assertRaises(SequentialAgentModelCallbackUnavailable):
                    harness.callback.invoke(layout=_layout(), generation={})

            self.assertEqual(raised.exception.reason_code, "provider_failed")
            self.assertEqual(calls, 1)
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.FAILED)
            self.assertEqual(harness.callback.terminal_move, moves[0])
            self.assertEqual(
                harness.relations.list_relations_for_target_by_types(
                    target_type="move",
                    target_id=moves[0].id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=2,
                ),
                (),
            )
            facts = harness.events.list_events_by_type(event_types=_MODEL_FACT_EVENT_TYPES)
            self.assertEqual(
                tuple(event.event_type for event in facts),
                (
                    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_FAILED_EVENT_TYPE,
                    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                ),
            )
            self.assertNotIn(_RAW_PROVIDER_SECRET, repr(tuple(event.payload for event in facts)))

    def test_unknown_provider_outcome_leaves_running_move_and_never_guesses_t2_or_retries(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _model_harness(Path(tmpdir)) as harness:
            calls = 0

            def uncertain_provider(*_args: Any, **_kwargs: Any) -> Any:
                nonlocal calls
                calls += 1
                raise RuntimeError(_RAW_PROVIDER_SECRET)

            with patch.object(
                model_callback_facts,
                "_invoke_typed_model_inference_provider",
                side_effect=uncertain_provider,
            ):
                with self.assertRaises(SequentialMoveOutcomeUnknown):
                    harness.callback.invoke(layout=_layout(), generation={})
                self.assertIsNone(harness.callback.terminal_move)
                with self.assertRaises(SequentialAgentModelCallbackUnavailable):
                    harness.callback.invoke(layout=_layout(), generation={})
                with self.assertRaises(SequentialMoveLifecycleUnavailable):
                    harness.owner.invoke_model_move(
                        move_metadata={},
                        facts=object(),
                        execute_effect=object(),
                    )

            self.assertEqual(calls, 1)
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.RUNNING)
            facts = harness.events.list_events_by_type(event_types=_MODEL_FACT_EVENT_TYPES)
            self.assertEqual(
                tuple(event.event_type for event in facts),
                (
                    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                ),
            )
            self.assertNotIn(_RAW_PROVIDER_SECRET, repr(tuple(event.payload for event in facts)))
            self.assertEqual(
                harness.relations.list_relations_for_target_by_types(
                    target_type="move",
                    target_id=moves[0].id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=2,
                ),
                (),
            )


class _SessionCustody:
    def __init__(self, storage) -> None:
        self._storage = storage
        self.currentness_checks: list[tuple[str, str, int, str, str]] = []
        self.effect_state: str | None = None
        self.delegation_revision = 1

    def require_callback_delegation_revision(
        self,
        *,
        run_id: str,
        delegation_id: str,
        delegation_scope_digest: str,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase,
    ) -> int:
        self._storage.require_phase(storage_phase, scope=None)
        if (
            not run_id
            or delegation_id != _DELEGATION_ID
            or delegation_scope_digest != _DELEGATION_DIGEST
            or binding_digest != _BINDING_DIGEST
            or worker_generation_id != _WORKER_GENERATION_ID
        ):
            raise RuntimeError("fixture callback delegation currentness changed")
        return self.delegation_revision

    def require_callback_admission_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
        storage_phase,
    ) -> int:
        self._storage.require_phase(storage_phase, scope=scope)
        if role is not SequentialMoveRole.MODEL_INFERENCE or callback_ordinal < 1:
            raise RuntimeError("fixture callback admission is invalid")
        return self.delegation_revision

    def accept_callback_settlement(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move: Move,
    ) -> bool:
        return (
            role is SequentialMoveRole.MODEL_INFERENCE and callback_ordinal >= 1 and bool(move.id)
        )

    def model_effect_currentness(
        self,
        *,
        run_id: str,
        move_id: str,
        callback_ordinal: int,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase,
    ) -> str | None:
        self._storage.require_phase(storage_phase, scope=None)
        self.currentness_checks.append(
            (run_id, move_id, callback_ordinal, binding_digest, worker_generation_id)
        )
        return self.effect_state


@dataclass(slots=True)
class _Harness:
    app_home: Path
    callback: SequentialAgentModelCallback
    owner: SequentialAgentMoveLifecycleOwner
    run_id: str
    runtime_store: SQLiteRuntimeStore
    events: SQLiteEventStore
    relations: SQLiteRelationStore
    session: _SessionCustody
    model_call_log: Path
    connection: Any

    @property
    def provider_call_count(self) -> int:
        if not self.model_call_log.exists():
            return 0
        return len(self.model_call_log.read_text(encoding="utf-8").splitlines())


@contextmanager
def _model_harness(root: Path, *, memory_mode: str = "disabled"):
    fixture, model_call_log = _build_dependency_fixture(root)
    with ExitStack() as resources:
        resources.callback(fixture.runtime.close)
        dependency = _retention_dependency(fixture)
        grant_scoped_model_infer(
            fixture.app_home,
            caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
            provider_id=MODEL_INFER_PROVIDER_ID,
            provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            model_id=RETENTION_MODEL_ID,
            provider_class="deterministic_test",
            data_egress_class="none",
            connection_type_id=None,
        )

        mounted = mount_plugin_runtime(
            home=fixture.app_home,
            loading_result=fixture.runtime,
            source_roots=(fixture.source_root,),
        )
        resources.callback(lambda: asyncio.run(mounted.stop()))
        publication = fixture.runtime._publication_metadata
        child = _preseal_model_inference_child(
            caller_activation=dependency.caller_activation,
            provider=dependency.provider,
            provider_activation=dependency.provider_activation,
            provider_contract=dependency.provider_contract,
            authority_scope=dependency.authority_scope,
            loading_result=fixture.runtime,
            app_home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=mounted,
            storage_provider=publication.storage_provider,
        )

        connection = connect_existing_database(database_path(fixture.app_home))
        resources.callback(connection.close)
        runtime_store = SQLiteRuntimeStore(connection)
        events = SQLiteEventStore(connection)
        relations = SQLiteRelationStore(connection)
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
                    "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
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
                actor_id=PROVIDER_ONE_PLUGIN_ID,
            )
            run = runtime.transition_run_in_current_transaction(
                scope=scope,
                run_id=run.id,
                state=RunState.RUNNING,
                actor_id=PROVIDER_ONE_PLUGIN_ID,
            )

        storage = resources.enter_context(
            closing(
                RunStorage(
                    publication.storage_provider,
                    publication.history,
                )
            )
        )
        session = _SessionCustody(storage)
        owner = SequentialAgentMoveLifecycleOwner(
            job=job,
            run=run,
            actor_id=PROVIDER_ONE_PLUGIN_ID,
            storage=storage,
            session=session,
        )
        identity = SequentialAgentModelCallbackIdentity(
            invocation_id=_INVOCATION_ID,
            job_id=job.id,
            run_id=run.id,
            initiator=AgentRunInitiator.for_local_operator(
                command_origin=LOCAL_CLI_COMMAND_ORIGIN
            ).payload,
            agent_provider_id="ai.branespace.fixture.sequential_agent",
            agent_provider_plugin_id=PROVIDER_ONE_PLUGIN_ID,
            binding_digest=_BINDING_DIGEST,
            authority_scope_schema_id="agent.run.sequential.authority_scope.v1",
            authority_scope_digest=_AUTHORITY_DIGEST,
            delegation_id=_DELEGATION_ID,
            delegation_scope_digest=_DELEGATION_DIGEST,
            delegation_revision_at_admission=1,
            model_provider_id=MODEL_INFER_PROVIDER_ID,
            model_provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            model_id=RETENTION_MODEL_ID,
            model_authority_scope_schema_id=child.authority_scope.schema_id,
            model_authority_scope_digest=child.authority_scope.digest,
            memory_mode=memory_mode,
            worker_generation_id=_WORKER_GENERATION_ID,
        )
        callback = SequentialAgentModelCallback(
            identity=identity,
            custody=SequentialBoundModelEffectCustody(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                child=child,
            ),
            session=session,
            storage=storage,
            ledger_for_phase=_model_fact_ledger,
            lifecycle=owner,
        )
        yield _Harness(
            app_home=fixture.app_home,
            callback=callback,
            owner=owner,
            run_id=run.id,
            runtime_store=runtime_store,
            events=events,
            relations=relations,
            session=session,
            model_call_log=model_call_log,
            connection=connection,
        )


def _layout() -> SequentialAgentResolvedModelLayout:
    return SequentialAgentResolvedModelLayout(
        references=(
            SequentialAgentModelLayoutReference(kind="base", handle_ordinal=0),
            SequentialAgentModelLayoutReference(kind="transient", handle_ordinal=7),
        ),
        text_inputs=(_INPUT_SENTINEL, "private transient input"),
    )


if __name__ == "__main__":
    unittest.main()
