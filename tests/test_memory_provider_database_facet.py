from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import unittest
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any
from unittest.mock import PropertyMock, patch

from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.memory_provider_databases import commands as database_commands
from branespace.app.services.memory_provider_databases import queries as database_queries
from branespace.app.services.memory_provider_databases.commands import (
    MemoryProviderDatabaseContext,
    _open_memory_provider_database,
)
from branespace.app.services.memory_provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.app.services.memory_provider_databases.queries import (
    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON,
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_provider_database,
    _revalidate_prepared_memory_provider_database,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
from branespace.app.services.plugins.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.data_layer.sqlite.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseUnavailable,
)
from branespace.data_layer.sqlite.plugins.provider_database import (
    MemoryProviderDatabaseControllerSnapshot as SQLiteMemoryProviderDatabaseControllerSnapshot,
)
from branespace.data_layer.sqlite.plugins.provider_database import (
    MemoryProviderDatabaseSessionOutcome as SQLiteMemoryProviderDatabaseSessionOutcome,
)
from branespace.data_layer.sqlite.plugins.provider_database import (
    MemoryProviderDatabaseSessionSnapshot as SQLiteMemoryProviderDatabaseSessionSnapshot,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMode,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_PLUGIN_ROOT = PROJECT_ROOT / "plugins"
OPERATION_BINDING_DIGEST = "sha256:" + ("a" * 64)


@dataclass(frozen=True, slots=True)
class FixtureProvider:
    plugin_id: str
    provider_id: str
    plugin_dir: Path
    marker_path: Path


class MemoryDatabaseFacetFixture:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.app_home = ensure_home(root / ".branespace")
        initialize_database(self.app_home)
        self.plugin_root = root / "plugins"
        self.plugin_root.mkdir()
        self.source_roots = (self.plugin_root,)
        steward_dir = self.plugin_root / "core-memory"
        steward_dir.mkdir()
        steward_manifest = json.loads(
            (CORE_PLUGIN_ROOT / "core.memory" / "plugin.json").read_text(encoding="utf-8")
        )
        _write_json(steward_dir / "plugin.json", steward_manifest)

    def add_provider(self, suffix: str) -> FixtureProvider:
        plugin_id = f"ai.branespace.fixture.memory_{suffix}"
        provider_id = f"fixture.memory_{suffix}.observe"
        plugin_dir = self.plugin_root / f"memory-{suffix}"
        plugin_dir.mkdir()
        marker_path = self.root / f"handler-{suffix}-called"
        (plugin_dir / "runtime.py").write_text(
            _runtime_source(
                provider_id=provider_id,
                marker_path=marker_path,
            ),
            encoding="utf-8",
        )
        migration_path = plugin_dir / "migrations" / "001_memory.sql"
        migration_path.parent.mkdir()
        migration_path.write_text(
            """
            CREATE TABLE memory_items (
                item_key TEXT PRIMARY KEY NOT NULL,
                item_value TEXT NOT NULL
            );
            """.strip(),
            encoding="utf-8",
        )
        _write_json(
            plugin_dir / "plugin.json",
            _provider_manifest(plugin_id=plugin_id),
        )
        self._install_enable_activate(plugin_id)
        return FixtureProvider(
            plugin_id=plugin_id,
            provider_id=provider_id,
            plugin_dir=plugin_dir,
            marker_path=marker_path,
        )

    def mount(self):
        return load_and_mount_plugin_runtime(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
        )

    def prepare(self, mounted: Any, provider: FixtureProvider):
        return _prepare_memory_provider_database(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            mounted_runtime=mounted,
            provider_id=provider.provider_id,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            operation_binding_digest=OPERATION_BINDING_DIGEST,
        )

    def _install_enable_activate(self, plugin_id: str) -> None:
        install_plugin(
            home=self.app_home,
            plugin_id=plugin_id,
            plugin_source_roots=self.source_roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        enable_plugin(
            home=self.app_home,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        result = activate_plugin(
            home=self.app_home,
            plugin_id=plugin_id,
            plugin_source_roots=self.source_roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        if not result.activated:
            raise AssertionError(result.failure_detail)


class MemoryProviderDatabaseFacetTests(unittest.TestCase):
    def test_source_only_contract_steward_admits_exact_private_database_facet(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("source_only_steward")
            mounted = fixture.mount()
            self.assertNotIn(
                MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
                {
                    activation.plugin_id
                    for activation in mounted.loading_result.activated_manifest_digests
                },
            )
            prepared = fixture.prepare(mounted, provider)

            with _open_memory_provider_database(prepared) as operation:
                result = operation.provider_context.with_transaction(
                    lambda database: database.execute(
                        "INSERT INTO memory_items(item_key, item_value) VALUES (?, ?)",
                        ("source-only", "accepted"),
                    )
                )

            self.assertEqual(result, 1)

    def test_mount_home_and_source_roots_cannot_be_substituted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("mount_identity")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            other_home = fixture.root / "other-home"
            other_root = fixture.root / "other-plugins"
            other_root.mkdir()

            prepare_substitutions = (
                (other_home, fixture.source_roots),
                (fixture.app_home, (other_root,)),
            )
            for home, source_roots in prepare_substitutions:
                with self.subTest(phase="prepare", home=home, roots=source_roots):
                    with patch.object(
                        database_queries,
                        "_resolve_current_memory_provider_database_binding",
                        return_value=prepared.binding,
                    ) as resolver:
                        self._assert_facet_unavailable(
                            lambda selected_home=home, selected_roots=source_roots: (
                                _prepare_memory_provider_database(
                                    home=selected_home,
                                    plugin_source_roots=selected_roots,
                                    mounted_runtime=mounted,
                                    provider_id=provider.provider_id,
                                    capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                                    operation_binding_digest=OPERATION_BINDING_DIGEST,
                                )
                            )
                        )
                    resolver.assert_not_called()

            revalidation_substitutions = (
                replace(prepared, _app_home=other_home.resolve()),
                replace(prepared, _plugin_source_roots=(other_root.resolve(),)),
            )
            for forged in revalidation_substitutions:
                with self.subTest(
                    phase="revalidate",
                    home=forged._app_home,
                    roots=forged._plugin_source_roots,
                ):
                    with patch.object(
                        database_queries,
                        "_resolve_current_memory_provider_database_binding",
                        return_value=prepared.binding,
                    ) as resolver:
                        self._assert_facet_unavailable(
                            lambda selected=forged: _revalidate_prepared_memory_provider_database(
                                selected
                            )
                        )
                    resolver.assert_not_called()

    def test_exact_binding_and_multiple_sequential_transactions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("first")
            mounted = fixture.mount()

            prepared = fixture.prepare(mounted, provider)

            self.assertFalse(provider.marker_path.exists())
            self.assertEqual(prepared.binding.provider_plugin_id, provider.plugin_id)
            self.assertEqual(prepared.binding.provider_id, provider.provider_id)
            self.assertEqual(prepared.binding.mode, MemoryProviderDatabaseMode.WRITE)
            self.assertEqual(
                tuple(item.migration_path for item in prepared.binding.migrations),
                ("migrations/001_memory.sql",),
            )
            self.assertEqual(prepared.binding.operation_binding_digest, OPERATION_BINDING_DIGEST)
            self.assertNotIn(tmpdir, repr(prepared))

            with _open_memory_provider_database(prepared) as operation:
                context = operation.provider_context
                retained = context
                self.assertEqual(
                    tuple(name for name in dir(context) if not name.startswith("_")),
                    ("with_transaction",),
                )
                self.assertEqual(MemoryProviderDatabaseContext.__slots__, ("__invoke",))
                self.assertFalse(hasattr(context, "_controller"))
                self.assertFalse(hasattr(context, "binding"))
                self.assertFalse(hasattr(context, "database_path"))
                self.assertNotIn(tmpdir, repr(context))
                self.assertEqual(
                    context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key, item_value) VALUES (?, ?)",
                            ("shared", "first"),
                        )
                    ),
                    1,
                )
                self.assertEqual(
                    context.with_transaction(
                        lambda database: database.fetch_one(
                            "SELECT item_value FROM memory_items WHERE item_key = ?",
                            ("shared",),
                        )
                    ),
                    ("first",),
                )

            snapshot = operation.snapshot
            self.assertIsNotNone(snapshot)
            assert snapshot is not None
            self.assertIs(type(snapshot), MemoryProviderDatabaseOperationSnapshot)
            self.assertEqual(
                tuple(item.name for item in fields(MemoryProviderDatabaseOperationSnapshot)),
                ("sessions", "revoked", "outcome_unknown"),
            )
            self.assertEqual(
                tuple(item.name for item in fields(MemoryProviderDatabaseSessionSnapshot)),
                ("ordinal", "mode", "outcome"),
            )
            self.assertEqual(tuple(item.ordinal for item in snapshot.sessions), (1, 2))
            self.assertTrue(
                all(
                    type(item) is MemoryProviderDatabaseSessionSnapshot
                    for item in snapshot.sessions
                )
            )
            self.assertEqual(
                tuple(item.mode for item in snapshot.sessions),
                (
                    MemoryProviderDatabaseSessionMode.WRITE,
                    MemoryProviderDatabaseSessionMode.WRITE,
                ),
            )
            self.assertEqual(
                tuple(item.outcome for item in snapshot.sessions),
                (
                    MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                    MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                ),
            )
            self.assertTrue(snapshot.revoked)
            self.assertFalse(snapshot.outcome_unknown)
            self.assertEqual(
                repr(snapshot),
                "<memory provider database operation snapshot>",
            )
            self.assertNotIn("data_layer", type(snapshot).__module__)
            self._assert_provider_unavailable(
                lambda: retained.with_transaction(lambda _database: None)
            )
            self.assertFalse(provider.marker_path.exists())

    def test_application_snapshot_vocabulary_is_frozen_closed_and_exact(self) -> None:
        self.assertEqual(
            tuple(item.value for item in MemoryProviderDatabaseSessionMode),
            ("read", "write", "maintenance"),
        )
        self.assertEqual(
            tuple(item.value for item in MemoryProviderDatabaseSessionOutcome),
            (
                "known_read",
                "known_committed",
                "known_rolled_back",
                "outcome_unknown",
            ),
        )
        session = MemoryProviderDatabaseSessionSnapshot(
            ordinal=1,
            mode=MemoryProviderDatabaseSessionMode.READ,
            outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
        )
        snapshot = MemoryProviderDatabaseOperationSnapshot(
            sessions=(session,),
            revoked=True,
            outcome_unknown=False,
        )
        with self.assertRaises((AttributeError, TypeError)):
            snapshot.revoked = False  # type: ignore[misc]
        invalid_sessions = (
            {"ordinal": True, "mode": session.mode, "outcome": session.outcome},
            {"ordinal": 0, "mode": session.mode, "outcome": session.outcome},
            {"ordinal": 1, "mode": "read", "outcome": session.outcome},
            {"ordinal": 1, "mode": session.mode, "outcome": "known_read"},
            {
                "ordinal": 1,
                "mode": MemoryProviderDatabaseSessionMode.READ,
                "outcome": MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
            },
        )
        for arguments in invalid_sessions:
            with self.subTest(session=arguments), self.assertRaises(ValueError):
                MemoryProviderDatabaseSessionSnapshot(**arguments)  # type: ignore[arg-type]
        invalid_operations = (
            {"sessions": [session], "revoked": True, "outcome_unknown": False},
            {"sessions": (replace(session, ordinal=2),), "revoked": True, "outcome_unknown": False},
            {"sessions": (session,), "revoked": False, "outcome_unknown": False},
            {"sessions": (session,), "revoked": True, "outcome_unknown": True},
        )
        for arguments in invalid_operations:
            with self.subTest(operation=arguments), self.assertRaises(ValueError):
                MemoryProviderDatabaseOperationSnapshot(**arguments)  # type: ignore[arg-type]

    def test_controller_snapshot_mapping_closes_every_outcome(self) -> None:
        cases = (
            (
                MemoryProviderDatabaseMode.READ,
                MemoryProviderDatabaseSessionMode.READ,
                SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                False,
            ),
            (
                MemoryProviderDatabaseMode.WRITE,
                MemoryProviderDatabaseSessionMode.WRITE,
                SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                False,
            ),
            (
                MemoryProviderDatabaseMode.MAINTENANCE,
                MemoryProviderDatabaseSessionMode.MAINTENANCE,
                SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                False,
            ),
            (
                MemoryProviderDatabaseMode.WRITE,
                MemoryProviderDatabaseSessionMode.WRITE,
                SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                False,
            ),
            (
                MemoryProviderDatabaseMode.WRITE,
                MemoryProviderDatabaseSessionMode.WRITE,
                SQLiteMemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                True,
            ),
        )
        for (
            controller_mode,
            application_mode,
            controller_outcome,
            application_outcome,
            outcome_unknown,
        ) in cases:
            with self.subTest(outcome=controller_outcome):
                mapped = database_commands._operation_snapshot_from_controller(
                    SQLiteMemoryProviderDatabaseControllerSnapshot(
                        sessions=(
                            SQLiteMemoryProviderDatabaseSessionSnapshot(
                                ordinal=1,
                                mode=controller_mode,
                                outcome=controller_outcome,
                            ),
                        ),
                        revoked=True,
                    )
                )
                self.assertIs(type(mapped), MemoryProviderDatabaseOperationSnapshot)
                self.assertIs(
                    mapped.sessions[0].mode,
                    application_mode,
                )
                self.assertIs(
                    mapped.sessions[0].outcome,
                    application_outcome,
                )
                self.assertIs(mapped.outcome_unknown, outcome_unknown)
                self.assertNotEqual(
                    type(mapped.sessions[0].outcome),
                    type(controller_outcome),
                )

        malformed = SQLiteMemoryProviderDatabaseControllerSnapshot(
            sessions=(
                SQLiteMemoryProviderDatabaseSessionSnapshot(
                    ordinal=2,
                    mode=MemoryProviderDatabaseMode.WRITE,
                    outcome=SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                ),
            ),
            revoked=True,
        )
        self._assert_facet_unavailable(
            lambda: database_commands._operation_snapshot_from_controller(malformed)
        )
        valid_controller_snapshot = SQLiteMemoryProviderDatabaseControllerSnapshot(
            sessions=(
                SQLiteMemoryProviderDatabaseSessionSnapshot(
                    ordinal=1,
                    mode=MemoryProviderDatabaseMode.WRITE,
                    outcome=SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                ),
            ),
            revoked=True,
        )
        with patch.object(
            SQLiteMemoryProviderDatabaseControllerSnapshot,
            "outcome_unknown",
            new_callable=PropertyMock,
            return_value=True,
        ):
            self._assert_facet_unavailable(
                lambda: database_commands._operation_snapshot_from_controller(
                    valid_controller_snapshot
                )
            )

    def test_snapshot_mapping_failure_is_sanitized_and_revokes_every_lifetime(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("snapshot_mapping_failure")
            operation = _open_memory_provider_database(fixture.prepare(fixture.mount(), provider))
            operation.__enter__()
            context = operation.provider_context
            controller = operation._controller
            scope = operation._runtime_scope
            self.assertIsNotNone(controller)
            self.assertIsNotNone(scope)
            original_mapper = database_commands._operation_snapshot_from_controller

            def reject_snapshot(_snapshot: object) -> object:
                return original_mapper(object())  # type: ignore[arg-type]

            with patch.object(
                database_commands,
                "_operation_snapshot_from_controller",
                side_effect=reject_snapshot,
            ):
                self._assert_facet_unavailable(operation.freeze_and_revoke)

            self.assertIsNone(operation.snapshot)
            assert controller is not None
            assert scope is not None
            self.assertFalse(scope.active)
            self._assert_provider_unavailable(
                lambda: context.with_transaction(lambda _database: None)
            )
            self._assert_provider_unavailable(
                lambda: controller.with_transaction(lambda _database: None)
            )

    def test_two_plugins_are_resolved_to_distinct_own_databases(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            first = fixture.add_provider("one")
            second = fixture.add_provider("two")
            mounted = fixture.mount()
            first_prepared = fixture.prepare(mounted, first)
            second_prepared = fixture.prepare(mounted, second)

            for prepared, value in (
                (first_prepared, "one"),
                (second_prepared, "two"),
            ):
                with _open_memory_provider_database(prepared) as operation:
                    context = operation.provider_context
                    context.with_transaction(
                        lambda database, selected=value: database.execute(
                            "INSERT INTO memory_items(item_key, item_value) VALUES (?, ?)",
                            ("same-key", selected),
                        )
                    )

            observed = []
            for prepared in (first_prepared, second_prepared):
                with _open_memory_provider_database(prepared) as operation:
                    observed.append(
                        operation.provider_context.with_transaction(
                            lambda database: database.fetch_one(
                                "SELECT item_value FROM memory_items WHERE item_key = ?",
                                ("same-key",),
                            )
                        )
                    )
            self.assertEqual(observed, [("one",), ("two",)])
            self.assertNotEqual(
                first_prepared.binding.provider_plugin_id,
                second_prepared.binding.provider_plugin_id,
            )

    def test_disable_and_artifact_drift_fail_closed_without_deleting_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("disabled")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            database_file = plugin_database_path(
                fixture.app_home,
                plugin_id=provider.plugin_id,
            )
            self.assertTrue(database_file.is_file())

            disable_plugin(
                home=fixture.app_home,
                plugin_id=provider.plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self._assert_facet_unavailable(
                lambda: _open_memory_provider_database(prepared).__enter__()
            )
            self.assertTrue(database_file.is_file())

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("drifted")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            staged = verify_plugin_runtime_artifact_stage(
                app_home=fixture.app_home,
                plugin_id=provider.plugin_id,
                runtime_artifact_revision=prepared.binding.runtime_artifact_revision,
            )
            staged.root_path.chmod(0o700)
            staged_runtime = staged.root_path / "runtime.py"
            staged_runtime.chmod(0o600)
            staged_runtime.write_text("DRIFTED = True\n", encoding="utf-8")

            self._assert_facet_unavailable(
                lambda: _open_memory_provider_database(prepared).__enter__()
            )

    def test_exact_sidecar_and_current_runtime_scope_are_revalidated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("sidecar")
            mounted = fixture.mount()
            loading_without_sidecars = replace(
                mounted.loading_result,
                provider_contract_sidecars=(),
            )
            forged_mount = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=loading_without_sidecars,
                source_roots=fixture.source_roots,
            )

            self._assert_facet_unavailable(lambda: fixture.prepare(forged_mount, provider))

            prepared = fixture.prepare(mounted, provider)
            with _open_memory_provider_database(prepared) as operation:
                retained = operation.provider_context
                asyncio.run(mounted.stop())
                self._assert_provider_unavailable(
                    lambda: retained.with_transaction(lambda _database: None)
                )
            self._assert_facet_unavailable(
                lambda: _open_memory_provider_database(prepared).__enter__()
            )

    def test_registry_and_selected_loaded_result_must_be_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("runtime_identity")
            mounted = fixture.mount()
            loading = mounted.loading_result
            descriptors = loading.active_capabilities.descriptors()
            unsealed_registry = ActiveCapabilityRegistry.from_descriptors(
                active_plugins=tuple(
                    ActivePluginDescriptor(plugin_id)
                    for plugin_id in sorted(
                        {descriptor.provider_plugin_id for descriptor in descriptors}
                    )
                ),
                providers=descriptors,
            )
            self.assertFalse(unsealed_registry.sealed)
            unsealed_mount = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=replace(
                    loading,
                    active_capabilities=unsealed_registry,
                ),
                source_roots=fixture.source_roots,
            )
            self._assert_facet_unavailable(lambda: fixture.prepare(unsealed_mount, provider))

            missing_selected_result_mount = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=replace(
                    loading,
                    plugin_results=tuple(
                        result
                        for result in loading.plugin_results
                        if result.plugin_id != provider.plugin_id
                    ),
                ),
                source_roots=fixture.source_roots,
            )
            self._assert_facet_unavailable(
                lambda: fixture.prepare(missing_selected_result_mount, provider)
            )

            forged_selected_result_mount = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=replace(
                    loading,
                    plugin_results=tuple(
                        replace(result, state=PluginRuntimeLoadState.FAILED_IMPORT)
                        if result.plugin_id == provider.plugin_id
                        else result
                        for result in loading.plugin_results
                    ),
                ),
                source_roots=fixture.source_roots,
            )
            self._assert_facet_unavailable(
                lambda: fixture.prepare(forged_selected_result_mount, provider)
            )

            unrelated_failure_mount = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=replace(
                    loading,
                    plugin_results=(
                        *loading.plugin_results,
                        PluginRuntimeLoadResult(
                            plugin_id="ai.branespace.fixture.unrelated",
                            state=PluginRuntimeLoadState.FAILED_IMPORT,
                            detail="unrelated runtime failed",
                        ),
                    ),
                ),
                source_roots=fixture.source_roots,
            )
            prepared = fixture.prepare(unrelated_failure_mount, provider)
            self.assertEqual(prepared.binding.provider_plugin_id, provider.plugin_id)

    def test_current_contract_package_is_revalidated_before_open_and_transaction(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("steward_open")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)

            _drift_memory_contract_package(fixture)

            self._assert_facet_unavailable(
                lambda: _open_memory_provider_database(prepared).__enter__()
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("steward_transaction")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            callback_called = False

            with _open_memory_provider_database(prepared) as operation:
                context = operation.provider_context
                _drift_memory_contract_package(fixture)

                def transaction(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                self._assert_provider_unavailable(lambda: context.with_transaction(transaction))
            self.assertFalse(callback_called)

    def test_missing_or_conflicting_contract_steward_source_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("missing_steward")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)

            (fixture.plugin_root / "core-memory" / "plugin.json").unlink()

            self._assert_facet_unavailable(
                lambda: _open_memory_provider_database(prepared).__enter__()
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("conflicting_steward")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            steward_manifest = fixture.plugin_root / "core-memory" / "plugin.json"
            conflicting_dir = fixture.plugin_root / "core-memory-conflict"
            conflicting_dir.mkdir()
            (conflicting_dir / "plugin.json").write_bytes(steward_manifest.read_bytes())

            self._assert_facet_unavailable(
                lambda: _open_memory_provider_database(prepared).__enter__()
            )

    def test_failure_async_and_control_flow_revoke_provider_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("failures")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)

            with _open_memory_provider_database(prepared) as operation:
                failed_context = operation.provider_context

                def fail(_database: Any) -> None:
                    raise RuntimeError(f"PRIVATE {tmpdir} SELECT secret")

                self._assert_provider_unavailable(lambda: failed_context.with_transaction(fail))
                self._assert_provider_unavailable(
                    lambda: failed_context.with_transaction(lambda _database: None)
                )

            with _open_memory_provider_database(prepared) as operation:
                async_context = operation.provider_context

                async def async_work(_database: Any) -> None:
                    return None

                self._assert_provider_unavailable(
                    lambda: async_context.with_transaction(async_work)
                )

            with (
                self.assertRaises(SystemExit),
                _open_memory_provider_database(prepared) as operation,
            ):
                control_flow_context = operation.provider_context

                def stop(_database: Any) -> None:
                    raise SystemExit(17)

                control_flow_context.with_transaction(stop)
            self._assert_provider_unavailable(
                lambda: control_flow_context.with_transaction(lambda _database: None)
            )

    def test_host_can_interrupt_an_in_flight_callback_without_provider_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("interrupt")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            callback_started = threading.Event()
            callback_release = threading.Event()
            operation_ready = threading.Event()
            shared: dict[str, Any] = {}

            def run_provider() -> None:
                operation = _open_memory_provider_database(prepared)
                shared["operation"] = operation
                try:
                    with operation:
                        context = operation.provider_context
                        shared["context"] = context
                        operation_ready.set()

                        def blocked(database: Any) -> None:
                            callback_started.set()
                            callback_release.wait(5)
                            database.execute(
                                "INSERT INTO memory_items(item_key, item_value) VALUES (?, ?)",
                                ("interrupted", "must-not-commit"),
                            )

                        context.with_transaction(blocked)
                except BaseException as exc:
                    shared["error"] = exc

            worker = threading.Thread(target=run_provider)
            worker.start()
            self.assertTrue(operation_ready.wait(5))
            self.assertTrue(callback_started.wait(5))
            operation = shared["operation"]
            context = shared["context"]
            self.assertFalse(hasattr(context, "interrupt_and_revoke"))

            snapshot = operation.interrupt_and_revoke()
            callback_release.set()
            worker.join(5)

            self.assertFalse(worker.is_alive())
            self.assertIsNotNone(snapshot)
            assert snapshot is not None
            self.assertTrue(snapshot.revoked)
            self.assertTrue(snapshot.outcome_unknown)
            self.assertIsInstance(shared.get("error"), MemoryProviderDatabaseUnavailable)
            self._assert_provider_unavailable(
                lambda: context.with_transaction(lambda _database: None)
            )

    def _assert_provider_unavailable(self, work: Any) -> None:
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
            work()
        self.assertEqual(
            str(raised.exception),
            MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
        )
        self.assertIsNone(raised.exception.__cause__)
        self.assertIsNone(raised.exception.__context__)

    def _assert_facet_unavailable(self, work: Any) -> None:
        with self.assertRaises(MemoryProviderDatabaseFacetUnavailable) as raised:
            work()
        self.assertEqual(
            str(raised.exception),
            MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON,
        )
        self.assertIsNone(raised.exception.__cause__)
        self.assertIsNone(raised.exception.__context__)


def _provider_manifest(*, plugin_id: str) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {
            "provides": [
                {
                    "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": (MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID),
                            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
                            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
                        }
                    ],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": ["migrations/001_memory.sql"],
        "runtime_artifacts": ["runtime.py"],
        "settings_schema": {},
    }


def _drift_memory_contract_package(fixture: MemoryDatabaseFacetFixture) -> None:
    manifest_path = fixture.plugin_root / "core-memory" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["capabilities"]["contracts"][0]["semantic_profile"]["document"] += (
        "\nUnaccepted test drift."
    )
    _write_json(manifest_path, manifest)


def _runtime_source(*, provider_id: str, marker_path: Path) -> str:
    return f"""
from pathlib import Path

MARKER = Path({str(marker_path)!r})

def handle(_request, _provider_context):
    MARKER.write_text("called", encoding="utf-8")
    raise AssertionError("Task 7 must not invoke the provider handler")

def register(context):
    context.provide_capability(
        provider_id={provider_id!r},
        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle,
    )
    context.declare_provider_contract(
        provider_id={provider_id!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
""".strip()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
