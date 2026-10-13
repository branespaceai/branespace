from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.extensions.management.lifecycle.commands as lifecycle_commands
import branespace.app.services.memory.operation_databases.database_facets as database_facets
import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
import branespace.app.services.memory.revectorizations.execution.runner as revectorization_runner
import branespace.app.services.memory.revectorizations.provider.checkpoints as checkpoints
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_database_admission,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MemoryOperationDatabaseFacetUnavailable,
    _open_memory_operation_database_facet,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseContext,
)
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _MemoryRevectorizationJobAcquisitionLane,
)
from branespace.app.services.memory.revectorizations.execution.runner import (
    _MemoryRevectorizationRunnerResultState,
    _run_memory_revectorization_job_once,
)
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    acquire_memory_active_generation_exclusive_provider_fence,
    acquire_memory_active_generation_exclusive_scope_fence,
    acquire_memory_active_generation_shared_scope_fence,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.memory.operations.database_facets.memory_operation_database_facet_support import (
    _mount,
    _prepare_observe_facet,
    _revoke_exact_observe_authority,
)
from tests.integration.memory.profile_data.operation_facets.memory_profile_operation_database_facet_support import (
    _claim_observe_lane,
    _read_memory_item_keys,
    _release_and_stop,
    _set_exact_authority,
)
from tests.support.memory.operations.operation_database import (
    _build_database_fixture,
    _observe_participant,
)
from tests.support.memory.profiles.profile_coordination import _build_join_fixture
from tests.support.memory.revectorization.start import (
    MEMORY_PLUGIN_ID,
    MEMORY_SCOPE_ID,
    _cli_start,
    _insert_active_generation,
    _install_handler,
    _patched_target,
)
from tests.support.memory.revectorization.start import (
    _build_fixture as _build_revectorization_fixture,
)
from tests.support.substrate.cli import install_lifecycle_record, write_manifest
from tests.support.substrate.home import initialized_home


class _TrackedFence:
    def __init__(self, delegate: Any) -> None:
        self._delegate = delegate
        self.active = True
        self.release_calls = 0

    def release(self) -> None:
        self.release_calls += 1
        self._delegate.release()
        self.active = False


def _start_thread(callback: Any) -> tuple[Thread, Event, dict[str, Any]]:
    finished = Event()
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["result"] = callback()
        except BaseException as error:
            outcome["error"] = error
        finally:
            finished.set()

    thread = Thread(target=run, daemon=True)
    thread.start()
    return thread, finished, outcome


@contextmanager
def _patched_revectorization_target(fixture: Any):
    def inspect_target(**_kwargs: Any):
        return fixture.eligibility

    def resolve_target(**_kwargs: Any):
        return fixture.target_binding

    with ExitStack() as stack:
        for module in (reacquisition, checkpoints):
            stack.enter_context(
                patch.object(
                    module,
                    "_inspect_memory_revectorization_target_eligibility",
                    side_effect=inspect_target,
                )
            )
            stack.enter_context(
                patch.object(
                    module,
                    "resolve_model_embedding_operation_binding",
                    side_effect=resolve_target,
                )
            )
        yield


class MemoryActiveGenerationWriterPathFenceTests(unittest.TestCase):
    def test_generic_observe_revalidates_revoked_authority_after_waiting_for_shared_fence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            participant = _observe_participant(fixture)
            operation = _open_memory_operation_database_facet(
                _prepare_observe_facet(fixture, mounted, participant)
            )
            operation.__enter__()
            context = operation.provider_context
            provider_plugin_id = participant.provider.provider_plugin_id
            memory_scope_id = participant.selection.memory_scope.memory_scope_id
            successful_trackers: list[_TrackedFence] = []

            def acquire_for_success(**kwargs: Any) -> _TrackedFence:
                self.assertEqual(kwargs["app_home"], fixture.app_home)
                self.assertEqual(kwargs["provider_plugin_id"], provider_plugin_id)
                self.assertEqual(kwargs["memory_scope_id"], memory_scope_id)
                tracker = _TrackedFence(
                    acquire_memory_active_generation_exclusive_scope_fence(**kwargs)
                )
                successful_trackers.append(tracker)
                return tracker

            def successful_write(database: Any) -> int:
                self.assertEqual(len(successful_trackers), 1)
                self.assertTrue(successful_trackers[0].active)
                return database.execute(
                    "INSERT INTO bridge_probe(probe_key, probe_value) VALUES (?, ?)",
                    ("fenced-generic-observe", 1),
                )

            with patch.object(
                database_facets,
                "_acquire_memory_active_generation_scope_writer_fence",
                side_effect=acquire_for_success,
            ):
                self.assertEqual(context.with_transaction(successful_write), 1)

            self.assertEqual(successful_trackers[0].release_calls, 1)
            self.assertFalse(successful_trackers[0].active)
            shared_fence = acquire_memory_active_generation_shared_scope_fence(
                app_home=fixture.app_home,
                provider_plugin_id=provider_plugin_id,
                memory_scope_id=memory_scope_id,
            )
            attempted = Event()
            trackers: list[_TrackedFence] = []
            private_transactions = 0
            callback_called = False
            original_private_transaction = MemoryProviderDatabaseContext.with_transaction

            def acquire_exclusive(**kwargs: Any) -> _TrackedFence:
                self.assertEqual(kwargs["app_home"], fixture.app_home)
                self.assertEqual(kwargs["provider_plugin_id"], provider_plugin_id)
                self.assertEqual(kwargs["memory_scope_id"], memory_scope_id)
                attempted.set()
                tracker = _TrackedFence(
                    acquire_memory_active_generation_exclusive_scope_fence(**kwargs)
                )
                trackers.append(tracker)
                return tracker

            def record_private_transaction(
                database_context: MemoryProviderDatabaseContext,
                work: Any,
            ) -> Any:
                nonlocal private_transactions
                private_transactions += 1
                return original_private_transaction(database_context, work)

            def forbidden_write(database: Any) -> None:
                nonlocal callback_called
                callback_called = True
                database.execute(
                    "INSERT INTO bridge_probe(probe_key, probe_value) VALUES (?, ?)",
                    ("stale-generic-observe", 1),
                )

            try:
                with (
                    patch.object(
                        database_facets,
                        "_acquire_memory_active_generation_scope_writer_fence",
                        side_effect=acquire_exclusive,
                    ),
                    patch.object(
                        MemoryProviderDatabaseContext,
                        "with_transaction",
                        new=record_private_transaction,
                    ),
                ):
                    thread, finished, outcome = _start_thread(
                        lambda: context.with_transaction(forbidden_write)
                    )
                    self.assertTrue(attempted.wait(timeout=10))
                    self.assertFalse(finished.wait(timeout=0.05))
                    _revoke_exact_observe_authority(fixture, participant)
                    shared_fence.release()
                    shared_fence = None
                    self.assertTrue(finished.wait(timeout=10))
                    thread.join(timeout=10)

                self.assertFalse(thread.is_alive())
                self.assertIsInstance(
                    outcome.get("error"),
                    _MemoryOperationDatabaseFacetUnavailable,
                )
                self.assertNotIn("result", outcome)
                self.assertFalse(callback_called)
                self.assertEqual(private_transactions, 0)
                self.assertEqual(len(trackers), 1)
                self.assertEqual(trackers[0].release_calls, 1)
                self.assertFalse(trackers[0].active)
            finally:
                if shared_fence is not None:
                    with suppress(BaseException):
                        shared_fence.release()
                with suppress(BaseException):
                    operation.interrupt_and_revoke()
                asyncio.run(mounted.stop())

    def test_profile_observe_revalidates_revoked_authority_after_shared_fence_wait(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                with_memory_provider_databases=True,
            )
            owner = other = custody = operation = None
            shared_fence = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                participant = lane.participant
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(prepared)
                operation.__enter__()
                context = operation.provider_context
                provider_plugin_id = participant.provider.provider_plugin_id
                memory_scope_id = participant.selection.memory_scope.memory_scope_id
                shared_fence = acquire_memory_active_generation_shared_scope_fence(
                    app_home=joined.fixture.memory.app_home,
                    provider_plugin_id=provider_plugin_id,
                    memory_scope_id=memory_scope_id,
                )
                attempted = Event()
                trackers: list[_TrackedFence] = []
                private_transactions = 0
                callback_called = False
                original_private_transaction = MemoryProviderDatabaseContext.with_transaction

                def acquire_exclusive(**kwargs: Any) -> _TrackedFence:
                    self.assertEqual(kwargs["app_home"], joined.fixture.memory.app_home)
                    self.assertEqual(kwargs["provider_plugin_id"], provider_plugin_id)
                    self.assertEqual(kwargs["memory_scope_id"], memory_scope_id)
                    attempted.set()
                    tracker = _TrackedFence(
                        acquire_memory_active_generation_exclusive_scope_fence(**kwargs)
                    )
                    trackers.append(tracker)
                    return tracker

                def record_private_transaction(
                    database_context: MemoryProviderDatabaseContext,
                    work: Any,
                ) -> Any:
                    nonlocal private_transactions
                    private_transactions += 1
                    return original_private_transaction(database_context, work)

                def forbidden_write(database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True
                    database.execute(
                        "INSERT INTO memory_items(item_key) VALUES (?)",
                        ("stale-profile-observe",),
                    )

                with (
                    patch.object(
                        profile_database_admission,
                        "acquire_memory_active_generation_exclusive_scope_fence",
                        side_effect=acquire_exclusive,
                    ),
                    patch.object(
                        MemoryProviderDatabaseContext,
                        "with_transaction",
                        new=record_private_transaction,
                    ),
                ):
                    thread, finished, outcome = _start_thread(
                        lambda: context.with_transaction(forbidden_write)
                    )
                    self.assertTrue(attempted.wait(timeout=10))
                    self.assertFalse(finished.wait(timeout=0.05))
                    _set_exact_authority(joined, participant, active=False)
                    shared_fence.release()
                    shared_fence = None
                    self.assertTrue(finished.wait(timeout=10))
                    thread.join(timeout=10)

                self.assertFalse(thread.is_alive())
                self.assertIsInstance(
                    outcome.get("error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertNotIn("result", outcome)
                self.assertFalse(callback_called)
                self.assertEqual(private_transactions, 0)
                self.assertEqual(
                    _read_memory_item_keys(joined, provider_plugin_id),
                    (),
                )
                self.assertEqual(len(trackers), 1)
                self.assertEqual(trackers[0].release_calls, 1)
                self.assertFalse(trackers[0].active)
            finally:
                if shared_fence is not None:
                    with suppress(BaseException):
                        shared_fence.release()
                if operation is not None:
                    with suppress(BaseException):
                        operation.interrupt_and_revoke()
                _release_and_stop(
                    joined,
                    owner=owner,
                    other=other,
                    custody=custody,
                )

    def test_revectorization_reacquires_currentness_after_shared_fence_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_revectorization_fixture(Path(tmpdir))
            shared_fence = None
            try:
                _insert_active_generation(fixture)
                with _patched_target(fixture):
                    started = _cli_start(fixture)
                self.assertEqual(started.result_state, "queued")
                assert started.job_id is not None
                enclosed_handler_called = False
                successful_trackers: list[_TrackedFence] = []

                def enclosed_handler(_request: Any, _context: Any) -> Any:
                    nonlocal enclosed_handler_called
                    enclosed_handler_called = True
                    self.assertEqual(len(successful_trackers), 1)
                    self.assertTrue(successful_trackers[0].active)
                    return {"schema_version": 1, "outcome": "activated"}

                def acquire_for_success(**kwargs: Any) -> _TrackedFence:
                    self.assertEqual(kwargs["app_home"], fixture.app_home)
                    self.assertEqual(kwargs["provider_plugin_id"], MEMORY_PLUGIN_ID)
                    self.assertEqual(kwargs["memory_scope_id"], MEMORY_SCOPE_ID)
                    tracker = _TrackedFence(
                        acquire_memory_active_generation_exclusive_scope_fence(**kwargs)
                    )
                    successful_trackers.append(tracker)
                    return tracker

                _install_handler(fixture, enclosed_handler)
                with (
                    _patched_revectorization_target(fixture),
                    patch.object(
                        revectorization_runner,
                        "acquire_memory_active_generation_exclusive_scope_fence",
                        side_effect=acquire_for_success,
                    ),
                ):
                    enclosed_result = _run_memory_revectorization_job_once(
                        app_home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        job_id=started.job_id,
                        lane=_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                    )

                self.assertIs(
                    enclosed_result.state,
                    _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
                )
                self.assertTrue(enclosed_handler_called)
                self.assertEqual(len(successful_trackers), 1)
                self.assertEqual(successful_trackers[0].release_calls, 1)
                self.assertFalse(successful_trackers[0].active)
                handler_called = False

                def forbidden_handler(_request: Any, _context: Any) -> Any:
                    nonlocal handler_called
                    handler_called = True
                    return {"schema_version": 1, "outcome": "activated"}

                _install_handler(fixture, forbidden_handler)
                shared_fence = acquire_memory_active_generation_shared_scope_fence(
                    app_home=fixture.app_home,
                    provider_plugin_id=MEMORY_PLUGIN_ID,
                    memory_scope_id=MEMORY_SCOPE_ID,
                )
                attempted = Event()
                trackers: list[_TrackedFence] = []

                def acquire_exclusive(**kwargs: Any) -> _TrackedFence:
                    self.assertEqual(kwargs["app_home"], fixture.app_home)
                    self.assertEqual(kwargs["provider_plugin_id"], MEMORY_PLUGIN_ID)
                    self.assertEqual(kwargs["memory_scope_id"], MEMORY_SCOPE_ID)
                    attempted.set()
                    tracker = _TrackedFence(
                        acquire_memory_active_generation_exclusive_scope_fence(**kwargs)
                    )
                    trackers.append(tracker)
                    return tracker

                with (
                    _patched_revectorization_target(fixture),
                    patch.object(
                        revectorization_runner,
                        "acquire_memory_active_generation_exclusive_scope_fence",
                        side_effect=acquire_exclusive,
                    ),
                    patch.object(
                        revectorization_runner,
                        "_open_memory_provider_database",
                        wraps=revectorization_runner._open_memory_provider_database,
                    ) as open_private_database,
                ):
                    thread, finished, outcome = _start_thread(
                        lambda: _run_memory_revectorization_job_once(
                            app_home=fixture.app_home,
                            plugin_source_roots=(fixture.source_root,),
                            mounted_runtime=fixture.mounted_runtime,
                            job_id=started.job_id,
                            lane=_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                        )
                    )
                    self.assertTrue(attempted.wait(timeout=10))
                    self.assertFalse(finished.wait(timeout=0.05))
                    disable_plugin(
                        home=fixture.app_home,
                        plugin_id=MEMORY_PLUGIN_ID,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                    shared_fence.release()
                    shared_fence = None
                    self.assertTrue(finished.wait(timeout=10))
                    thread.join(timeout=10)

                self.assertFalse(thread.is_alive())
                self.assertNotIn("error", outcome)
                result = outcome["result"]
                self.assertIs(
                    result.state,
                    _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
                )
                self.assertFalse(handler_called)
                open_private_database.assert_not_called()
                self.assertEqual(len(trackers), 1)
                self.assertEqual(trackers[0].release_calls, 1)
                self.assertFalse(trackers[0].active)
            finally:
                if shared_fence is not None:
                    with suppress(BaseException):
                        shared_fence.release()
                asyncio.run(fixture.mounted_runtime.stop())

    def test_activation_migration_revalidates_plan_after_provider_fence_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = initialized_home(root)
            source_root = root / "plugins"
            plugin_id = "ai.branespace.fixture.memory_migration_fence"
            manifest_path = source_root / "memory_migration_fence" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Memory Migration Fence Fixture",
                entrypoints={"python": "fixture_runtime:register"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                "CREATE TABLE forbidden_stale_migration (id TEXT PRIMARY KEY);\n",
                encoding="utf-8",
            )
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Memory Migration Fence Fixture",
                state=PluginLifecycleState.ENABLED,
                source_root=str(source_root),
                manifest_path=str(manifest_path),
            )
            discovery = discover_source_plugins((source_root,))
            candidates = discover_activation_manifest_candidates(discovery)
            shared_fence = acquire_memory_active_generation_shared_scope_fence(
                app_home=app_home,
                provider_plugin_id=plugin_id,
                memory_scope_id="fixture.memory.migration.fence.scope.v1",
            )
            attempted = Event()
            trackers: list[_TrackedFence] = []

            def acquire_exclusive(**kwargs: Any) -> _TrackedFence:
                self.assertEqual(kwargs["app_home"], app_home)
                self.assertEqual(kwargs["provider_plugin_id"], plugin_id)
                attempted.set()
                tracker = _TrackedFence(
                    acquire_memory_active_generation_exclusive_provider_fence(**kwargs)
                )
                trackers.append(tracker)
                return tracker

            try:
                with (
                    patch.object(
                        lifecycle_commands,
                        "acquire_memory_active_generation_exclusive_provider_fence",
                        side_effect=acquire_exclusive,
                    ),
                    patch.object(
                        lifecycle_commands,
                        "load_plugin_migrations",
                        wraps=lifecycle_commands.load_plugin_migrations,
                    ) as load_migrations,
                    patch.object(
                        lifecycle_commands,
                        "connect_plugin_database",
                        wraps=lifecycle_commands.connect_plugin_database,
                    ) as connect_private_database,
                    patch.object(
                        lifecycle_commands,
                        "run_plugin_migrations",
                        wraps=lifecycle_commands.run_plugin_migrations,
                    ) as run_migrations,
                ):
                    thread, finished, outcome = _start_thread(
                        lambda: lifecycle_commands.activation_migration_phase_result(
                            app_home=app_home,
                            storage_provider=lifecycle_commands.select_core_storage(
                                app_home
                            ).conversation_storage(),
                            plugin_id=plugin_id,
                            activation_candidates=candidates,
                            source_conflicts=discovery.conflicts,
                            actor_id=None,
                        )
                    )
                    self.assertTrue(attempted.wait(timeout=10))
                    self.assertFalse(finished.wait(timeout=0.05))
                    disable_plugin(
                        home=app_home,
                        plugin_id=plugin_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                    shared_fence.release()
                    shared_fence = None
                    self.assertTrue(finished.wait(timeout=10))
                    thread.join(timeout=10)

                self.assertFalse(thread.is_alive())
                self.assertNotIn("error", outcome)
                result = outcome["result"]
                self.assertIsNotNone(result)
                self.assertFalse(result.succeeded)
                self.assertIn("plan changed", result.failure_detail)
                load_migrations.assert_not_called()
                connect_private_database.assert_not_called()
                run_migrations.assert_not_called()
                self.assertFalse(plugin_database_path(app_home, plugin_id=plugin_id).exists())
                self.assertEqual(len(trackers), 1)
                self.assertEqual(trackers[0].release_calls, 1)
                self.assertFalse(trackers[0].active)
            finally:
                if shared_fence is not None:
                    with suppress(BaseException):
                        shared_fence.release()


if __name__ == "__main__":
    unittest.main()
