from __future__ import annotations

import inspect
import tempfile
from dataclasses import fields, replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_databases.database_facets as database_facets
from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.operation_databases.database_facets import (
    _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryOperationDatabaseFacetUnavailable,
    _prepare_memory_observe_database_facet,
    _prepare_memory_recall_database_facet,
    _PreparedMemoryOperationDatabaseFacet,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseContext,
    MemoryProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_database import (
    _MIGRATION_SQL,
    _build_database_fixture,
    _observe_participant,
)

from .memory_operation_database_facet_support import (
    _assert_bridge_unavailable,
    _caller_manifest_path,
    _migration_path,
    _mount,
    _open_selected_facet,
    _prepare_observe_facet,
)


class _MemoryOperationDatabaseFacetTransactionCases:
    def test_caller_drift_before_transaction_revokes_without_running_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_selected_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            callback_called = False

            with operation:
                context = operation.provider_context
                self.assertEqual(
                    operation.participant.binding.digest,
                    operation._prepared._participant.binding.digest,
                )
                _caller_manifest_path(fixture).write_text("{}\n", encoding="utf-8")

                def work(_database) -> None:
                    nonlocal callback_called
                    callback_called = True

                _assert_bridge_unavailable(
                    self,
                    lambda: context.with_transaction(work),
                )
                self.assertIsNotNone(operation.snapshot)

            self.assertFalse(callback_called)
            _assert_bridge_unavailable(
                self,
                lambda: context.with_transaction(lambda _database: None),
            )
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_transaction_revalidation_base_exception_revokes_and_reraises(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_selected_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            callback_called = False
            operation.__enter__()
            context = operation.provider_context

            def work(_database) -> None:
                nonlocal callback_called
                callback_called = True

            with (
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_observe_participant",
                    side_effect=SystemExit(17),
                ),
                self.assertRaises(SystemExit) as raised,
            ):
                context.with_transaction(work)

            self.assertEqual(raised.exception.code, 17)
            self.assertFalse(callback_called)
            self.assertIsNotNone(operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_task_7_transaction_exception_is_translated_to_fixed_bridge_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_selected_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context
            private_detail = f"PRIVATE {tmpdir} SELECT secret"

            with (
                patch.object(
                    MemoryProviderDatabaseContext,
                    "with_transaction",
                    side_effect=RuntimeError(private_detail),
                ),
                self.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised,
            ):
                context.with_transaction(lambda _database: None)

            self.assertEqual(
                str(raised.exception),
                _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
            )
            self.assertNotIn(private_detail, str(raised.exception))
            self.assertNotIn(tmpdir, repr(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__suppress_context__)
            self.assertIsNotNone(operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_task_7_transaction_base_exception_revokes_and_reraises(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_selected_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context

            with (
                patch.object(
                    MemoryProviderDatabaseContext,
                    "with_transaction",
                    side_effect=SystemExit(23),
                ),
                self.assertRaises(SystemExit) as raised,
            ):
                context.with_transaction(lambda _database: None)

            self.assertEqual(raised.exception.code, 23)
            self.assertIsNotNone(operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_revalidation_failure_is_fixed_sanitized_and_has_no_exposed_cause(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            prepared = _prepare_observe_facet(
                fixture,
                _mount(fixture),
                _observe_participant(fixture),
            )
            private_detail = f"PRIVATE {tmpdir} SELECT secret"
            operation = _open_selected_facet(prepared)

            with (
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_observe_participant",
                    side_effect=RuntimeError(private_detail),
                ),
                self.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised,
            ):
                operation.__enter__()

            self.assertEqual(
                str(raised.exception),
                _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
            )
            self.assertNotIn(private_detail, str(raised.exception))
            self.assertNotIn(tmpdir, repr(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__suppress_context__)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_interrupt_and_freeze_preserve_snapshot_and_revoke_the_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_selected_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context
            participant = operation.participant

            snapshot = operation.interrupt_and_revoke()

            self.assertIs(type(snapshot), MemoryProviderDatabaseOperationSnapshot)
            self.assertIs(operation.snapshot, snapshot)
            self.assertIs(operation.freeze_and_revoke(), snapshot)
            self.assertIs(operation.interrupt_and_revoke(), snapshot)
            self.assertIsNotNone(participant)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            _assert_bridge_unavailable(
                self,
                lambda: context.with_transaction(lambda _database: None),
            )
            _assert_bridge_unavailable(self, operation.__enter__)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_wrapper_rejects_a_non_exact_task_7_operation_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_selected_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context

            with patch.object(
                MemoryProviderDatabaseOperation,
                "freeze_and_revoke",
                return_value=object(),
            ):
                _assert_bridge_unavailable(self, operation.freeze_and_revoke)

            _assert_bridge_unavailable(self, lambda: operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            _assert_bridge_unavailable(
                self,
                lambda: context.with_transaction(lambda _database: None),
            )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_wrapper_rejects_none_from_each_entered_task_7_close_path(self) -> None:
        for close_method_name in ("freeze_and_revoke", "interrupt_and_revoke"):
            with (
                self.subTest(close_method=close_method_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_database_fixture(Path(tmpdir))
                operation = _open_selected_facet(
                    _prepare_observe_facet(
                        fixture,
                        _mount(fixture),
                        _observe_participant(fixture),
                    )
                )
                operation.__enter__()
                context = operation.provider_context

                with patch.object(
                    MemoryProviderDatabaseOperation,
                    close_method_name,
                    return_value=None,
                ):
                    _assert_bridge_unavailable(
                        self,
                        getattr(operation, close_method_name),
                    )

                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.snapshot,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.provider_context,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.participant,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda context=context: context.with_transaction(lambda _database: None),
                )
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_each_task_7_close_exception_is_fixed_sanitized_and_has_no_cause(
        self,
    ) -> None:
        for close_method_name in ("freeze_and_revoke", "interrupt_and_revoke"):
            with (
                self.subTest(close_method=close_method_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_database_fixture(Path(tmpdir))
                operation = _open_selected_facet(
                    _prepare_observe_facet(
                        fixture,
                        _mount(fixture),
                        _observe_participant(fixture),
                    )
                )
                operation.__enter__()
                context = operation.provider_context
                private_detail = f"PRIVATE CLOSE {tmpdir} SELECT secret"

                with (
                    patch.object(
                        MemoryProviderDatabaseOperation,
                        close_method_name,
                        side_effect=RuntimeError(private_detail),
                    ),
                    self.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised,
                ):
                    getattr(operation, close_method_name)()

                self.assertEqual(
                    str(raised.exception),
                    _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
                )
                self.assertNotIn(private_detail, str(raised.exception))
                self.assertNotIn(tmpdir, repr(raised.exception))
                self.assertIsNone(raised.exception.__cause__)
                self.assertTrue(raised.exception.__suppress_context__)
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.snapshot,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.provider_context,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.participant,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda context=context: context.with_transaction(lambda _database: None),
                )
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_each_task_7_close_base_exception_revokes_and_reraises(self) -> None:
        for close_method_name in ("freeze_and_revoke", "interrupt_and_revoke"):
            with (
                self.subTest(close_method=close_method_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_database_fixture(Path(tmpdir))
                operation = _open_selected_facet(
                    _prepare_observe_facet(
                        fixture,
                        _mount(fixture),
                        _observe_participant(fixture),
                    )
                )
                operation.__enter__()
                context = operation.provider_context

                with (
                    patch.object(
                        MemoryProviderDatabaseOperation,
                        close_method_name,
                        side_effect=SystemExit(41),
                    ),
                    self.assertRaises(SystemExit) as raised,
                ):
                    getattr(operation, close_method_name)()

                self.assertEqual(raised.exception.code, 41)
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.snapshot,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.provider_context,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.participant,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda context=context: context.with_transaction(lambda _database: None),
                )
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_open_rejects_lifecycle_and_artifact_drift_and_ignores_undeclared_sql(self) -> None:
        for drift_name in ("lifecycle", "artifact", "migration"):
            with self.subTest(drift=drift_name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_database_fixture(Path(tmpdir))
                mounted = _mount(fixture)
                prepared = _prepare_observe_facet(
                    fixture,
                    mounted,
                    _observe_participant(fixture),
                )
                if drift_name == "lifecycle":
                    disable_plugin(
                        home=fixture.app_home,
                        plugin_id=prepared._participant.provider.provider_plugin_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                elif drift_name == "artifact":
                    staged = verify_plugin_runtime_artifact_stage(
                        app_home=fixture.app_home,
                        plugin_id=prepared._participant.provider.provider_plugin_id,
                        runtime_artifact_revision=(
                            prepared._participant.provider_activation.runtime_artifact_revision
                        ),
                    )
                    staged.root_path.chmod(0o700)
                    staged_runtime = staged.root_path / "runtime.py"
                    staged_runtime.chmod(0o600)
                    staged_runtime.write_text("DRIFTED = True\n", encoding="utf-8")
                else:
                    migration = _migration_path(fixture, provider_number=1)
                    migration.parent.mkdir()
                    migration.write_text(
                        _MIGRATION_SQL
                        + "\nCREATE INDEX drift_probe ON bridge_probe(probe_value);\n",
                        encoding="utf-8",
                    )

                operation = _open_selected_facet(prepared)
                if drift_name == "migration":
                    with operation:
                        self.assertEqual(prepared._provider_database.binding.migrations, ())
                        self.assertIsNone(
                            operation.provider_context.with_transaction(
                                lambda view: view.snapshot().generation
                            )
                        )
                else:
                    _assert_bridge_unavailable(self, operation.__enter__)
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_database_identity_is_a_one_way_child_of_the_memory_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            selection = plan_fixtures._observe_selection(
                fixture,
                provider_number=1,
                ordinal=3,
            )
            first_participant = plan_fixtures._prepare_observe_participant(
                fixture,
                selection,
            )
            first = _prepare_observe_facet(fixture, mounted, first_participant)
            changed_participant = plan_fixtures._prepare_observe_participant(
                fixture,
                replace(selection, participant_ordinal=4),
            )
            changed = _prepare_observe_facet(fixture, mounted, changed_participant)

            self.assertNotEqual(
                first_participant.binding.digest, changed_participant.binding.digest
            )
            self.assertEqual(
                first._provider_database.binding.operation_binding_digest,
                first_participant.binding.digest,
            )
            self.assertEqual(
                changed._provider_database.binding.operation_binding_digest,
                changed_participant.binding.digest,
            )
            self.assertNotEqual(
                first._provider_database.binding.seal_digest,
                changed._provider_database.binding.seal_digest,
            )

            migration = _migration_path(fixture, provider_number=1)
            migration.parent.mkdir()
            migration.write_text(
                _MIGRATION_SQL + "\nCREATE INDEX one_way_probe ON bridge_probe(probe_value);\n",
                encoding="utf-8",
            )
            migration_changed = _prepare_observe_facet(
                fixture,
                mounted,
                first_participant,
            )

            self.assertEqual(migration_changed._participant.binding, first_participant.binding)
            self.assertEqual(
                migration_changed._participant.authority_scope,
                first_participant.authority_scope,
            )
            self.assertEqual(
                migration_changed._provider_database.binding.operation_binding_digest,
                first_participant.binding.digest,
            )
            self.assertEqual(migration_changed._provider_database.binding.migrations, ())
            self.assertEqual(
                migration_changed._provider_database.binding.seal_digest,
                first._provider_database.binding.seal_digest,
            )
            for participant, facet in ((first_participant, first), (changed_participant, changed)):
                memory_evidence = repr(participant.binding.payload) + repr(
                    participant.authority_scope.payload
                )
                self.assertNotIn(facet._provider_database.binding.seal_digest, memory_evidence)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_bridge_surface_is_private_and_has_no_raw_database_or_routing_overrides(
        self,
    ) -> None:
        self.assertEqual(database_facets.__all__, ())
        expected_parameters = (
            "home",
            "plugin_source_roots",
            "mounted_runtime",
            "participant",
            "input_owner",
        )
        for function in (
            _prepare_memory_observe_database_facet,
            _prepare_memory_recall_database_facet,
        ):
            self.assertEqual(tuple(inspect.signature(function).parameters), expected_parameters)
        self.assertEqual(
            tuple(item.name for item in fields(_PreparedMemoryOperationDatabaseFacet)),
            (
                "_participant",
                "_provider_database",
                "_app_home",
                "_plugin_source_roots",
                "_mounted_runtime",
                "_input_owner",
            ),
        )
        public_fields = {
            item.name
            for item in fields(_PreparedMemoryOperationDatabaseFacet)
            if not item.name.startswith("_")
        }
        self.assertEqual(public_fields, set())
        forbidden = {
            "binding_digest",
            "capability_name",
            "connection",
            "context",
            "database_path",
            "facet_id",
            "handler",
            "mode",
            "mount",
            "path",
            "provider_id",
            "raw_connection",
            "scope",
        }
        for function in (
            _prepare_memory_observe_database_facet,
            _prepare_memory_recall_database_facet,
        ):
            self.assertEqual(set(inspect.signature(function).parameters) & forbidden, set())

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            prepared = _prepare_observe_facet(
                fixture,
                _mount(fixture),
                _observe_participant(fixture),
            )
            representation = repr(prepared)
            self.assertEqual(representation, "<prepared Memory operation database facet>")
            self.assertNotIn(tmpdir, representation)
            self.assertNotIn(prepared._participant.provider.provider_id, representation)

            def inspect_view(view):
                for name in ("execute", "fetch_one", "fetch_all", "connection", "path"):
                    with self.subTest(name=name), self.assertRaises(AttributeError):
                        getattr(view, name)
                return view.snapshot().generation

            with _open_selected_facet(prepared) as operation:
                self.assertIsNone(operation.provider_context.with_transaction(inspect_view))
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)
