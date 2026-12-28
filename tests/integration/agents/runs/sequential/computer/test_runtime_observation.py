"""Computer currentness observes a mounted namespace and falls back on real drift."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.snapshot_imports import RuntimeArtifactModuleLoader
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    computer as computer_module,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import (
    load_and_mount_plugin_runtime,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading import runtime_loading
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _MountedRuntimeNamespaceChanged,
)
from branespace.app.services.models.inference.bound_invocations import _PresealedModelInferenceChild
from branespace.app.services.operational_failures.fallback import capture_runtime_failure
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from tests.integration.agents.runs.sequential.execution.test_currentness import (
    _PLAN_COMMITMENT,
    _RUN_CHALLENGE_TOKEN,
    _binding,
)
from tests.support.agents.sequential.runtime import (
    COMPUTER_PLUGIN_ID,
    _write_computer_plugin,
)
from tests.support.computer.resources.mounts import _FakeSupervisorManager, _host_facts
from tests.support.memory.operations.operation_plan_dependencies import (
    _build_dependency_fixture,
    _retention_dependency,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tools.repository.repository_paths import REPOSITORY_ROOT


class SequentialComputerRuntimeObservationTests(unittest.TestCase):
    def test_staged_byte_tamper_preserves_full_loader_rejection_and_recovers_after_restore(self):
        with _computer_harness() as harness:
            stage = verify_plugin_runtime_artifact_stage(
                app_home=harness.home,
                plugin_id=COMPUTER_PLUGIN_ID,
                runtime_artifact_revision=harness.prepared.binding.runtime_artifact_revision,
            )
            path = stage.root_path / "runtime.py"
            original, mode = path.read_bytes(), path.stat().st_mode & 0o777
            before = _events(harness)
            try:
                path.chmod(0o600)
                path.write_bytes(original + b"\n# changed staged fixture bytes\n")
                path.chmod(mode)
                original_result = _inspect_with_original_loader(harness)
                self.assertIs(original_result, SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE)
                reported = _events(harness)
                self.assertEqual(reported[: len(before)], before)
                self.assertEqual(
                    [event.event_type for event in reported[len(before) :]],
                    ["core.operational_failure.observed"],
                )
                failure = capture_runtime_failure(
                    COMPUTER_PLUGIN_ID, storage_provider=harness.resource._storage_provider
                )
                self.assertIsNotNone(failure)
                self.assertEqual(failure.operation, "plugin.runtime.load")
                with patch.object(
                    computer_module,
                    "load_plugin_runtime_providers",
                    side_effect=AssertionError("Unchanged publication reloaded"),
                ) as loaded:
                    # The published-generation path independently verifies the
                    # staged bytes. Its integrity denial needs no registration;
                    # full loading classifies its own failed import as unavailable.
                    self.assertIs(_inspect(harness), SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
                loaded.assert_not_called()
                self.assertEqual(_events(harness), reported)
            finally:
                path.chmod(0o600)
                path.write_bytes(original)
                path.chmod(mode)
            with _without_registration():
                self.assertIs(_inspect(harness), SEQUENTIAL_EXECUTION_CURRENT)
            self.assertEqual(_events(harness), reported)
            self.assertEqual(
                capture_runtime_failure(
                    COMPUTER_PLUGIN_ID, storage_provider=harness.resource._storage_provider
                ),
                failure,
            )
            # Restoring bytes makes the retained mount usable; only the loading
            # owner's successful load supplies proof for its recorded incident.
            recovered = load_plugin_runtime_providers(
                home=harness.home, plugin_source_roots=(harness.root,)
            )
            with closing(recovered):
                self.assertTrue(
                    any(
                        item.plugin_id == COMPUTER_PLUGIN_ID and item.state == "loaded"
                        for item in recovered.plugin_results
                    )
                )
            self.assertIsNone(
                capture_runtime_failure(
                    COMPUTER_PLUGIN_ID, storage_provider=harness.resource._storage_provider
                )
            )
            settled = _events(harness)
            self.assertEqual(settled[: len(reported)], reported)
            self.assertEqual(
                [event.event_type for event in settled[len(reported) :]],
                ["core.operational_failure.resolved"],
            )
            self.assertEqual(settled[-1].payload["failure_id"], failure.failure_id)
            self.assertFalse(harness.computer_calls.exists())


@contextmanager
def _without_registration():
    with (
        patch.object(
            RuntimeArtifactModuleLoader,
            "exec_module",
            side_effect=AssertionError("Computer currentness imported plugin code"),
        ) as imported,
        patch.object(
            runtime_loading,
            "run_runtime_entrypoint",
            side_effect=AssertionError("Computer currentness ran registration"),
        ) as registered,
    ):
        try:
            yield
        finally:
            imported.assert_not_called()
            registered.assert_not_called()


def _inspect(harness):
    return harness.proof.inspect_initial_computer_currentness(
        binding=harness.binding,
        authority_scope=harness.authority,
        run_policy=harness.resource.policy,
        run_limits=harness.resource.limits,
        host_generation_id=harness.prepared.binding.host_generation_id,
    )


def _inspect_with_original_loader(harness):
    with patch.object(
        computer_module,
        "_require_mounted_runtime_current",
        side_effect=_MountedRuntimeNamespaceChanged,
    ):
        return _inspect(harness)


def _events(harness):
    with closing(connect_existing_database(database_path(harness.home))) as database:
        return SQLiteEventStore(database).list_events()


@contextmanager
def _computer_harness():
    with tempfile.TemporaryDirectory(prefix="sequential-computer-observation-") as temporary:
        base, _ = _build_dependency_fixture(Path(temporary).resolve())
        with closing(base.runtime):
            dependency = _retention_dependency(base)
            child = _PresealedModelInferenceChild(
                caller_activation=dependency.caller_activation,
                provider=dependency.provider,
                provider_activation=dependency.provider_activation,
                provider_contract=dependency.provider_contract,
                authority_scope=dependency.authority_scope,
                binding_context=dependency.binding_context,
            )
        shutil.copytree(
            REPOSITORY_ROOT / "plugins" / "core.computer_resources",
            base.source_root / "core_computer_resources",
        )
        computer_calls = base.app_home / "computer-observation-calls"
        _write_computer_plugin(
            base.source_root,
            response_payload={"schema_version": 1, "outcome": "cancelled"},
            call_log_path=computer_calls,
        )
        for plugin_id in ("ai.branespace.core.computer_resources", COMPUTER_PLUGIN_ID):
            install_enable_activate_plugin(base.app_home, plugin_id, base.source_root)
        manager = _FakeSupervisorManager()
        with (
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
            patch(
                "branespace.app.runtime.computer.host.resolve_local_macos_computer_host_facts",
                return_value=_host_facts(),
            ),
        ):
            mounted = load_and_mount_plugin_runtime(
                home=base.app_home, plugin_source_roots=(base.source_root,)
            )
            try:
                records = mounted.computer_resources.inspection_records(
                    durable_quarantined_physical_resource_lock_ids=()
                )
                if len(records) != 1:
                    raise AssertionError("The real computer fixture did not mount exactly once")
                prepared = mounted.computer_resources.prepare_resource_for_challenge(
                    resource_reference=records[0].descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
                resource = prepare_sequential_run_computer_resource(
                    app_home=base.app_home,
                    storage_provider=runtime_storage_provider(
                        base.app_home, mounted.loading_result
                    ),
                    catalog=mounted.computer_resources,
                    prepared_resource=prepared,
                    presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
                    approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
                    predicate_count=1,
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                    challenge_token=_RUN_CHALLENGE_TOKEN,
                )
                binding = _binding(child=child, computer_binding=resource.binding)
                authority = sequential_agent_run_authority_scope(
                    initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli"),
                    binding=binding,
                    plan_commitment=_PLAN_COMMITMENT,
                )
                proof = computer_module._mint_sequential_fixture_computer_currentness_from_prepared_resource(
                    app_home=base.app_home,
                    plugin_source_roots=(base.source_root,),
                    mounted_runtime=mounted,
                    prepared_resource=prepared,
                    run_resource=resource,
                    binding=binding,
                    authority_scope=authority,
                )
                yield SimpleNamespace(
                    home=base.app_home,
                    root=base.source_root,
                    mounted=mounted,
                    manager=manager,
                    prepared=prepared,
                    resource=resource,
                    binding=binding,
                    authority=authority,
                    proof=proof,
                    computer_calls=computer_calls,
                )
            finally:
                asyncio.run(mounted.stop())
