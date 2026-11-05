from __future__ import annotations

import asyncio
import copy
import pickle
import tempfile
import threading
import unittest
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialComputerOperationPreparation,
    SequentialRunComputerResourcePreparation,
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    computer as computer_currentness_module,
)
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    currentness as currentness_module,
)
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    runtime as runtime_currentness_module,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialFixtureComputerCurrentnessProof,
    _mint_sequential_fixture_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SequentialExecutionCurrentnessState,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
    SequentialAgentExecutionCurrentnessUnavailable,
    capture_sequential_agent_execution_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    SequentialRunDelegationScopeSeed,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.models.inference.bound_invocations import (
    _CurrentInferenceChild,
    _CurrentInferenceChildState,
    _PresealedModelInferenceChild,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    SQLiteComputerDelegationPolicyStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    reserve_sequential_run_delegation_operation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
    ComputerDelegationPolicyDenied,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.computer.resources.mounts import (
    _facet,
    _FakeSupervisorManager,
    _host_facts,
    _loading_result,
    _valid_resolver,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    _build_dependency_fixture,
    _retention_dependency,
)

_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_WORKER_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
_OTHER_WORKER_GENERATION_ID = "10000000-0000-4000-8000-000000000002"
_RUN_CHALLENGE_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"


class SequentialAgentCurrentnessTests(unittest.TestCase):
    def test_exact_custody_is_noncopyable_and_current_across_all_callback_barriers(
        self,
    ) -> None:
        with _currentness_harness() as harness:
            self.assertIsInstance(
                harness.custody,
                SequentialAgentExecutionCurrentnessCustody,
            )
            with self.assertRaisesRegex(TypeError, "noncopyable"):
                copy.copy(harness.custody)
            with self.assertRaisesRegex(TypeError, "nonserializable"):
                pickle.dumps(harness.custody)

            with closing(RunStorage(
                harness.claim._storage_provider, harness.claim._history,
            )) as storage:
                predicate = harness.claim.bind_move_session_predicate(
                    currentness=harness.custody,
                    storage=storage,
                )
                with storage.write("fixture.move") as phase:
                    scope = phase.scope
                    runtime = phase.session.runtime_commands
                    revision = predicate.require_callback_admission_in_current_transaction(
                        scope=scope, storage_phase=phase,
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    )
                    move = runtime.create_move_in_current_transaction(
                        scope=scope,
                        run_id=harness.claim.run.id,
                        move_type=SequentialMoveRole.MODEL_INFERENCE.move_type,
                        payload={"schema_id": "fixture.model.intent.v1"},
                        actor_id=harness.claim.binding.payload["agent_provider_plugin_id"],
                    )
                    move = runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.RUNNING,
                        actor_id=harness.claim.binding.payload["agent_provider_plugin_id"],
                    )
                self.assertEqual(revision, 1)
                with storage.write("fixture.move") as phase:
                    scope = phase.scope
                    runtime = phase.session.runtime_commands
                    move = runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.COMPLETED,
                        actor_id=harness.claim.binding.payload["agent_provider_plugin_id"],
                    )
                self.assertTrue(
                    predicate.accept_callback_settlement(
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                        move=move,
                    )
                )
                self.assertTrue(
                    predicate.frame_delivery_is_current(
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    )
                )

            lifecycle = harness.observe(harness.custody.inspect_lifecycle_currentness,
                phase=(SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION),
                job=harness.claim.job,
                run=harness.claim.run,
                delegation=harness.claim.delegation,
            )
            self.assertIs(lifecycle, SEQUENTIAL_EXECUTION_CURRENT)

    def test_model_effect_revalidates_running_move_and_exact_worker_generation(self) -> None:
        with _currentness_harness() as harness:
            with closing(RunStorage(
                harness.claim._storage_provider, harness.claim._history,
            )) as storage:
                predicate = harness.claim.bind_move_session_predicate(
                    currentness=harness.custody,
                    storage=storage,
                )
                with storage.write("fixture.move") as phase:
                    scope = phase.scope
                    runtime = phase.session.runtime_commands
                    predicate.require_callback_admission_in_current_transaction(
                        scope=scope, storage_phase=phase,
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    )
                    move = runtime.create_move_in_current_transaction(
                        scope=scope,
                        run_id=harness.claim.run.id,
                        move_type=SequentialMoveRole.MODEL_INFERENCE.move_type,
                        payload={"schema_id": "fixture.model.intent.v1"},
                        actor_id=harness.claim.binding.payload["agent_provider_plugin_id"],
                    )
                    move = runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.RUNNING,
                        actor_id=harness.claim.binding.payload["agent_provider_plugin_id"],
                    )

            self.assertIsNone(
                harness.observe(harness.custody.model_effect_currentness,
                    run_id=harness.claim.run.id,
                    move_id=move.id,
                    callback_ordinal=1,
                    binding_digest=harness.claim.binding.digest,
                    worker_generation_id=_WORKER_GENERATION_ID,
                )
            )
            self.assertEqual(
                harness.observe(harness.custody.model_effect_currentness,
                    run_id=harness.claim.run.id,
                    move_id=move.id,
                    callback_ordinal=1,
                    binding_digest=harness.claim.binding.digest,
                    worker_generation_id=_OTHER_WORKER_GENERATION_ID,
                ),
                "binding_changed",
            )
            self.assertEqual(
                harness.observe(harness.custody.model_effect_currentness,
                    run_id="20000000-0000-4000-8000-000000000001",
                    move_id=move.id,
                    callback_ordinal=1,
                    binding_digest=harness.claim.binding.digest,
                    worker_generation_id=_WORKER_GENERATION_ID,
                ),
                "binding_changed",
            )

    def test_runtime_artifact_and_mounted_generation_drift_fail_closed(self) -> None:
        with _currentness_harness() as harness:
            wrong_stage = SimpleNamespace(artifacts=(SimpleNamespace(path="replacement.py"),))
            with patch.object(
                computer_currentness_module,
                "verify_plugin_runtime_artifact_stage",
                return_value=wrong_stage,
            ):
                result = harness.observe(harness.custody.inspect_lifecycle_currentness,
                    phase=(SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION),
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                )
            self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)

            physical_lock_id = harness.claim.binding.computer_binding["physical_resource_lock_id"]
            with patch(
                "branespace.data_layer.sqlite.computer_executions.store."
                "SQLiteComputerExecutionStore.list_quarantining_physical_resource_lock_ids",
                return_value=(physical_lock_id,),
            ):
                lifecycle_result = harness.observe(harness.custody.inspect_lifecycle_currentness,
                    phase=(SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION),
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                )
                initial_result = harness.computer_proof.inspect_initial_computer_currentness(
                    binding=harness.claim.binding,
                    authority_scope=harness.claim.authority_scope,
                    run_policy=harness.computer_resource.policy,
                    run_limits=harness.computer_resource.limits,
                    host_generation_id=harness.custody.host_generation_id,
                )
                with self.assertRaisesRegex(
                    RuntimeError,
                    "mounted computer resources unavailable",
                ):
                    harness.custody.prepare_computer_operation(
                        delegation=harness.claim.delegation,
                        run_id=harness.claim.run.id,
                        operation_id="40000000-0000-4000-8000-000000000004",
                    )
            self.assertIs(lifecycle_result, SEQUENTIAL_EXECUTION_CURRENT)
            self.assertIs(initial_result, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)

            harness.runtime_scope.revoke()
            result = harness.observe(harness.custody.inspect_lifecycle_currentness,
                phase=(SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION),
                job=harness.claim.job,
                run=harness.claim.run,
                delegation=harness.claim.delegation,
            )
            self.assertIs(result.state, SequentialExecutionCurrentnessState.DENIED)

    def test_fresh_computer_operation_uses_run_profile_and_private_token_custody(self) -> None:
        with _currentness_harness() as harness:
            operation_id = "40000000-0000-4000-8000-000000000001"
            preparation = harness.custody.prepare_computer_operation(
                delegation=harness.claim.delegation,
                run_id=harness.claim.run.id,
                operation_id=operation_id,
            )
            self.assertIsInstance(preparation, SequentialComputerOperationPreparation)
            self.assertEqual(preparation.operation_id, operation_id)
            self.assertEqual(preparation.binding, harness.claim.binding.computer_binding)
            self.assertEqual(preparation.binding["policy_digest"], preparation.policy.digest)
            self.assertEqual(preparation.binding["limits_digest"], preparation.limits.digest)
            direct = harness.computer_resource._direct_binding_for_currentness()
            self.assertNotEqual(preparation.policy.digest, direct.policy_digest)
            self.assertNotEqual(preparation.limits.digest, direct.limits_digest)
            request = ComputerExecutionRequest.from_payload(
                {
                    "schema_version": 1,
                    "executable": "/bin/printf",
                    "arguments": ["%s", "hello"],
                    "cwd": "/tmp",
                },
                contract_id=preparation.contract_id,
            )
            commitment = preparation.operation_request_commitment(
                allowance_ordinal=1,
                request=request,
            )
            self.assertRegex(commitment, r"^hmac-sha256:[0-9a-f]{64}$")
            handoff = ComputerResourceOperationHandoff()
            preparation.freeze_into(handoff=handoff)
            handoff.close_proven_pre_t1()

    def test_policy_tightening_fences_new_authority_without_blocking_settlement(self):
        with _currentness_harness(computer_allowance=2) as harness:
            sealed_policy = harness.computer_resource.policy
            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                SQLiteComputerDelegationPolicyStore(connection).replace_policy(
                    expected_revision=None,
                    policy=ComputerDelegationPolicy(maximum_computer_allowance=1),
                )
            initial = harness.computer_proof.inspect_initial_computer_currentness(
                binding=harness.claim.binding,
                authority_scope=harness.claim.authority_scope,
                run_policy=sealed_policy,
                run_limits=harness.computer_resource.limits,
                host_generation_id=harness.claim.binding.payload["host_generation_id"],
            )
            self.assertIs(initial, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            with self.assertRaises(ComputerDelegationPolicyDenied):
                harness.custody.prepare_computer_operation(
                    delegation=harness.claim.delegation,
                    run_id=harness.claim.run.id,
                    operation_id="40000000-0000-4000-8000-000000000009",
                )
            for phase in (
                SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
            ):
                with self.subTest(phase=phase):
                    self.assertIs(
                        harness.observe(harness.custody.inspect_lifecycle_currentness,
                            phase=phase,
                            job=harness.claim.job,
                            run=harness.claim.run,
                            delegation=harness.claim.delegation,
                        ),
                        SEQUENTIAL_EXECUTION_CURRENT,
                    )
            self.assertIs(harness.computer_resource.policy, sealed_policy)
            self.assertEqual(sealed_policy.payload["computer_allowance"], 2)

    def test_computer_currentness_accepts_a_legitimate_post_reservation_revision(self) -> None:
        with _currentness_harness() as harness:
            operation_id = "40000000-0000-4000-8000-000000000002"
            reserved = reserve_sequential_run_delegation_operation(
                harness.claim.delegation,
                expected_revision=1,
                operation_id=operation_id,
                transitioned_at="2026-08-01T12:00:03Z",
            )
            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    delegations.compare_and_set(
                        scope=scope,
                        expected_revision=1,
                        expected_state=SequentialRunDelegationState.ACTIVE,
                        replacement=reserved,
                    )
            result = harness.observe(harness.custody.inspect_lifecycle_currentness,
                phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                job=harness.claim.job,
                run=harness.claim.run,
                delegation=reserved,
            )
            self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENT)

    def test_lifecycle_computer_currentness_is_safe_on_cancellation_thread(self) -> None:
        with _currentness_harness() as harness:
            results: list[object] = []
            failures: list[BaseException] = []
            custody = harness.custody
            job = harness.claim.job
            run = harness.claim.run
            delegation = harness.claim.delegation

            def inspect() -> None:
                try:
                    results.append(
                        harness.observe(custody.inspect_lifecycle_currentness,
                            phase=(
                                SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION
                            ),
                            job=job,
                            run=run,
                            delegation=delegation,
                        )
                    )
                except BaseException as exc:
                    failures.append(exc)

            thread = threading.Thread(target=inspect)
            thread.start()
            thread.join(timeout=5)

            self.assertFalse(thread.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(results, [SEQUENTIAL_EXECUTION_CURRENT])

    def test_computer_operation_preparation_remains_owner_thread_affine(self) -> None:
        with _currentness_harness() as harness:
            failures: list[BaseException] = []
            custody = harness.custody
            run = harness.claim.run
            delegation = harness.claim.delegation

            def prepare() -> None:
                try:
                    custody.prepare_computer_operation(
                        delegation=delegation,
                        run_id=run.id,
                        operation_id="40000000-0000-4000-8000-000000000003",
                    )
                except BaseException as exc:
                    failures.append(exc)

            thread = threading.Thread(target=prepare)
            thread.start()
            thread.join(timeout=5)

            self.assertFalse(thread.is_alive())
            self.assertEqual(len(failures), 1)
            self.assertIs(type(failures[0]), RuntimeError)
            self.assertEqual(
                str(failures[0]),
                "sequential computer operation preparation is unavailable.",
            )

    def test_durable_revocation_is_observed_as_model_cancellation(self) -> None:
        with _currentness_harness() as harness:
            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                runtime = RuntimeService(
                    runtime=SQLiteRuntimeStore(connection),
                    events=SQLiteEventStore(connection),
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    move = runtime.create_move_in_current_transaction(
                        scope=scope,
                        run_id=harness.claim.run.id,
                        move_type=SequentialMoveRole.MODEL_INFERENCE.move_type,
                        payload={"schema_id": "fixture.model.intent.v1"},
                        actor_id=harness.claim.binding.payload["agent_provider_plugin_id"],
                    )
                    move = runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.RUNNING,
                        actor_id=harness.claim.binding.payload["agent_provider_plugin_id"],
                    )
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                revoked = revoke_sequential_run_delegation(
                    harness.claim.delegation,
                    transitioned_at="2026-08-01T12:00:03Z",
                )
                with transactions.transaction() as scope:
                    delegations.compare_and_set(
                        scope=scope,
                        expected_revision=1,
                        expected_state=SequentialRunDelegationState.ACTIVE,
                        replacement=revoked,
                    )

            self.assertEqual(
                harness.observe(harness.custody.model_effect_currentness,
                    run_id=harness.claim.run.id,
                    move_id=move.id,
                    callback_ordinal=1,
                    binding_digest=harness.claim.binding.digest,
                    worker_generation_id=_WORKER_GENERATION_ID,
                ),
                "cancelled",
            )

    def test_capture_rejects_duck_typed_computer_proof_and_proof_is_noncopyable(self) -> None:
        with _currentness_harness() as harness:

            class _AlwaysReady:
                def inspect_fixture_computer_currentness(self, **_values: object):
                    return SEQUENTIAL_EXECUTION_CURRENT

            with self.assertRaises(SequentialAgentExecutionCurrentnessUnavailable):
                capture_sequential_agent_execution_currentness_custody(
                    app_home=harness.app_home,
                    plugin_source_roots=(harness.source_root,),
                    mounted_runtime=harness.mounted_runtime,
                    runtime_scope=harness.mounted_runtime.open_operation_scope(),
                    mounted_host_generation_id=harness.custody.host_generation_id,
                    session=harness.claim,
                    worker_recipe=harness.worker_recipe,
                    worker_generation_id=_WORKER_GENERATION_ID,
                    model_child=harness.model_child,
                    memory_currentness=None,
                    fixture_computer_currentness=_AlwaysReady(),  # type: ignore[arg-type]
                )

            self.assertIsInstance(
                harness.computer_proof,
                SequentialFixtureComputerCurrentnessProof,
            )
            with self.assertRaisesRegex(TypeError, "noncopyable"):
                copy.copy(harness.computer_proof)

    def test_agent_runtime_helper_revalidates_exact_facet_sidecar_and_artifact(self) -> None:
        with _currentness_harness() as harness:
            loading = _agent_runtime_loading(
                binding=harness.claim.binding,
                recipe=harness.worker_recipe,
            )
            mounted = mount_plugin_runtime(
                home=harness.app_home,
                loading_result=loading,
                source_roots=(harness.source_root,),
            )
            stage = SimpleNamespace(artifacts=(SimpleNamespace(path="runtime.py"),))
            with (
                patch.object(
                    runtime_currentness_module,
                    "load_plugin_runtime_providers",
                    return_value=loading,
                ),
                patch.object(
                    runtime_currentness_module,
                    "verify_plugin_runtime_artifact_stage",
                    return_value=stage,
                ),
            ):
                result = runtime_currentness_module._inspect_sequential_agent_runtime_currentness(
                    app_home=harness.app_home,
                    source_roots=(harness.source_root.resolve(),),
                    mounted_runtime=mounted,
                    mounted_loading_result=loading,
                    binding=harness.claim.binding,
                    recipe=harness.worker_recipe,
                    model_child=harness.model_child,
                )
                self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENT)

                wrong_stage = SimpleNamespace(artifacts=(SimpleNamespace(path="replacement.py"),))
                with patch.object(
                    runtime_currentness_module,
                    "verify_plugin_runtime_artifact_stage",
                    return_value=wrong_stage,
                ):
                    drift = (
                        runtime_currentness_module._inspect_sequential_agent_runtime_currentness(
                            app_home=harness.app_home,
                            source_roots=(harness.source_root.resolve(),),
                            mounted_runtime=mounted,
                            mounted_loading_result=loading,
                            binding=harness.claim.binding,
                            recipe=harness.worker_recipe,
                            model_child=harness.model_child,
                        )
                    )
                self.assertIs(drift, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            asyncio.run(mounted.stop())

    def test_model_runtime_helper_classifies_child_and_grant_drift(self) -> None:
        with _currentness_harness() as harness:
            ready_child = _CurrentInferenceChild(
                _CurrentInferenceChildState.READY,
                runtime=PluginRuntimeLoadingResult.empty(),
            )
            with patch.object(
                runtime_currentness_module,
                "_inspect_current_inference_child",
                return_value=ready_child,
            ):
                result = runtime_currentness_module._inspect_sequential_model_runtime_currentness(
                    app_home=harness.app_home,
                    source_roots=(harness.source_root.resolve(),),
                    binding=harness.claim.binding,
                    child=harness.model_child,
                )
            self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENT)

            denied_child = _CurrentInferenceChild(_CurrentInferenceChildState.DENIED)
            with patch.object(
                runtime_currentness_module,
                "_inspect_current_inference_child",
                return_value=denied_child,
            ):
                denied = runtime_currentness_module._inspect_sequential_model_runtime_currentness(
                    app_home=harness.app_home,
                    source_roots=(harness.source_root.resolve(),),
                    binding=harness.claim.binding,
                    child=harness.model_child,
                )
            self.assertIs(denied, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)


@dataclass(slots=True)
class _Harness:
    app_home: Path
    source_root: Path
    mounted_runtime: Any
    runtime_scope: Any
    claim: InitializedSequentialAgentSessionClaim
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe
    model_child: _PresealedModelInferenceChild
    computer_proof: SequentialFixtureComputerCurrentnessProof
    computer_resource: SequentialRunComputerResourcePreparation
    custody: SequentialAgentExecutionCurrentnessCustody

    def observe(self, inspect, **values):
        with (
            closing(RunStorage(self.claim._storage_provider, self.claim._history)) as storage,
            storage.read("fixture.currentness") as phase,
        ):
            return inspect(**values, storage_phase=phase)


@contextmanager
def _currentness_harness(*, computer_allowance: int = 1) -> Iterator[_Harness]:
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture, _call_log = _build_dependency_fixture(Path(tmpdir))
        dependency = _retention_dependency(fixture)
        child = _PresealedModelInferenceChild(
            caller_activation=dependency.caller_activation,
            provider=dependency.provider,
            provider_activation=dependency.provider_activation,
            provider_contract=dependency.provider_contract,
            authority_scope=dependency.authority_scope,
            binding_context=dependency.binding_context,
        )
        manager = _FakeSupervisorManager()
        facet = _facet(resolver=_valid_resolver, with_handler=True)
        loading = _loading_result(facet)
        stage = SimpleNamespace(artifacts=(SimpleNamespace(path="runtime.py"),))
        with (
            closing(fixture.runtime),
            select_core_storage(fixture.app_home) as selected_storage,
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "resolve_local_computer_host_facts",
                return_value=_host_facts(),
            ),
            patch.object(
                computer_currentness_module,
                "_require_mounted_runtime_current",
                return_value=loading,
            ),
            patch.object(
                computer_currentness_module,
                "verify_plugin_runtime_artifact_stage",
                return_value=stage,
            ),
            patch.object(
                currentness_module,
                "_inspect_sequential_agent_runtime_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENT,
            ),
            patch.object(
                currentness_module,
                "_inspect_sequential_model_runtime_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENT,
            ),
        ):
            mounted = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=loading,
                source_roots=(fixture.source_root,),
            )
            records = mounted.computer_resources.inspection_records(
                durable_quarantined_physical_resource_lock_ids=()
            )
            if len(records) != 1:
                raise AssertionError("fixture computer resource did not mount")
            prepared = mounted.computer_resources.prepare_resource_for_challenge(
                resource_reference=records[0].descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            computer_resource = prepare_sequential_run_computer_resource(
                app_home=fixture.app_home,
                storage_provider=selected_storage.conversation_storage(),
                catalog=mounted.computer_resources,
                prepared_resource=prepared,
                presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
                approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
                predicate_count=1,
                computer_allowance=computer_allowance,
                delegation_lifetime_seconds=600,
                challenge_token=_RUN_CHALLENGE_TOKEN,
            )
            binding = _binding(child=child, computer_binding=computer_resource.binding)
            initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
            authority = sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=_PLAN_COMMITMENT,
            )
            initialized = _initialize_sequential_agent_session_for_test_fixture(
                app_home=fixture.app_home,
                storage_provider=selected_storage.conversation_storage(),
                initiator=initiator,
                binding=binding,
                authority_scope=authority,
                delegation_scope_seed=_scope_seed(
                    binding,
                    computer_allowance=computer_allowance,
                ),
                computer_policy=computer_resource.policy,
                computer_limits=computer_resource.limits,
            )
            if initialized.custody is None:
                raise AssertionError("sequential session fixture did not initialize")
            claim = initialized.custody.claim_for_worker_launch()
            proof = _mint_sequential_fixture_computer_currentness_from_prepared_resource(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=mounted,
                prepared_resource=prepared,
                run_resource=computer_resource,
                binding=binding,
                authority_scope=authority,
            )
            recipe = AgentRunSequentialWorkerLaunchRecipe(
                provider_id=binding.payload["agent_provider_id"],
                provider_plugin_id=binding.payload["agent_provider_plugin_id"],
                activated_manifest_digest=binding.payload["agent_manifest_digest"],
                runtime_artifact_revision=binding.payload["agent_runtime_artifact_revision"],
                runtime_artifact_paths=("runtime.py",),
                staged_module_name="runtime",
                handler_name="run",
            )
            runtime_scope = mounted.open_operation_scope()
            custody = capture_sequential_agent_execution_currentness_custody(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=mounted,
                runtime_scope=runtime_scope,
                mounted_host_generation_id=prepared.binding.host_generation_id,
                session=claim,
                worker_recipe=recipe,
                worker_generation_id=_WORKER_GENERATION_ID,
                model_child=child,
                memory_currentness=None,
                fixture_computer_currentness=proof,
            )
            try:
                yield _Harness(
                    app_home=fixture.app_home,
                    source_root=fixture.source_root,
                    mounted_runtime=mounted,
                    runtime_scope=runtime_scope,
                    claim=claim,
                    worker_recipe=recipe,
                    model_child=child,
                    computer_proof=proof,
                    computer_resource=computer_resource,
                    custody=custody,
                )
            finally:
                runtime_scope.revoke()
                asyncio.run(mounted.stop())


def _binding(
    *,
    child: _PresealedModelInferenceChild,
    computer_binding: Any,
) -> SequentialAgentRunBinding:
    agent = child.caller_activation
    model = child.provider_activation
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id="ai.branespace.fixture.sequential_agent.local",
        provider_plugin_id=agent.plugin_id,
    )
    computer = dict(computer_binding)
    return SequentialAgentRunBinding(
        {
            "schema_id": "agent.run.sequential.binding.v1",
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "capability_name": "agent.run",
            "host_generation_id": computer["host_generation_id"],
            "agent_provider_id": requirement.provider_id,
            "agent_provider_plugin_id": requirement.provider_plugin_id,
            "agent_manifest_digest": agent.manifest_digest,
            "agent_runtime_artifact_revision": agent.runtime_artifact_revision,
            "agent_contract_steward_plugin_id": "ai.branespace.core.agent_runtime",
            "agent_contract_id": "agent.run.sequential.trusted_host.v1",
            "agent_contract_digest": AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
            "agent_runtime_sidecar_steward_plugin_id": ("ai.branespace.core.agent_runtime"),
            "agent_runtime_sidecar_contract_id": ("agent.run.sequential.trusted_host.v1"),
            "agent_runtime_sidecar_contract_digest": (AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST),
            "agent_worker_handler_facet_id": "agent.run.worker_handler.sequential.v1",
            "agent_settings_revision": None,
            "model_provider_id": child.provider.provider_id,
            "model_provider_plugin_id": child.provider.provider_plugin_id,
            "model_id": child.authority_scope.payload["model"]["model_id"],
            "model_manifest_digest": model.manifest_digest,
            "model_runtime_artifact_revision": model.runtime_artifact_revision,
            "model_contract_steward_plugin_id": "ai.branespace.core.models",
            "model_contract_id": "model.infer.v1",
            "model_contract_digest": child.provider_contract.contract_digest,
            "model_runtime_sidecar_steward_plugin_id": (child.provider_contract.steward_plugin_id),
            "model_runtime_sidecar_contract_id": child.provider_contract.contract_id,
            "model_runtime_sidecar_contract_digest": (child.provider_contract.contract_digest),
            "model_authority_scope_schema_id": child.authority_scope.schema_id,
            "model_authority_scope_digest": child.authority_scope.digest,
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_scope_id": None,
            "memory_scope_digest": None,
            "memory_recall_provider_id": None,
            "memory_recall_binding_digest": None,
            "memory_recall_authority_scope_digest": None,
            "memory_observe_provider_id": None,
            "memory_observe_binding_digest": None,
            "memory_observe_authority_scope_digest": None,
            "memory_recipient_id": None,
            "memory_downstream_flow_id": None,
            "memory_policy_id": None,
            "memory_limits_id": None,
            "memory_recall_dependency_id": None,
            "memory_observe_dependency_id": None,
            "computer_binding": computer,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "runtime_requirement_digest": requirement.digest,
        }
    )


def _scope_seed(
    binding: SequentialAgentRunBinding,
    *,
    computer_allowance: int = 1,
) -> SequentialRunDelegationScopeSeed:
    computer = binding.computer_binding
    return SequentialRunDelegationScopeSeed(
        challenge_id="30000000-0000-4000-8000-000000000001",
        invocation_id="30000000-0000-4000-8000-000000000002",
        command_origin="local.cli",
        authority_scope="app_home:/fixture",
        agent_binding_digest=binding.digest,
        computer_binding_digest=binding.computer_binding_digest,
        physical_resource_lock_id=computer["physical_resource_lock_id"],
        principal_digest=computer["principal_digest"],
        policy_digest=computer["policy_digest"],
        limits_digest=computer["limits_digest"],
        predicate_count=1,
        plan_commitment=_PLAN_COMMITMENT,
        allowance_total=computer_allowance,
        issued_at="2026-08-01T12:00:00Z",
        approved_at="2026-08-01T12:00:01Z",
        consumed_at="2026-08-01T12:00:02Z",
        expires_at="2026-08-01T12:10:02Z",
    )


def _agent_runtime_loading(
    *,
    binding: SequentialAgentRunBinding,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> PluginRuntimeLoadingResult:
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        capability_name="agent.run",
        risk_class=RiskClass.HIGH,
    )
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
    )
    facet = AgentRunSequentialWorkerRuntimeFacet(
        provider=provider,
        requirement=requirement,
        recipe=recipe,
    )
    activation = ActivatedPluginManifestDigest(
        plugin_id=recipe.provider_plugin_id,
        manifest_digest=recipe.activated_manifest_digest,
        runtime_artifact_revision=recipe.runtime_artifact_revision,
    )
    steward_plugin_id, contract_id, contract_digest = recipe.contract_sidecar_identity
    sidecar = ProviderContractSidecarResult(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        capability_name="agent.run",
        activated_manifest_digest=recipe.activated_manifest_digest,
        runtime_artifact_revision=recipe.runtime_artifact_revision,
        steward_plugin_id=steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(recipe.provider_plugin_id),),
        providers=(provider,),
    )
    registry.seal()
    return PluginRuntimeLoadingResult(
        plugin_results=(
            PluginRuntimeLoadResult(
                plugin_id=recipe.provider_plugin_id,
                state=PluginRuntimeLoadState.LOADED,
                detail="loaded",
                provider_ids=(recipe.provider_id,),
                provider_handler_ids=(recipe.provider_id,),
                provider_contract_sidecars=(sidecar,),
                _agent_run_sequential_worker_facets=(facet,),
            ),
        ),
        active_capabilities=registry,
        activated_manifest_digests=(activation,),
        provider_contract_sidecars=(sidecar,),
        agent_run_sequential_worker_facets=(facet,),
    )


if __name__ == "__main__":
    unittest.main()
