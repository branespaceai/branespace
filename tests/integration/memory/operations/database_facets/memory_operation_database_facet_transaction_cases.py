from __future__ import annotations

from unittest.mock import patch

import branespace.app.services.memory.operation_databases.database_facets as database_facets
from branespace.app.services.memory.operation_databases.database_facets import (
    _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryOperationDatabaseFacetUnavailable,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from tests.support.memory.operations import operation_plans as plan_fixtures

from .memory_operation_database_facet_support import (
    _assert_bridge_unavailable,
    _caller_manifest_path,
    _observe_facet,
    _open_selected_facet,
)


class _MemoryOperationDatabaseFacetTransactionCases:
    def _assert_failed_close_revoked(self, operation, context):
        _assert_bridge_unavailable(self, lambda: operation.snapshot)
        _assert_bridge_unavailable(self, lambda: operation.provider_context)
        _assert_bridge_unavailable(self, lambda: operation.participant)
        _assert_bridge_unavailable(
            self,
            lambda: context.with_transaction(lambda _database: None),
        )

    def test_caller_drift_before_transaction_revokes_without_running_work(self) -> None:
        with _observe_facet() as (fixture, prepared):
            operation = _open_selected_facet(prepared)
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

    def test_revalidation_failure_is_fixed_sanitized_and_has_no_exposed_cause(self) -> None:
        with _observe_facet() as (fixture, prepared):
            tmpdir = str(fixture.source_root.parent)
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
        with _observe_facet() as (fixture, prepared):
            operation = _open_selected_facet(prepared)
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
        with _observe_facet() as (fixture, prepared):
            operation = _open_selected_facet(prepared)
            operation.__enter__()
            context = operation.provider_context

            with patch.object(
                MemoryProviderDatabaseOperation,
                "freeze_and_revoke",
                return_value=object(),
            ):
                _assert_bridge_unavailable(self, operation.freeze_and_revoke)

            self._assert_failed_close_revoked(operation, context)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_each_task_7_close_base_exception_revokes_and_reraises(self) -> None:
        for close_method_name in ("freeze_and_revoke", "interrupt_and_revoke"):
            with (
                self.subTest(close_method=close_method_name),
                _observe_facet() as (fixture, prepared),
            ):
                operation = _open_selected_facet(prepared)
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
                self._assert_failed_close_revoked(operation, context)
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)
