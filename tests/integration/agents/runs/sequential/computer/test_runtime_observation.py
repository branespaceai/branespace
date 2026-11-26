"""Computer currentness observes a mounted namespace and falls back on real drift."""

from __future__ import annotations

import asyncio
import json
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
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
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
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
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
    def test_preparation_reads_runtime_and_quarantine_before_resolving_resource(self):
        with _computer_harness() as harness:
            provider = harness.resource._storage_provider
            acquire = provider.phase_session
            catalog = harness.mounted.computer_resources
            prepare = type(catalog).inspect_bound_resource
            phases, active, callbacks = [], [], []

            @contextmanager
            def phase_session(owner, *args, **kwargs):
                self.assertIs(owner, provider)
                with acquire(*args, **kwargs) as phase:
                    phases.append(phase)
                    active.append(phase)
                    yield phase
                active.pop()

            def prepare_resource(owner, **kwargs):
                self.assertEqual(active, [], "Storage must close before the plugin resolver")
                callbacks.append(owner)
                return prepare(owner, **kwargs)

            with (
                patch.object(type(provider), "phase_session", phase_session),
                patch.object(type(catalog), "inspect_bound_resource", prepare_resource),
                patch.object(
                    type(provider),
                    "session",
                    side_effect=AssertionError("Preparation opened a raw session"),
                ),
            ):
                self.assertIs(
                    harness.proof._inspect_mounted_resource(enforce_shared_quarantine=True),
                    SEQUENTIAL_EXECUTION_CURRENT,
                )
            self.assertEqual(len(phases), 1)
            self.assertEqual(callbacks, [catalog])

    def test_preparation_cleanup_failure_blocks_resource_resolver(self):
        with _computer_harness() as harness:
            provider = harness.resource._storage_provider
            acquire = provider.phase_session

            @contextmanager
            def failed_cleanup(owner, *args, **kwargs):
                self.assertIs(owner, provider)
                with acquire(*args, **kwargs) as phase:
                    yield phase
                raise OSError("fixture preparation cleanup failure")

            with (
                patch.object(type(provider), "phase_session", failed_cleanup),
                patch.object(
                    type(harness.mounted.computer_resources), "inspect_bound_resource"
                ) as resolve,
            ):
                self.assertIs(
                    harness.proof._inspect_mounted_resource(enforce_shared_quarantine=True),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )
            resolve.assert_not_called()

    def test_repeated_inspection_uses_mounted_contributions_and_revokes_each_preparation(self):
        with _computer_harness() as harness:
            before = _events(harness)
            catalog = harness.mounted.computer_resources
            revoked = []
            original = type(catalog).revoke_prepared_resource

            def revoke(owner, preparation):
                revoked.append(preparation)
                return original(owner, preparation)

            with (
                _without_registration(),
                patch.object(
                    computer_module,
                    "load_plugin_runtime_providers",
                    side_effect=AssertionError("Unchanged computer namespace reloaded"),
                ) as loaded,
                patch.object(type(catalog), "revoke_prepared_resource", new=revoke),
            ):
                for _ in range(3):
                    self.assertIs(_inspect(harness), SEQUENTIAL_EXECUTION_CURRENT)
            loaded.assert_not_called()
            self.assertEqual(len(revoked), 3)
            self.assertEqual(len({id(item) for item in revoked}), 3)
            self.assertEqual(harness.manager.launch_count, 1)
            self.assertEqual(harness.manager.leases, [])
            self.assertEqual(_events(harness), before)
            self.assertFalse(harness.computer_calls.exists())

    def test_real_disable_reloads_changed_namespace_and_withholds_currentness(self):
        with _computer_harness() as harness:
            self.assertIs(_inspect(harness), SEQUENTIAL_EXECUTION_CURRENT)
            disable_plugin(
                home=harness.home,
                plugin_id=COMPUTER_PLUGIN_ID,
                plugin_source_roots=(harness.root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before = _events(harness)
            original_result = _inspect_with_original_loader(harness)
            self.assertIs(original_result, SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            with patch.object(
                computer_module,
                "load_plugin_runtime_providers",
                wraps=load_plugin_runtime_providers,
            ) as loaded:
                self.assertIs(_inspect(harness), original_result)
            loaded.assert_called_once_with(
                home=harness.home,
                plugin_source_roots=(harness.root,),
                storage_provider=harness.resource._storage_provider,
            )
            self.assertEqual(_events(harness), before)
            self.assertFalse(harness.computer_calls.exists())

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

    def test_new_activated_provider_id_collision_uses_full_loader_namespace_check(self):
        with _computer_harness() as harness:
            self.assertIs(_inspect(harness), SEQUENTIAL_EXECUTION_CURRENT)
            _install_collision_plugin(harness.home, harness.root)
            before = _events(harness)
            original_result = _inspect_with_original_loader(harness)
            self.assertIsNot(original_result, SEQUENTIAL_EXECUTION_CURRENT)
            reported = _events(harness)
            self.assertEqual(reported[: len(before)], before)
            observations = reported[len(before) :]
            self.assertEqual(len(observations), 2)
            self.assertTrue(
                all(
                    event.event_type == "core.operational_failure.observed"
                    for event in observations
                )
            )
            self.assertEqual(
                {event.payload["observation"]["plugin_id"] for event in observations},
                {COMPUTER_PLUGIN_ID, "ai.fixture.computer_collision"},
            )
            with patch.object(
                computer_module,
                "load_plugin_runtime_providers",
                wraps=load_plugin_runtime_providers,
            ) as loaded:
                self.assertIs(_inspect(harness), original_result)
            loaded.assert_called_once_with(
                home=harness.home,
                plugin_source_roots=(harness.root,),
                storage_provider=harness.resource._storage_provider,
            )
            # Re-observing the same rejected release is idempotent. Loading
            # diagnostics are required by ADR-167, not a computer effect.
            self.assertEqual(_events(harness), reported)
            self.assertFalse(harness.computer_calls.exists())

    def test_denied_profile_match_still_revokes_the_exact_prepared_resource(self):
        with _computer_harness() as harness:
            catalog = harness.mounted.computer_resources
            revoked = []
            original = type(catalog).revoke_prepared_resource

            def revoke(owner, preparation):
                revoked.append(preparation)
                return original(owner, preparation)

            with (
                _without_registration(),
                patch.object(
                    computer_module,
                    "_prepared_resource_matches_sealed_run_profile",
                    return_value=False,
                ),
                patch.object(type(catalog), "revoke_prepared_resource", new=revoke),
            ):
                self.assertIs(_inspect(harness), SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
            self.assertEqual(len(revoked), 1)
            self.assertEqual(revoked[0].binding, harness.prepared.binding)
            self.assertEqual(harness.manager.leases, [])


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


def _install_collision_plugin(home, root):
    plugin_id = "ai.fixture.computer_collision"
    folder = root / "additional_namespace_fixture"
    # Both staged entrypoints publish the same exact provider ID. The original
    # loader's global collision check must see both contributions.
    shutil.copytree(root / "sequential_computer", folder)
    manifest = json.loads((folder / "plugin.json").read_text())
    manifest["id"] = plugin_id
    manifest["name"] = "Duplicate computer provider fixture"
    (folder / "plugin.json").write_text(json.dumps(manifest))
    install_enable_activate_plugin(home, plugin_id, root)


@contextmanager
def _computer_harness():
    with tempfile.TemporaryDirectory(prefix="sequential-computer-observation-") as temporary:
        base, _ = _build_dependency_fixture(Path(temporary).resolve())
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
            loading = load_plugin_runtime_providers(
                home=base.app_home, plugin_source_roots=(base.source_root,)
            )
            mounted = mount_plugin_runtime(
                home=base.app_home, source_roots=(base.source_root,), loading_result=loading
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
                    storage_provider=runtime_storage_provider(base.app_home, loading),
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
