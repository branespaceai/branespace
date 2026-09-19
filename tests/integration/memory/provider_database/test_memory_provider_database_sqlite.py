from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    PluginMigration,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_FAULT_AFTER_COMMIT,
    MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_COMMIT,
    MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_READBACK,
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseUnavailable,
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_provider_database,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMigration,
    MemoryProviderDatabaseMode,
    seal_memory_provider_database_binding,
)

_PLUGIN_ID = "ai.branespace.memory.fixture"
_OTHER_PLUGIN_ID = "ai.branespace.memory.other"
_ACTIVATED_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_APPLIED_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("3" * 64)
_OPERATION_BINDING_DIGEST = "sha256:" + ("4" * 64)
_ACTIVATION_EVENT_ID = "123e4567-e89b-42d3-a456-426614174000"


def _contract(mode: MemoryProviderDatabaseMode) -> dict[str, str]:
    if mode is MemoryProviderDatabaseMode.READ:
        return {
            "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
            "contract_steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_RECALL_CONTRACT_ID,
            "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
        }
    if mode is MemoryProviderDatabaseMode.WRITE:
        return {
            "capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
            "contract_steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        }
    return {
        "capability_name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
        "contract_steward_plugin_id": MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
        "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    }


def _capture_exception(errors, work) -> None:
    try:
        work()
    except BaseException as exc:
        errors.append(exc)


class MemoryProviderDatabaseSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary_directory.cleanup)
        self.home = Path(self._temporary_directory.name).resolve()
        self._migrations: dict[str, PluginMigration] = {}

    def _create_database(
        self,
        *,
        plugin_id: str = _PLUGIN_ID,
        table_name: str = "memory_items",
        migration_path: str = "migrations/0001_memory.sql",
    ) -> PluginMigration:
        migration = PluginMigration(
            migration_path=migration_path,
            sql=f"""
            CREATE TABLE {table_name} (
                item_id TEXT PRIMARY KEY,
                body TEXT NOT NULL
            );
            """,
        )
        path = plugin_database_path(self.home, plugin_id=plugin_id)
        connection = connect_plugin_database(path)
        try:
            run_plugin_migrations(
                connection,
                plugin_id=plugin_id,
                plugin_version="0.0.9",
                manifest_digest=_APPLIED_MANIFEST_DIGEST,
                migrations=(migration,),
            )
        finally:
            connection.close()
        self._migrations[plugin_id] = migration
        return migration

    def _binding(
        self,
        mode: MemoryProviderDatabaseMode,
        *,
        plugin_id: str = _PLUGIN_ID,
        migration: PluginMigration | None = None,
    ):
        expected = migration or self._migrations[plugin_id]
        return seal_memory_provider_database_binding(
            provider_id="fixture.memory.provider",
            provider_plugin_id=plugin_id,
            **_contract(mode),
            plugin_version="0.1.0",
            activated_manifest_digest=_ACTIVATED_MANIFEST_DIGEST,
            runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
            activation_event_id=_ACTIVATION_EVENT_ID,
            operation_binding_digest=_OPERATION_BINDING_DIGEST,
            migrations=(
                MemoryProviderDatabaseMigration(
                    migration_path=expected.migration_path,
                    checksum=expected.checksum,
                ),
            ),
        )

    def _sealed(
        self,
        mode: MemoryProviderDatabaseMode,
        *,
        plugin_id: str = _PLUGIN_ID,
    ):
        return seal_existing_memory_provider_database(
            app_home=self.home,
            binding=self._binding(mode, plugin_id=plugin_id),
        )

    def _controller(
        self,
        mode: MemoryProviderDatabaseMode,
        *,
        plugin_id: str = _PLUGIN_ID,
        **kwargs,
    ) -> SQLiteMemoryProviderDatabaseController:
        return SQLiteMemoryProviderDatabaseController(
            binding=self._sealed(mode, plugin_id=plugin_id),
            **kwargs,
        )

    def _host_execute(
        self,
        sql: str,
        parameters: tuple = (),
        *,
        plugin_id: str = _PLUGIN_ID,
    ) -> None:
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=plugin_id))
        try:
            connection.execute(sql, parameters)
        finally:
            connection.close()

    def _host_rows(self, *, plugin_id: str = _PLUGIN_ID) -> tuple[tuple, ...]:
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=plugin_id))
        try:
            return tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT item_id, body FROM memory_items ORDER BY item_id"
                )
            )
        finally:
            connection.close()

    def assertSanitized(self, raised: BaseException) -> None:
        self.assertIs(type(raised), MemoryProviderDatabaseUnavailable)
        self.assertEqual(str(raised), MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON)
        self.assertIsNone(raised.__cause__)
        self.assertIsNone(raised.__context__)

    def test_sealing_is_existing_only_and_requires_exact_ordered_ledger(self) -> None:
        migration = PluginMigration(
            migration_path="migrations/0001_memory.sql",
            sql="CREATE TABLE memory_items (item_id TEXT PRIMARY KEY, body TEXT NOT NULL);",
        )
        binding = self._binding(
            MemoryProviderDatabaseMode.READ,
            migration=migration,
        )
        expected_path = plugin_database_path(self.home, plugin_id=_PLUGIN_ID)
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as missing:
            seal_existing_memory_provider_database(app_home=self.home, binding=binding)
        self.assertSanitized(missing.exception)
        self.assertFalse(expected_path.exists())

        created_migration = self._create_database()
        binding = self._binding(
            MemoryProviderDatabaseMode.READ,
            migration=created_migration,
        )
        sealed = seal_existing_memory_provider_database(app_home=self.home, binding=binding)
        self.assertEqual(sealed.operation_binding.plugin_version, "0.1.0")

        drift_cases = (
            ("checksum", "f" * 64, created_migration.checksum),
            ("name", "wrong_name", "0001_memory"),
            ("plugin_id", _OTHER_PLUGIN_ID, _PLUGIN_ID),
            ("sequence", 2, 1),
        )
        for column, invalid, restored in drift_cases:
            with self.subTest(column=column):
                connection = connect_plugin_database(expected_path)
                try:
                    connection.execute(
                        f"UPDATE {PLUGIN_MIGRATION_TABLE} SET {column} = ?",
                        (invalid,),
                    )
                finally:
                    connection.close()
                with self.assertRaises(MemoryProviderDatabaseUnavailable) as stale:
                    seal_existing_memory_provider_database(app_home=self.home, binding=binding)
                self.assertSanitized(stale.exception)
                connection = connect_plugin_database(expected_path)
                try:
                    connection.execute(
                        f"UPDATE {PLUGIN_MIGRATION_TABLE} SET {column} = ?",
                        (restored,),
                    )
                finally:
                    connection.close()

    def test_read_sessions_are_fresh_sequential_and_deadline_resets(self) -> None:
        self._create_database()
        self._host_execute(
            "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
            ("one", "remember me"),
        )
        clock = [10.0]
        with patch(
            "branespace.data_layer.sqlite.extensions.plugins.provider_database.time.monotonic",
            side_effect=lambda: clock[0],
        ):
            controller = self._controller(MemoryProviderDatabaseMode.READ)
            first = controller.with_transaction(
                lambda database: database.fetch_one(
                    "SELECT item_id, body FROM memory_items WHERE item_id = ?",
                    ("one",),
                )
            )
            clock[0] = 10_000.0
            results = [
                controller.with_transaction(
                    lambda database: database.fetch_all(
                        "SELECT item_id, body FROM memory_items ORDER BY item_id"
                    )
                )
                for _ in range(12)
            ]
        self.assertEqual(first, ("one", "remember me"))
        self.assertTrue(all(result == (("one", "remember me"),) for result in results))
        snapshot = controller.freeze_and_revoke()
        self.assertEqual(
            tuple(session.ordinal for session in snapshot.sessions), tuple(range(1, 14))
        )
        self.assertTrue(
            all(
                session.outcome is MemoryProviderDatabaseSessionOutcome.KNOWN_READ
                for session in snapshot.sessions
            )
        )

    def test_mode_facades_commit_write_and_bound_maintenance_many(self) -> None:
        self._create_database()
        write = self._controller(MemoryProviderDatabaseMode.WRITE)

        def write_item(database) -> int:
            self.assertFalse(hasattr(database, "execute_many"))
            self.assertFalse(hasattr(database, "connection"))
            self.assertFalse(hasattr(database, "path"))
            return database.execute(
                "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                ("one", "first"),
            )

        self.assertEqual(write.with_transaction(write_item), 1)
        self.assertIs(
            write.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
        )

        maintenance = self._controller(MemoryProviderDatabaseMode.MAINTENANCE)
        self.assertEqual(
            maintenance.with_transaction(
                lambda database: database.execute_many(
                    "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                    (("two", "second"), ("three", "third")),
                )
            ),
            2,
        )
        self.assertEqual(
            maintenance.with_transaction(
                lambda database: database.fetch_all(
                    "SELECT item_id, body FROM memory_items ORDER BY item_id"
                )
            ),
            (("one", "first"), ("three", "third"), ("two", "second")),
        )
        self.assertEqual(
            tuple(session.outcome for session in maintenance.freeze_and_revoke().sessions),
            (
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
            ),
        )

    def test_read_write_maintenance_mode_separation_and_prohibited_sql(self) -> None:
        self._create_database()
        cases = (
            (
                MemoryProviderDatabaseMode.READ,
                lambda database: database.fetch_all("PRAGMA database_list"),
            ),
            (
                MemoryProviderDatabaseMode.READ,
                lambda database: database.fetch_all(f"SELECT * FROM {PLUGIN_MIGRATION_TABLE}"),
            ),
            (
                MemoryProviderDatabaseMode.READ,
                lambda database: database.fetch_all("SELECT * FROM sqlite_master"),
            ),
            (
                MemoryProviderDatabaseMode.READ,
                lambda database: database.fetch_all("SELECT load_extension('private-marker')"),
            ),
            (
                MemoryProviderDatabaseMode.WRITE,
                lambda database: database.execute("CREATE TABLE forbidden (value TEXT)"),
            ),
            (
                MemoryProviderDatabaseMode.WRITE,
                lambda database: database.execute("BEGIN"),
            ),
            (
                MemoryProviderDatabaseMode.WRITE,
                lambda database: database.execute(
                    f"UPDATE {PLUGIN_MIGRATION_TABLE} SET checksum = ?",
                    ("f" * 64,),
                ),
            ),
        )
        for mode, callback in cases:
            with self.subTest(mode=mode, callback=callback):
                controller = self._controller(mode)
                with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
                    controller.with_transaction(callback)
                self.assertSanitized(raised.exception)
                self.assertIs(
                    controller.freeze_and_revoke().sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                )

        read = self._controller(MemoryProviderDatabaseMode.READ)
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as no_write:
            read.with_transaction(lambda database: database.execute("DELETE FROM memory_items"))
        self.assertSanitized(no_write.exception)

        write = self._controller(MemoryProviderDatabaseMode.WRITE)
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as no_many:
            write.with_transaction(
                lambda database: database.execute_many(
                    "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                    (("x", "y"),),
                )
            )
        self.assertSanitized(no_many.exception)

    def test_fetch_and_execute_many_cardinality_are_bounded(self) -> None:
        self._create_database()
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=_PLUGIN_ID))
        try:
            connection.executemany(
                "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                tuple((f"item-{index:03d}", "value") for index in range(257)),
            )
        finally:
            connection.close()

        read = self._controller(MemoryProviderDatabaseMode.READ)
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as too_many_rows:
            read.with_transaction(
                lambda database: database.fetch_all(
                    "SELECT item_id, body FROM memory_items ORDER BY item_id"
                )
            )
        self.assertSanitized(too_many_rows.exception)
        self.assertIs(
            read.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

        maintenance = self._controller(MemoryProviderDatabaseMode.MAINTENANCE)
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as too_many_writes:
            maintenance.with_transaction(
                lambda database: database.execute_many(
                    "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                    tuple((f"extra-{index:03d}", "value") for index in range(513)),
                )
            )
        self.assertSanitized(too_many_writes.exception)
        self.assertIs(
            maintenance.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

    def test_exact_own_plugin_isolation_without_path_or_attach(self) -> None:
        self._create_database()
        self._create_database(
            plugin_id=_OTHER_PLUGIN_ID,
            table_name="other_private_items",
            migration_path="migrations/0001_other.sql",
        )
        self._host_execute(
            "INSERT INTO other_private_items (item_id, body) VALUES (?, ?)",
            ("secret", "other plugin content"),
            plugin_id=_OTHER_PLUGIN_ID,
        )
        controller = self._controller(MemoryProviderDatabaseMode.READ)

        def cross_plugin(database):
            self.assertNotIn(str(self.home), repr(database))
            return database.fetch_all("SELECT * FROM other_private_items")

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
            controller.with_transaction(cross_plugin)
        self.assertSanitized(raised.exception)

        controller = self._controller(MemoryProviderDatabaseMode.WRITE)
        marker = str(plugin_database_path(self.home, plugin_id=_OTHER_PLUGIN_ID))
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as attach:
            controller.with_transaction(
                lambda database: database.execute(f"ATTACH DATABASE '{marker}' AS other")
            )
        self.assertSanitized(attach.exception)
        self.assertNotIn(marker, str(attach.exception))

    def test_callback_and_retained_facade_are_revoked(self) -> None:
        self._create_database()
        controller = self._controller(MemoryProviderDatabaseMode.READ)
        retained = []
        controller.with_transaction(lambda database: retained.append(database))
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as retained_use:
            retained[0].fetch_all("SELECT item_id FROM memory_items")
        self.assertSanitized(retained_use.exception)

        before = controller.freeze_and_revoke()
        self.assertIs(before, controller.freeze_and_revoke())
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as revoked:
            controller.with_transaction(lambda database: None)
        self.assertSanitized(revoked.exception)
        self.assertIs(before, controller.freeze_and_revoke())

    def test_sessions_are_same_thread_and_non_reentrant(self) -> None:
        self._create_database()
        reentrant = self._controller(MemoryProviderDatabaseMode.WRITE)

        def outer(_database):
            with self.assertRaises(MemoryProviderDatabaseUnavailable):
                reentrant.with_transaction(lambda nested: None)

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as outer_failure:
            reentrant.with_transaction(outer)
        self.assertSanitized(outer_failure.exception)
        self.assertIs(
            reentrant.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

        cross_thread = self._controller(MemoryProviderDatabaseMode.READ)
        thread_errors = []

        def use_from_foreign_thread(database):
            thread = threading.Thread(
                target=lambda: _capture_exception(
                    thread_errors,
                    lambda: database.fetch_all("SELECT item_id FROM memory_items"),
                )
            )
            thread.start()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as foreign:
            cross_thread.with_transaction(use_from_foreign_thread)
        self.assertSanitized(foreign.exception)
        self.assertEqual(len(thread_errors), 1)
        self.assertSanitized(thread_errors[0])

    def test_cancellation_and_revalidation_are_checked_before_commit(self) -> None:
        self._create_database()
        cancelled = [False]
        controller = self._controller(
            MemoryProviderDatabaseMode.WRITE,
            cancelled=lambda: cancelled[0],
        )

        def cancelled_write(database):
            database.execute(
                "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                ("cancelled", "must roll back"),
            )
            cancelled[0] = True

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
            controller.with_transaction(cancelled_write)
        self.assertSanitized(raised.exception)
        self.assertEqual(self._host_rows(), ())
        self.assertIs(
            controller.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

        current = [True]
        revalidated = self._controller(
            MemoryProviderDatabaseMode.WRITE,
            revalidate=lambda: None if current[0] else (_ for _ in ()).throw(RuntimeError()),
        )

        def stale_write(database):
            database.execute(
                "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                ("stale", "must roll back"),
            )
            current[0] = False

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as stale:
            revalidated.with_transaction(stale_write)
        self.assertSanitized(stale.exception)
        self.assertEqual(self._host_rows(), ())

        clock = [10.0]
        with patch(
            "branespace.data_layer.sqlite.extensions.plugins.provider_database.time.monotonic",
            side_effect=lambda: clock[0],
        ):
            deadline = self._controller(
                MemoryProviderDatabaseMode.WRITE,
                deadline_seconds=5,
            )

            def expired_write(database):
                database.execute(
                    "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                    ("expired", "must roll back"),
                )
                clock[0] = 20.0

            with self.assertRaises(MemoryProviderDatabaseUnavailable) as expired:
                deadline.with_transaction(expired_write)
        self.assertSanitized(expired.exception)
        self.assertEqual(self._host_rows(), ())
        self.assertIs(
            deadline.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

    def test_fault_hook_distinguishes_rollback_and_commit_uncertainty(self) -> None:
        self._create_database()

        def fault_at(stage_to_fail: str):
            def fault(stage: str) -> None:
                if stage == stage_to_fail:
                    raise RuntimeError("private fault detail")

            return fault

        before_commit = self._controller(
            MemoryProviderDatabaseMode.WRITE,
            fault_hook=fault_at(MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_COMMIT),
        )
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as rolled_back:
            before_commit.with_transaction(
                lambda database: database.execute(
                    "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                    ("rollback", "not committed"),
                )
            )
        self.assertSanitized(rolled_back.exception)
        self.assertIs(
            before_commit.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )
        self.assertEqual(self._host_rows(), ())

        for stage, item_id in (
            (MEMORY_PROVIDER_DATABASE_FAULT_AFTER_COMMIT, "after-commit"),
            (MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_READBACK, "before-readback"),
        ):
            with self.subTest(stage=stage):
                uncertain = self._controller(
                    MemoryProviderDatabaseMode.WRITE,
                    fault_hook=fault_at(stage),
                )
                with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
                    uncertain.with_transaction(
                        lambda database, item_id=item_id: database.execute(
                            "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                            (item_id, "committed but uncertain"),
                        )
                    )
                self.assertSanitized(raised.exception)
                snapshot = uncertain.freeze_and_revoke()
                self.assertTrue(snapshot.outcome_unknown)
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                )
        self.assertEqual(
            {row[0] for row in self._host_rows()},
            {"after-commit", "before-readback"},
        )

    def test_async_callbacks_and_results_are_rejected_without_warning_leak(self) -> None:
        self._create_database()
        controller = self._controller(MemoryProviderDatabaseMode.READ)

        async def async_callback(_database):
            return None

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as async_callable:
            controller.with_transaction(async_callback)
        self.assertSanitized(async_callable.exception)
        self.assertEqual(controller.freeze_and_revoke().sessions, ())

        controller = self._controller(MemoryProviderDatabaseMode.READ)
        created = []

        async def async_result():
            return "never awaited"

        def returns_awaitable(database):
            database.fetch_all("SELECT item_id FROM memory_items")
            coroutine = async_result()
            created.append(coroutine)
            return coroutine

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as awaitable:
            controller.with_transaction(returns_awaitable)
        self.assertSanitized(awaitable.exception)
        self.assertIsNone(created[0].cr_frame)
        self.assertIs(
            controller.freeze_and_revoke().sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

    def test_host_control_flow_propagates_after_confirmed_rollback(self) -> None:
        self._create_database()
        controller = self._controller(MemoryProviderDatabaseMode.WRITE)

        def interrupted(database):
            database.execute(
                "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                ("interrupted", "must roll back"),
            )
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            controller.with_transaction(interrupted)
        self.assertEqual(self._host_rows(), ())
        snapshot = controller.freeze_and_revoke()
        self.assertIs(
            snapshot.sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

    def test_active_session_can_be_interrupted_and_revoked(self) -> None:
        self._create_database()
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=_PLUGIN_ID))
        try:
            connection.executemany(
                "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                tuple((f"seed-{index:03d}", "value") for index in range(100)),
            )
        finally:
            connection.close()
        entered = threading.Event()
        controller_ready = threading.Event()
        state: dict[str, object] = {}

        def worker() -> None:
            controller = self._controller(
                MemoryProviderDatabaseMode.READ,
                deadline_seconds=30,
            )
            state["controller"] = controller
            controller_ready.set()

            def long_read(database):
                entered.set()
                return database.fetch_one(
                    "SELECT count(*) FROM memory_items a, memory_items b, "
                    "memory_items c, memory_items d, memory_items e"
                )

            try:
                controller.with_transaction(long_read)
            except MemoryProviderDatabaseUnavailable as exc:
                state["error"] = exc

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(controller_ready.wait(timeout=5))
        self.assertTrue(entered.wait(timeout=5))
        controller = state["controller"]
        self.assertIsInstance(controller, SQLiteMemoryProviderDatabaseController)
        snapshot = controller.interrupt_and_revoke()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertIn("error", state)
        self.assertSanitized(state["error"])
        self.assertEqual(len(snapshot.sessions), 1)
        self.assertIs(
            snapshot.sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )


if __name__ == "__main__":
    unittest.main()
