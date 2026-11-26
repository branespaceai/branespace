from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import fields, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    mount_plugin_runtime,
)
from branespace.app.services.memory.provider_databases import commands as database_commands
from branespace.app.services.memory.provider_databases import queries as database_queries
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseContext,
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.app.services.memory.provider_databases.queries import (
    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON,
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_provider_database,
    _revalidate_prepared_memory_provider_database,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMode,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.integration.relevance.storage.fixture import (
    IsolatedOracleVectorFixture,
    MySQLVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.memory.providers.provider_database import (
    OPERATION_BINDING_DIGEST,
    MemoryDatabaseFacetFixture,
    _drift_memory_contract_package,
    selected_corpus_binding,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class MemoryProviderDatabaseFacetTests(unittest.TestCase):
    def test_controller_entry_constructs_an_inert_handle_without_currentness_reads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("single_entry")
            prepared = fixture.prepare(fixture.mount(), provider)
            with (
                patch.object(
                    database_commands,
                    "_revalidate_prepared_memory_provider_database",
                    wraps=database_commands._revalidate_prepared_memory_provider_database,
                ) as revalidate,
                _open_memory_provider_database(
                    prepared, corpus_binding=selected_corpus_binding(prepared)
                ),
            ):
                revalidate.assert_not_called()

    def test_source_only_contract_steward_admits_selected_corpus(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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
            private = fixture.app_home / "data" / "plugins" / provider.plugin_id / "plugin.sqlite3"
            self.assertFalse(private.exists())
            with _open_memory_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
                result = operation.provider_context.with_transaction(
                    lambda database: database.reserve()
                )
            self.assertEqual(result.disposition, "reserved")
            self.assertFalse(private.exists())

    def test_mount_home_and_source_roots_cannot_be_substituted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("first")
            mounted = fixture.mount()

            prepared = fixture.prepare(mounted, provider)

            self.assertFalse(provider.marker_path.exists())
            self.assertEqual(prepared.binding.provider_plugin_id, provider.plugin_id)
            self.assertEqual(prepared.binding.provider_id, provider.provider_id)
            self.assertEqual(prepared.binding.mode, MemoryProviderDatabaseMode.WRITE)
            self.assertEqual(
                tuple(item.migration_path for item in prepared.binding.migrations),
                (),
            )
            self.assertEqual(prepared.binding.operation_binding_digest, OPERATION_BINDING_DIGEST)
            self.assertNotIn(tmpdir, repr(prepared))

            with _open_memory_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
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
                    context.with_transaction(lambda database: database.reserve().disposition),
                    "reserved",
                )
                self.assertEqual(
                    context.with_transaction(lambda database: database.observation().disposition),
                    "reserved",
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
                ("ordinal", "mode", "outcome", "cleanup_confirmed"),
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

    def test_selected_controller_snapshot_validates_every_outcome(self):
        for mode, outcome in (
            (
                MemoryProviderDatabaseSessionMode.READ,
                MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
            ),
            (
                MemoryProviderDatabaseSessionMode.WRITE,
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
            ),
            (
                MemoryProviderDatabaseSessionMode.MAINTENANCE,
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
            ),
            (
                MemoryProviderDatabaseSessionMode.WRITE,
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
            ),
            (
                MemoryProviderDatabaseSessionMode.WRITE,
                MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
            ),
        ):
            unknown = outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
            snapshot = MemoryProviderDatabaseOperationSnapshot(
                (MemoryProviderDatabaseSessionSnapshot(1, mode, outcome),),
                True,
                unknown,
            )
            with self.subTest(mode=mode, outcome=outcome):
                self.assertIs(
                    database_commands._operation_snapshot_from_controller(snapshot), snapshot
                )
                for field, bad in (
                    ("revoked", False),
                    ("outcome_unknown", not unknown),
                    ("sessions", (object(),)),
                ):
                    malformed = replace(snapshot)
                    object.__setattr__(malformed, field, bad)
                    self._assert_facet_unavailable(
                        lambda value=malformed: (
                            database_commands._operation_snapshot_from_controller(value)
                        )
                    )
        self._assert_facet_unavailable(
            lambda: database_commands._operation_snapshot_from_controller(object())
        )

    def test_snapshot_mapping_failure_is_sanitized_and_revokes_every_lifetime(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("snapshot_mapping_failure")
            operation = _open_memory_provider_database(
                fixture.prepare(fixture.mount(), provider),
                corpus_binding=selected_corpus_binding(fixture.prepare(fixture.mount(), provider)),
            )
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

    def test_two_plugins_have_isolated_receipts_in_one_selected_database(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            providers = (fixture.add_provider("one"), fixture.add_provider("two"))
            mounted = fixture.mount()
            prepared = tuple(fixture.prepare(mounted, provider) for provider in providers)
            for index, selected in enumerate(prepared):
                with _open_memory_provider_database(
                    selected, corpus_binding=selected_corpus_binding(selected)
                ) as operation:
                    operation.provider_context.with_transaction(lambda database: database.reserve())
                    if index == 0:
                        operation.provider_context.with_transaction(
                            lambda database: database.decline()
                        )
            observed = []
            for selected in prepared:
                with _open_memory_provider_database(
                    selected, corpus_binding=selected_corpus_binding(selected)
                ) as operation:
                    observed.append(
                        operation.provider_context.with_transaction(
                            lambda database: database.observation().disposition
                        )
                    )
            self.assertEqual(observed, ["declined", "reserved"])
            self.assertNotEqual(
                prepared[0].binding.provider_plugin_id, prepared[1].binding.provider_plugin_id
            )

    def test_disable_and_artifact_drift_fail_closed_without_deleting_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("disabled")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            database_file = database_path(fixture.app_home)
            self.assertTrue(database_file.is_file())

            disable_plugin(
                home=fixture.app_home,
                plugin_id=provider.plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self._assert_first_use_unavailable(prepared)
            self.assertTrue(database_file.is_file())

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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

            self._assert_first_use_unavailable(prepared)

    def test_exact_sidecar_and_current_runtime_scope_are_revalidated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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
            with _open_memory_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
                retained = operation.provider_context
                asyncio.run(mounted.stop())
                self._assert_provider_unavailable(
                    lambda: retained.with_transaction(lambda _database: None)
                )
            self._assert_facet_unavailable(
                lambda: _open_memory_provider_database(
                    prepared, corpus_binding=selected_corpus_binding(prepared)
                ).__enter__()
            )

    def test_registry_and_selected_loaded_result_must_be_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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

    def test_current_contract_package_is_revalidated_before_each_transaction(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("steward_open")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)

            _drift_memory_contract_package(fixture)

            self._assert_first_use_unavailable(prepared)

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("steward_transaction")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            callback_called = False

            with _open_memory_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
                context = operation.provider_context
                _drift_memory_contract_package(fixture)

                def transaction(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                self._assert_provider_unavailable(lambda: context.with_transaction(transaction))
            self.assertFalse(callback_called)

    def test_missing_or_conflicting_contract_steward_source_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("missing_steward")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)

            (fixture.plugin_root / "core-memory" / "plugin.json").unlink()

            self._assert_first_use_unavailable(prepared)

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("conflicting_steward")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            steward_manifest = fixture.plugin_root / "core-memory" / "plugin.json"
            conflicting_dir = fixture.plugin_root / "core-memory-conflict"
            conflicting_dir.mkdir()
            (conflicting_dir / "plugin.json").write_bytes(steward_manifest.read_bytes())

            self._assert_first_use_unavailable(prepared)

    def test_failure_async_and_control_flow_revoke_provider_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("failures")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)

            with _open_memory_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
                failed_context = operation.provider_context

                def fail(_database: Any) -> None:
                    raise RuntimeError(f"PRIVATE {tmpdir} SELECT secret")

                self._assert_provider_unavailable(lambda: failed_context.with_transaction(fail))
                self._assert_provider_unavailable(
                    lambda: failed_context.with_transaction(lambda _database: None)
                )

            with _open_memory_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
                async_context = operation.provider_context

                async def async_work(_database: Any) -> None:
                    return None

                self._assert_provider_unavailable(
                    lambda: async_context.with_transaction(async_work)
                )

            with (
                self.assertRaises(SystemExit),
                _open_memory_provider_database(
                    prepared, corpus_binding=selected_corpus_binding(prepared)
                ) as operation,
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
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("interrupt")
            mounted = fixture.mount()
            prepared = fixture.prepare(mounted, provider)
            callback_started = threading.Event()
            callback_release = threading.Event()
            operation_ready = threading.Event()
            shared: dict[str, Any] = {}

            def run_provider() -> None:
                operation = _open_memory_provider_database(
                    prepared, corpus_binding=selected_corpus_binding(prepared)
                )
                shared["operation"] = operation
                try:
                    with operation:
                        context = operation.provider_context
                        shared["context"] = context
                        operation_ready.set()

                        def blocked(database: Any) -> None:
                            callback_started.set()
                            callback_release.wait(5)
                            database.reserve()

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
            self.assertIsInstance(shared.get("error"), MemoryCorpusUnavailable)
            self._assert_provider_unavailable(
                lambda: context.with_transaction(lambda _database: None)
            )

    def _assert_first_use_unavailable(self, prepared):
        with _open_memory_provider_database(
            prepared, corpus_binding=selected_corpus_binding(prepared)
        ) as operation:
            self._assert_provider_unavailable(
                lambda: operation.provider_context.with_transaction(
                    lambda _: self.fail("Unavailable provider reached its first corpus callback")
                )
            )

    def _assert_provider_unavailable(self, work: Any) -> None:
        with self.assertRaises(MemoryCorpusUnavailable) as raised:
            work()
        self.assertEqual(
            str(raised.exception),
            "Memory corpus operation is unavailable.",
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


class SelectedMemoryCallbackContract:
    """Unchanged public callbacks over the caller's actual selected database."""

    def callback_fixture(self):
        fixture = self.enterContext(
            MemoryDatabaseFacetFixture(self.home, storage_provider=self.provider)
        )
        provider = fixture.add_provider("selected_callbacks")
        mounted = fixture.mount()
        prepared = fixture.prepare(mounted, provider)
        return fixture, provider, mounted, prepared, selected_corpus_binding(prepared)

    def test_transactions_compose_and_retained_public_views_are_revoked(self):
        _, _, _, prepared, binding = self.callback_fixture()
        captured = []
        with _open_memory_provider_database(prepared, corpus_binding=binding) as operation:
            context = operation.provider_context

            def reserve(view):
                captured.append(view)
                return view.reserve()

            self.assertEqual(context.with_transaction(reserve).disposition, "reserved")
            with self.assertRaises(MemoryCorpusUnavailable):
                captured[0].observation()
            self.assertEqual(
                context.with_transaction(lambda view: view.observation()).disposition, "reserved"
            )
        self.assertEqual(
            tuple(item.outcome for item in operation.snapshot.sessions),
            (
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
            ),
        )
        with self.assertRaises(MemoryCorpusUnavailable):
            context.with_transaction(lambda view: view.observation())

    def test_callback_failure_rolls_back_reservation_and_revokes_context(self):
        _, _, _, prepared, binding = self.callback_fixture()
        with _open_memory_provider_database(prepared, corpus_binding=binding) as operation:
            context = operation.provider_context

            def fail(view):
                view.reserve()
                raise RuntimeError("fixture callback failure")

            with self.assertRaises(MemoryCorpusUnavailable):
                context.with_transaction(fail)
            with self.assertRaises(MemoryCorpusUnavailable):
                context.with_transaction(lambda view: view.observation())
        self.assertEqual(
            operation.snapshot.sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )
        with _open_memory_provider_database(prepared, corpus_binding=binding) as reopened:
            self.assertIsNone(
                reopened.provider_context.with_transaction(lambda view: view.observation())
            )

    def test_known_commit_is_preserved_when_transport_cleanup_is_unconfirmed(self):
        _, _, _, prepared, binding = self.callback_fixture()
        acquire = type(self.provider).phase_session

        @contextmanager
        def unconfirmed_cleanup(provider, **options):
            with acquire(provider, **options) as owner:
                yield owner
            owner._session._fact_cleanup_receipt.confirmed = False

        with _open_memory_provider_database(prepared, corpus_binding=binding) as operation:
            with (
                patch.object(type(self.provider), "phase_session", unconfirmed_cleanup),
                self.assertRaises(MemoryCorpusUnavailable),
            ):
                operation.provider_context.with_transaction(lambda view: view.reserve())
            with self.assertRaises(MemoryCorpusUnavailable):
                operation.provider_context.with_transaction(lambda view: view.observation())
        self.assertIs(
            operation.snapshot.sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
        )
        self.assertFalse(operation.snapshot.sessions[0].cleanup_confirmed)
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.memory_corpus.read_receipt(
                    owner=binding.owner,
                    observation_id=binding.observation.observation_id,
                ).disposition,
                "reserved",
            )

    def test_disable_fences_warm_callbacks_and_preserves_durable_receipt(self):
        fixture, provider, _, prepared, binding = self.callback_fixture()
        with _open_memory_provider_database(prepared, corpus_binding=binding) as operation:
            context = operation.provider_context
            context.with_transaction(lambda view: view.reserve())
            context.with_transaction(lambda view: view.observation())
            disable_plugin(
                home=fixture.app_home,
                plugin_id=provider.plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=self.provider,
            )
            with self.assertRaises(MemoryCorpusUnavailable):
                context.with_transaction(lambda view: view.observation())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            receipt = session.memory_corpus.read_receipt(
                owner=binding.owner, observation_id=binding.observation.observation_id
            )
            self.assertEqual(receipt.disposition, "reserved")

    def test_runtime_stop_fences_warm_public_callback_context(self):
        _, _, mounted, prepared, binding = self.callback_fixture()
        with _open_memory_provider_database(prepared, corpus_binding=binding) as operation:
            context = operation.provider_context
            context.with_transaction(lambda view: view.reserve())
            asyncio.run(mounted.stop())
            with self.assertRaises(MemoryCorpusUnavailable):
                context.with_transaction(lambda view: view.observation())


class SQLiteMemoryCallbackTests(
    SelectedMemoryCallbackContract, SQLiteVectorFixture, unittest.TestCase
):
    pass


class PostgreSQLMemoryCallbackTests(SelectedMemoryCallbackContract, PostgreSQLVectorFixture):
    def test_callback_revocation_uses_fresh_authority_after_snapshot_work(self):
        from branespace.app.services.memory.provider_databases.corpus_controller import (
            SelectedMemoryCorpusController,
        )

        fixture, provider, mounted, prepared, binding = self.callback_fixture()
        sessions, stages = [], []

        def current():
            _revalidate_prepared_memory_provider_database(prepared)

        def current_in_session(session):
            sessions.append(session)
            _revalidate_prepared_memory_provider_database(prepared, storage_session=session)

        def work(view):
            stages.append("callback_entered")
            view.snapshot()
            stages.append("snapshot_read")
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(
                    disable_plugin,
                    home=fixture.app_home,
                    plugin_id=provider.plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=self.provider,
                ).result(timeout=5)
            stages.append("revocation_committed")
            # This is deliberately still the callback's old native snapshot.
            # It cannot prove that a separately committed revocation is absent.
            _revalidate_prepared_memory_provider_database(prepared, storage_session=sessions[0])
            stages.append("old_snapshot_still_valid")
            return "must_not_be_released"

        controller = SelectedMemoryCorpusController(
            storage_provider=mounted.loading_result._publication_metadata.storage_provider,
            owner=binding.owner,
            purpose="pin",
            generation_pin=None,
            causal_exclusion_id=binding.causal_exclusion_id,
            require_authority=current,
            require_session_authority=current_in_session,
        )
        with controller, self.assertRaises(MemoryCorpusUnavailable):
            controller.provider_context.with_transaction(work)
        self.assertEqual(
            stages,
            [
                "callback_entered",
                "snapshot_read",
                "revocation_committed",
                "old_snapshot_still_valid",
            ],
        )
        self.assertEqual(len(sessions), 1)
        self.assertEqual(
            controller.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLMemoryCallbackTests(
    SelectedMemoryCallbackContract, MySQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleMemoryCallbackTests(
    SelectedMemoryCallbackContract, IsolatedOracleVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerMemoryCallbackTests(
    SelectedMemoryCallbackContract, SQLServerVectorFixture, unittest.TestCase
):
    pass


if __name__ == "__main__":
    unittest.main()
