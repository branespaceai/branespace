from __future__ import annotations

import asyncio
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.provider_databases import commands as database_commands
from branespace.app.services.memory.provider_databases.commands import (
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.app.services.memory.provider_databases.queries import (
    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON,
    MemoryProviderDatabaseFacetUnavailable,
    _revalidate_prepared_memory_provider_database,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.integration.relevance.storage.fixture import (
    IsolatedOracleVectorFixture,
    MySQLVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.memory.providers.provider_database import (
    MemoryDatabaseFacetFixture,
    _mounted_provider,
    selected_corpus_binding,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


def _operation(prepared):
    return _open_memory_provider_database(
        prepared, corpus_binding=selected_corpus_binding(prepared)
    )


class MemoryProviderDatabaseFacetTests(unittest.TestCase):
    def test_snapshot_mapping_failure_is_sanitized_and_revokes_every_lifetime(self) -> None:
        with _mounted_provider("snapshot_mapping_failure") as (fixture, mounted, provider):
            operation = _open_memory_provider_database(
                fixture.prepare(mounted, provider),
                corpus_binding=selected_corpus_binding(fixture.prepare(fixture.mount(), provider)),
            )
            operation.__enter__()
            try:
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
            except BaseException:
                operation.interrupt_and_revoke()
                raise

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

    def test_exact_sidecar_and_current_runtime_scope_are_revalidated(self) -> None:
        with _mounted_provider("sidecar") as (fixture, mounted, provider):
            forged_mount = fixture.remount(
                replace(mounted.loading_result, provider_contract_sidecars=())
            )

            self._assert_facet_unavailable(lambda: fixture.prepare(forged_mount, provider))

            prepared = fixture.prepare(mounted, provider)
            with _operation(prepared) as operation:
                retained = operation.provider_context
                asyncio.run(mounted.stop())
                self._assert_provider_unavailable(
                    lambda: retained.with_transaction(lambda _database: None)
                )

            with ExitStack() as cleanup:
                self._assert_facet_unavailable(lambda: cleanup.enter_context(_operation(prepared)))

    def test_host_can_interrupt_an_in_flight_callback_without_provider_control(self) -> None:
        with _mounted_provider("interrupt") as (fixture, mounted, provider):
            prepared = fixture.prepare(mounted, provider)
            callback_started = threading.Event()
            callback_release = threading.Event()
            operation_ready = threading.Event()
            shared: dict[str, Any] = {}

            def run_provider() -> None:
                operation = _operation(prepared)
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
            try:
                self.assertTrue(operation_ready.wait(5))
                self.assertTrue(callback_started.wait(5))
                operation = shared["operation"]
                context = shared["context"]
                self.assertFalse(hasattr(context, "interrupt_and_revoke"))

                snapshot = operation.interrupt_and_revoke()
            finally:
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
