from __future__ import annotations

import asyncio
import copy
import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    prelaunch as prelaunch_module,
)
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    runtime as runtime_currentness_module,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.prelaunch import (
    WORKER_LAUNCH_FAILED_REASON_CODE,
    SequentialAgentPrelaunchFailureCurrentnessCustody,
    capture_sequential_agent_prelaunch_failure_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading import runtime_loading
from branespace.app.services.models.inference.bound_invocations import (
    _CurrentInferenceChild,
    _CurrentInferenceChildState,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from tests.integration.agents.runs.sequential.execution.test_currentness import (
    _agent_runtime_loading,
    _currentness_harness,
    _scope_seed,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    sequential_runtime_fixture,
)


class SequentialAgentPrelaunchCurrentnessTests(unittest.TestCase):
    def test_composition_borrows_one_phase_and_constructor_acquires_nothing(self):
        from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
            capture_sequential_agent_execution_currentness_custody,
        )

        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source="def handle(request, context): return {'schema_version': 1, 'output': []}\n",
            ) as fixture,
        ):
            prepared = fixture.custody._prepared
            claim, current = prepared.session, prepared.currentness
            provider_type = type(claim._storage_provider)
            with (
                closing(RunStorage(claim._storage_provider, claim._history)) as storage,
                storage.read("fixture.borrowed_currentness") as phase,
                patch.object(
                    provider_type, "session", side_effect=AssertionError("helper acquisition")
                ),
                patch.object(
                    provider_type, "phase_session", side_effect=AssertionError("helper phase")
                ),
                patch.object(
                    type(fixture.mounted_runtime.computer_resources),
                    "prepare_resource",
                    side_effect=AssertionError("resource callback in phase"),
                ),
                patch.object(
                    type(fixture.mounted_runtime.computer_resources),
                    "inspect_bound_resource",
                    side_effect=AssertionError("resource inspection in phase"),
                ),
            ):
                captured = capture_sequential_agent_execution_currentness_custody(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    runtime_scope=fixture.runtime_scope,
                    mounted_host_generation_id=current.host_generation_id,
                    session=claim,
                    worker_recipe=fixture.worker_recipe,
                    worker_generation_id=current.worker_generation_id,
                    model_child=fixture.model_child,
                    memory_currentness=None,
                    fixture_computer_currentness=current._computer_currentness,
                )
                self.assertIs(
                    captured.inspect_lifecycle_currentness(
                        phase=SequentialExecutionLifecycleCurrentnessPhase.INITIALIZATION,
                        job=claim.job,
                        run=claim.run,
                        delegation=claim.delegation,
                        storage_phase=phase,
                    ),
                    SEQUENTIAL_EXECUTION_CURRENT,
                )
            self.assertIs(
                captured.inspect_lifecycle_currentness(
                    phase=SequentialExecutionLifecycleCurrentnessPhase.INITIALIZATION,
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    storage_phase=phase,
                ),
                SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            )

    def test_committed_model_revocation_before_worker_disclosure_blocks_execution(self):
        from branespace.app.runtime.agent_worker import session as worker_session
        from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
            SequentialAgentRunCoordinator,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source="def handle(request, context): return {'schema_version': 1, 'output': []}\n",
            ) as fixture,
        ):
            prepared = fixture.custody._prepared
            child, claim = fixture.model_child, prepared.session
            with claim._storage_provider.session() as writer:
                revoked = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(
                    caller_plugin_id=child.caller_activation.plugin_id,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=child.authority_scope.schema_id,
                    authority_scope_digest=child.authority_scope.digest,
                    actor_id="fixture.operator",
                )
            self.assertTrue(revoked.grant_found)
            with patch.object(
                worker_session, "_send_semantic_start", side_effect=AssertionError("disclosed")
            ) as send:
                result = SequentialAgentRunCoordinator().run(fixture.custody)
            send.assert_not_called()
            self.assertEqual(
                (result.state, result.reason_code), ("failed", "binding_or_authority_changed")
            )

    def test_published_agent_survives_source_edit_but_not_stage_tamper_or_disable(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=(
                    "def handle(request, context):\n"
                    "    return {'schema_version': 1, 'output': [{'type': 'text', 'text': 'ok'}]}\n"
                ),
            ) as fixture,
            patch.object(
                runtime_loading,
                "load_plugin_runtime_providers",
                side_effect=AssertionError("Published agent currentness reloaded plugin code"),
            ) as reloaded,
        ):

            def inspect():
                claim = fixture.custody._prepared.session
                with (
                    closing(RunStorage(claim._storage_provider, claim._history)) as storage,
                    storage.read("fixture.runtime") as phase,
                ):
                    return runtime_currentness_module._inspect_sequential_agent_runtime_currentness(
                        app_home=fixture.app_home,
                        source_roots=(fixture.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        mounted_loading_result=fixture.mounted_runtime.loading_result,
                        binding=fixture.binding,
                        recipe=fixture.worker_recipe,
                        model_child=fixture.model_child,
                        storage_session=phase.session,
                        transaction_scope=phase.scope,
                    )

            self.assertIs(inspect(), SEQUENTIAL_EXECUTION_CURRENT)
            with patch.object(
                runtime_currentness_module,
                "_require_mounted_runtime_current",
                side_effect=ValueError("canonical publication read unavailable"),
            ):
                self.assertIs(inspect(), SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE)
            manifest_path = fixture.source_root / "sequential_agent" / "plugin.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["name"] += " unactivated source edit"
            manifest_path.write_text(json.dumps(manifest))
            self.assertIs(inspect(), SEQUENTIAL_EXECUTION_CURRENT)

            stage = verify_plugin_runtime_artifact_stage(
                app_home=fixture.app_home,
                plugin_id=AGENT_PLUGIN_ID,
                runtime_artifact_revision=fixture.worker_recipe.runtime_artifact_revision,
            )
            staged_path = stage.root_path / "sequential.py"
            original, mode = staged_path.read_bytes(), staged_path.stat().st_mode & 0o777
            try:
                staged_path.chmod(0o600)
                staged_path.write_bytes(original + b"\n# changed staged worker bytes\n")
                staged_path.chmod(mode)
                self.assertIs(inspect(), SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            finally:
                staged_path.chmod(0o600)
                staged_path.write_bytes(original)
                staged_path.chmod(mode)
            self.assertIs(inspect(), SEQUENTIAL_EXECUTION_CURRENT)

            disable_plugin(
                home=fixture.app_home,
                plugin_id=AGENT_PLUGIN_ID,
                plugin_source_roots=(fixture.source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertIs(inspect(), SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            reloaded.assert_not_called()

    def test_agent_runtime_helper_revalidates_exact_facet_sidecar_and_artifact(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(RunStorage(harness.claim._storage_provider, harness.claim._history)) as storage,
            storage.read("fixture.runtime") as phase,
        ):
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
                    "_require_mounted_runtime_current",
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
                    storage_session=phase.session,
                    transaction_scope=phase.scope,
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
                            storage_session=phase.session,
                            transaction_scope=phase.scope,
                        )
                    )
                self.assertIs(drift, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            asyncio.run(mounted.stop())

    def test_model_runtime_helper_classifies_child_and_grant_drift(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(RunStorage(harness.claim._storage_provider, harness.claim._history)) as storage,
            storage.read("fixture.runtime") as phase,
        ):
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
                    storage_session=phase.session,
                    transaction_scope=phase.scope,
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
                    storage_session=phase.session,
                    transaction_scope=phase.scope,
                )
            self.assertIs(denied, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)

    def test_model_currentness_rejects_non_nominal_inspection_result(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(RunStorage(harness.claim._storage_provider, harness.claim._history)) as storage,
            storage.read("fixture.runtime") as phase,
            patch.object(
                runtime_currentness_module,
                "_inspect_current_inference_child",
                return_value=SimpleNamespace(state="ready"),
            ),
        ):
            result = runtime_currentness_module._inspect_sequential_model_runtime_currentness(
                app_home=harness.app_home,
                source_roots=(harness.source_root.resolve(),),
                binding=harness.claim.binding,
                child=harness.model_child,
                storage_session=phase.session,
                transaction_scope=phase.scope,
            )
        self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE)

    def test_healthy_runtime_sidecar_and_provider_substitution_are_denied(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(RunStorage(harness.claim._storage_provider, harness.claim._history)) as storage,
            storage.read("fixture.runtime") as phase,
        ):
            loading = _agent_runtime_loading(
                binding=harness.claim.binding,
                recipe=harness.worker_recipe,
            )
            mounted = mount_plugin_runtime(
                home=harness.app_home,
                loading_result=loading,
                source_roots=(harness.source_root,),
            )
            try:
                empty_registry = ActiveCapabilityRegistry.from_descriptors(
                    active_plugins=(),
                    providers=(),
                )
                empty_registry.seal()
                drift_snapshots = (
                    replace(loading, provider_contract_sidecars=()),
                    replace(loading, active_capabilities=empty_registry),
                )
                stage = SimpleNamespace(artifacts=(SimpleNamespace(path="runtime.py"),))
                for fresh in drift_snapshots:
                    with (
                        self.subTest(fresh=fresh),
                        patch.object(
                            runtime_currentness_module,
                            "_require_mounted_runtime_current",
                            return_value=fresh,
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
                            storage_session=phase.session,
                            transaction_scope=phase.scope,
                        )
                    self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)

                recipe = harness.worker_recipe
                substituted_recipe = AgentRunSequentialWorkerLaunchRecipe(
                    provider_id=recipe.provider_id,
                    provider_plugin_id=recipe.provider_plugin_id,
                    activated_manifest_digest=recipe.activated_manifest_digest,
                    runtime_artifact_revision=recipe.runtime_artifact_revision,
                    runtime_artifact_paths=recipe.runtime_artifact_paths,
                    staged_module_name=recipe.staged_module_name,
                    handler_name="replacement_handler",
                )
                with (
                    patch.object(
                        runtime_currentness_module,
                        "_require_mounted_runtime_current",
                        return_value=loading,
                    ),
                    patch.object(
                        runtime_currentness_module,
                        "verify_plugin_runtime_artifact_stage",
                        return_value=stage,
                    ),
                ):
                    recipe_drift = (
                        runtime_currentness_module._inspect_sequential_agent_runtime_currentness(
                            app_home=harness.app_home,
                            source_roots=(harness.source_root.resolve(),),
                            mounted_runtime=mounted,
                            mounted_loading_result=loading,
                            binding=harness.claim.binding,
                            recipe=substituted_recipe,
                            model_child=harness.model_child,
                            storage_session=phase.session,
                            transaction_scope=phase.scope,
                        )
                    )
                self.assertIs(recipe_drift, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            finally:
                asyncio.run(mounted.stop())

    def test_prelaunch_capture_rejects_cross_generation_host_identity(self) -> None:
        with (
            _currentness_harness() as harness,
            self.assertRaises(SequentialAgentExecutionCurrentnessUnavailable),
        ):
            capture_sequential_agent_prelaunch_failure_currentness_custody(
                app_home=harness.app_home,
                plugin_source_roots=(harness.source_root,),
                mounted_runtime=harness.mounted_runtime,
                runtime_scope=harness.runtime_scope,
                mounted_host_generation_id="10000000-0000-4000-8000-000000000099",
                session=harness.claim,
                worker_recipe=harness.worker_recipe,
                model_child=harness.model_child,
                memory_currentness=None,
                fixture_computer_currentness=harness.computer_proof,
            )

    def test_bound_memory_capture_rejects_arbitrary_currentness_substitution(self) -> None:
        with _currentness_harness() as harness:
            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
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
            binding = _bound_memory_binding(harness.claim.binding)
            initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
            authority = sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=harness.claim.authority_scope.payload["plan_commitment"],
            )
            initialized = _initialize_sequential_agent_session_for_test_fixture(
                app_home=harness.app_home,
                storage_provider=harness.claim._storage_provider,
                initiator=initiator,
                binding=binding,
                authority_scope=authority,
                delegation_scope_seed=replace(
                    _scope_seed(binding),
                    challenge_id="30000000-0000-4000-8000-000000000003",
                    invocation_id="30000000-0000-4000-8000-000000000004",
                ),
                computer_policy=harness.computer_resource.policy,
                computer_limits=harness.computer_resource.limits,
            )
            self.assertIsNotNone(initialized.custody, initialized)
            assert initialized.custody is not None
            claim = initialized.custody.claim_for_worker_launch()

            class _AlwaysReadyMemory:
                def inspect_bound_memory_pair_currentness(self, **_values: object):
                    return SEQUENTIAL_EXECUTION_CURRENT

            with self.assertRaisesRegex(RuntimeError, "currentness is unavailable"):
                capture_sequential_agent_prelaunch_failure_currentness_custody(
                    app_home=harness.app_home,
                    plugin_source_roots=(harness.source_root,),
                    mounted_runtime=harness.mounted_runtime,
                    runtime_scope=harness.runtime_scope,
                    mounted_host_generation_id=harness.custody.host_generation_id,
                    session=claim,
                    worker_recipe=harness.worker_recipe,
                    model_child=harness.model_child,
                    memory_currentness=_AlwaysReadyMemory(),  # type: ignore[arg-type]
                    fixture_computer_currentness=harness.computer_proof,
                )

    def test_terminal_uses_metadata_but_effect_rejects_resource_substitution(self) -> None:
        with _currentness_harness() as harness:
            catalog_type = type(harness.mounted_runtime.computer_resources)
            with patch.object(catalog_type, "prepare_resource", return_value=object()) as resolve:
                result = harness.observe(
                    harness.custody.inspect_lifecycle_currentness,
                    phase=(SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION),
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                )
                self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENT)
                resolve.assert_not_called()
                with self.assertRaises(RuntimeError):
                    harness.custody.prepare_computer_operation(
                        storage=harness.storage,
                        delegation=harness.claim.delegation,
                        run_id=harness.claim.run.id,
                        operation_id="20000000-0000-4000-8000-000000000009",
                    )
                resolve.assert_called_once()

    def test_exact_prelaunch_custody_has_no_worker_generation_and_is_reason_gated(
        self,
    ) -> None:
        with (
            _currentness_harness() as harness,
            patch.object(
                prelaunch_module,
                "_inspect_sequential_agent_runtime_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENT,
            ),
            patch.object(
                prelaunch_module,
                "_inspect_sequential_model_runtime_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENT,
            ),
        ):
            custody = capture_sequential_agent_prelaunch_failure_currentness_custody(
                app_home=harness.app_home,
                plugin_source_roots=(harness.source_root,),
                mounted_runtime=harness.mounted_runtime,
                runtime_scope=harness.runtime_scope,
                mounted_host_generation_id=harness.custody.host_generation_id,
                session=harness.claim,
                worker_recipe=harness.worker_recipe,
                model_child=harness.model_child,
                memory_currentness=None,
                fixture_computer_currentness=harness.computer_proof,
            )
            self.assertIsInstance(
                custody,
                SequentialAgentPrelaunchFailureCurrentnessCustody,
            )
            self.assertFalse(hasattr(custody, "worker_generation_id"))
            with self.assertRaisesRegex(TypeError, "noncopyable"):
                copy.copy(custody)

            current = harness.observe(
                custody.inspect_worker_launch_failure_currentness,
                phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                reason_code=WORKER_LAUNCH_FAILED_REASON_CODE,
                job=harness.claim.job,
                run=harness.claim.run,
                delegation=harness.claim.delegation,
            )
            self.assertIs(current, SEQUENTIAL_EXECUTION_CURRENT)

            wrong_reason = harness.observe(
                custody.inspect_worker_launch_failure_currentness,
                phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                reason_code="worker_protocol_failed",
                job=harness.claim.job,
                run=harness.claim.run,
                delegation=harness.claim.delegation,
            )
            self.assertIs(wrong_reason, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)

            wrong_phase = harness.observe(
                custody.inspect_worker_launch_failure_currentness,
                phase=(SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION),
                reason_code=WORKER_LAUNCH_FAILED_REASON_CODE,
                job=harness.claim.job,
                run=harness.claim.run,
                delegation=harness.claim.delegation,
            )
            self.assertIs(wrong_phase, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)


def _bound_memory_binding(binding: SequentialAgentRunBinding) -> SequentialAgentRunBinding:
    payload = dict(binding.payload)
    digest = "sha256:" + ("b" * 64)
    payload.update(
        {
            "memory_mode": "bound",
            "memory_plugin_id": "ai.branespace.fixture.memory",
            "memory_scope_id": "memory.scope.fixture",
            "memory_scope_digest": digest,
            "memory_recall_provider_id": "memory.recall.fixture",
            "memory_recall_binding_digest": digest,
            "memory_recall_authority_scope_digest": digest,
            "memory_observe_provider_id": "memory.observe.fixture",
            "memory_observe_binding_digest": digest,
            "memory_observe_authority_scope_digest": digest,
            "memory_recipient_id": "agent.memory_recipient.sequential_agent.v1",
            "memory_downstream_flow_id": ("agent.memory_downstream_flow.sequential_bound_model.v1"),
            "memory_policy_id": "agent.memory_policy.persistence_admitted.v1",
            "memory_limits_id": "agent.memory_limits.bounded.v1",
            "memory_recall_dependency_id": "agent.memory_dependency.recall.v1",
            "memory_observe_dependency_id": "agent.memory_dependency.observe.v1",
        }
    )
    return SequentialAgentRunBinding(payload)


if __name__ == "__main__":
    unittest.main()
