from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.relevance.runtime.database import (
    RelevanceProviderDatabasePreparationUnavailable,
    prepare_relevance_provider_database_binding,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PluginMigration,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.relevance.projections import provider_database as database_module
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RELEVANCE_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    RelevanceProviderDatabaseMigration,
    RelevanceProviderDatabaseMode,
    RelevanceProviderDatabaseOperationBinding,
    RelevanceProviderDatabaseSessionOutcome,
    RelevanceProviderDatabaseUnavailable,
    SQLiteRelevanceProviderDatabaseController,
    seal_existing_relevance_provider_database,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

_PLUGIN_ID = "ai.branespace.relevance.fixture"
_DIGESTS = tuple("sha256:" + (value * 64) for value in "1234")


class RelevanceProviderDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.migration = PluginMigration(
            migration_path="migrations/001_relevance.sql",
            sql="""
            CREATE TABLE relevance_documents (
                document_id TEXT PRIMARY KEY,
                body TEXT NOT NULL
            );
            """,
        )
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=_PLUGIN_ID))
        try:
            run_plugin_migrations(
                connection,
                plugin_id=_PLUGIN_ID,
                plugin_version="1.0.0",
                manifest_digest=_DIGESTS[0],
                migrations=(self.migration,),
            )
        finally:
            connection.close()

    def _controller(
        self,
        mode: RelevanceProviderDatabaseMode,
        *,
        revalidate=None,
    ) -> SQLiteRelevanceProviderDatabaseController:
        sealed = seal_existing_relevance_provider_database(
            app_home=self.home,
            binding=self._operation(mode),
        )
        return SQLiteRelevanceProviderDatabaseController(
            binding=sealed,
            revalidate=revalidate,
        )

    def _operation(
        self,
        mode: RelevanceProviderDatabaseMode,
    ) -> RelevanceProviderDatabaseOperationBinding:
        return RelevanceProviderDatabaseOperationBinding(
            provider_id="ai.branespace.relevance.fixture.query",
            provider_plugin_id=_PLUGIN_ID,
            plugin_version="1.0.0",
            activated_manifest_digest=_DIGESTS[0],
            runtime_artifact_revision=_DIGESTS[1],
            provider_runtime_artifact_digest=_DIGESTS[2],
            operation_binding_digest=_DIGESTS[3],
            mode=mode,
            migrations=(
                RelevanceProviderDatabaseMigration(
                    migration_path=self.migration.migration_path,
                    checksum=self.migration.checksum,
                ),
            ),
        )

    def test_maintenance_is_private_bounded_and_revocable(self) -> None:
        controller = self._controller(RelevanceProviderDatabaseMode.MAINTENANCE)
        retained = []

        def write(database):
            retained.append(database)
            self.assertEqual(
                database.execute(
                    "INSERT INTO relevance_documents (document_id, body) VALUES (?, ?)",
                    ("record-1", "hello"),
                ),
                1,
            )

        controller.with_transaction(write)
        self.assertEqual(
            controller.with_transaction(
                lambda database: database.fetch_one(
                    "SELECT body FROM relevance_documents WHERE document_id = ?",
                    ("record-1",),
                )
            ),
            ("hello",),
        )
        with self.assertRaises(RelevanceProviderDatabaseUnavailable) as revoked_facade:
            retained[0].fetch_all("SELECT body FROM relevance_documents")
        self.assertEqual(
            str(revoked_facade.exception),
            RELEVANCE_PROVIDER_DATABASE_UNAVAILABLE_REASON,
        )
        snapshot = controller.freeze_and_revoke()
        self.assertEqual(
            tuple(session.outcome for session in snapshot.sessions),
            (
                RelevanceProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                RelevanceProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
            ),
        )
        with self.assertRaises(RelevanceProviderDatabaseUnavailable):
            controller.with_transaction(lambda _database: None)

    def test_diagnostic_observer_failures_preserve_commit_rollback_and_uncertainty(self):
        def fail():
            raise RuntimeError("private diagnostic failure")

        for failure_stage in ("start", "finish"):
            for outcome in ("commit", "rollback", "unknown"):
                with self.subTest(stage=failure_stage, outcome=outcome):
                    controller = self._controller(RelevanceProviderDatabaseMode.MAINTENANCE)
                    observer = fail if failure_stage == "start" else lambda: fail
                    self.assertTrue(controller._set_transaction_observer(observer))
                    identity = f"{failure_stage}-{outcome}"

                    def work(database, identity=identity, outcome=outcome):
                        database.execute(
                            "INSERT INTO relevance_documents (document_id, body) VALUES (?, ?)",
                            (identity, "synthetic"),
                        )
                        if outcome == "rollback":
                            raise ValueError("actual provider failure")
                        return "actual result"

                    if outcome == "unknown":
                        with (
                            patch.object(
                                database_module,
                                "_run_transaction",
                                side_effect=database_module._OutcomeUnknown,
                            ),
                            self.assertRaises(RelevanceProviderDatabaseUnavailable),
                        ):
                            controller.with_transaction(work)
                    elif outcome == "rollback":
                        with self.assertRaises(RelevanceProviderDatabaseUnavailable):
                            controller.with_transaction(work)
                    else:
                        self.assertEqual(controller.with_transaction(work), "actual result")
                    self.assertFalse(controller._set_transaction_observer(lambda: None))
                    snapshot = controller.freeze_and_revoke()
                    self.assertIsNone(controller._transaction_observer)
                    expected = {
                        "commit": "known_committed",
                        "rollback": "known_rolled_back",
                        "unknown": "outcome_unknown",
                    }[outcome]
                    self.assertEqual(snapshot.sessions[0].outcome.value, expected)
                    reader = self._controller(RelevanceProviderDatabaseMode.READ)
                    row = reader.with_transaction(
                        lambda database, identity=identity: database.fetch_one(
                            "SELECT body FROM relevance_documents WHERE document_id = ?",
                            (identity,),
                        )
                    )
                    self.assertEqual(row, ("synthetic",) if outcome == "commit" else None)
                    reader.freeze_and_revoke()

    def test_read_mode_denies_writes_attach_and_foreign_threads(self) -> None:
        controller = self._controller(RelevanceProviderDatabaseMode.READ)
        with self.assertRaises(RelevanceProviderDatabaseUnavailable):
            controller.with_transaction(
                lambda database: database.execute(
                    "INSERT INTO relevance_documents (document_id, body) VALUES (?, ?)",
                    ("record-1", "hello"),
                )
            )

        attach = self._controller(RelevanceProviderDatabaseMode.MAINTENANCE)
        with self.assertRaises(RelevanceProviderDatabaseUnavailable):
            attach.with_transaction(lambda database: database.fetch_all("PRAGMA database_list"))

        foreign = self._controller(RelevanceProviderDatabaseMode.READ)
        errors: list[BaseException] = []
        thread = threading.Thread(
            target=lambda: self._capture(errors, lambda: foreign.with_transaction(lambda _: None))
        )
        thread.start()
        thread.join()
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), RelevanceProviderDatabaseUnavailable)

    def test_currentness_failure_rolls_back_and_stale_migration_fails_closed(self) -> None:
        calls = 0

        def revalidate() -> None:
            nonlocal calls
            calls += 1
            if calls > 1:
                raise RuntimeError("stale")

        controller = self._controller(
            RelevanceProviderDatabaseMode.MAINTENANCE,
            revalidate=revalidate,
        )
        with self.assertRaises(RelevanceProviderDatabaseUnavailable):
            controller.with_transaction(
                lambda database: database.execute(
                    "INSERT INTO relevance_documents (document_id, body) VALUES (?, ?)",
                    ("record-1", "not committed"),
                )
            )
        reader = self._controller(RelevanceProviderDatabaseMode.READ)
        self.assertIsNone(
            reader.with_transaction(
                lambda database: database.fetch_one(
                    "SELECT body FROM relevance_documents WHERE document_id = ?",
                    ("record-1",),
                )
            )
        )

        stale = RelevanceProviderDatabaseOperationBinding(
            provider_id="ai.branespace.relevance.fixture.query",
            provider_plugin_id=_PLUGIN_ID,
            plugin_version="1.0.0",
            activated_manifest_digest=_DIGESTS[0],
            runtime_artifact_revision=_DIGESTS[1],
            provider_runtime_artifact_digest=_DIGESTS[2],
            operation_binding_digest=_DIGESTS[3],
            mode=RelevanceProviderDatabaseMode.READ,
            migrations=(
                RelevanceProviderDatabaseMigration(
                    migration_path=self.migration.migration_path,
                    checksum="f" * 64,
                ),
            ),
        )
        with self.assertRaises(RelevanceProviderDatabaseUnavailable):
            seal_existing_relevance_provider_database(app_home=self.home, binding=stale)

    def test_statements_use_cheap_liveness_between_full_currentness_fences(self) -> None:
        calls = 0

        def revalidate() -> None:
            nonlocal calls
            calls += 1

        controller = self._controller(
            RelevanceProviderDatabaseMode.MAINTENANCE,
            revalidate=revalidate,
        )

        result = controller.with_transaction(
            lambda database: database.fetch_one(
                "SELECT body FROM relevance_documents WHERE document_id = ?",
                ("missing",),
            )
        )

        self.assertIsNone(result)
        self.assertEqual(calls, 2)

    def test_full_currentness_cannot_run_past_the_transaction_deadline(self) -> None:
        clock = [0.0]
        calls = 0

        def revalidate() -> None:
            nonlocal calls
            calls += 1
            clock[0] = 6.0

        controller = self._controller(
            RelevanceProviderDatabaseMode.MAINTENANCE,
            revalidate=revalidate,
        )

        with (
            patch(
                "branespace.data_layer.sqlite.relevance.projections.provider_database."
                "time.monotonic",
                side_effect=lambda: clock[0],
            ),
            self.assertRaises(RelevanceProviderDatabaseUnavailable),
        ):
            controller.with_transaction(lambda _database: None)

        self.assertEqual(calls, 1)
        self.assertEqual(
            controller.freeze_and_revoke().sessions[0].outcome,
            RelevanceProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
        )

    def test_active_rollback_journal_prevents_a_second_custody_open(self) -> None:
        operation = self._operation(RelevanceProviderDatabaseMode.MAINTENANCE)
        sealed = seal_existing_relevance_provider_database(
            app_home=self.home,
            binding=operation,
        )
        entered = threading.Event()
        release = threading.Event()
        errors: list[BaseException] = []

        def run_active_transaction() -> None:
            try:
                controller = SQLiteRelevanceProviderDatabaseController(binding=sealed)

                def hold(database) -> None:
                    database.execute(
                        "INSERT INTO relevance_documents (document_id, body) VALUES (?, ?)",
                        ("record-1", "active"),
                    )
                    entered.set()
                    if not release.wait(2):
                        raise RuntimeError("test release unavailable")

                controller.with_transaction(hold)
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=run_active_transaction)
        thread.start()
        self.assertTrue(entered.wait(1))
        try:
            with self.assertRaises(RelevanceProviderDatabaseUnavailable):
                seal_existing_relevance_provider_database(
                    app_home=self.home,
                    binding=operation,
                )
            with self.assertRaises(RelevanceProviderDatabaseUnavailable):
                SQLiteRelevanceProviderDatabaseController(binding=sealed)
        finally:
            release.set()
            thread.join()
        self.assertEqual(errors, [])

    def test_app_binding_derives_migrations_from_exact_activated_artifact(self) -> None:
        plugin_id = "ai.branespace.relevance.activated_fixture"
        plugin_root = self.home / "source" / plugin_id
        migration_path = plugin_root / "migrations" / "001_relevance.sql"
        migration_path.parent.mkdir(parents=True)
        migration_sql = "CREATE TABLE relevance_items (item_id TEXT PRIMARY KEY);"
        migration_path.write_text(migration_sql, encoding="utf-8")
        migration = PluginMigration(
            migration_path="migrations/001_relevance.sql",
            sql=migration_sql,
        )
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=plugin_id))
        try:
            run_plugin_migrations(
                connection,
                plugin_id=plugin_id,
                plugin_version="1.0.0",
                manifest_digest=_DIGESTS[0],
                migrations=(migration,),
            )
        finally:
            connection.close()
        manifest = PluginManifest.from_mapping(
            {
                "id": plugin_id,
                "name": "Activated relevance fixture",
                "version": "1.0.0",
                "type": "provider",
                "entrypoints": {"python": "runtime:register"},
                "capabilities": {"provides": [], "requires": []},
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": ["migrations/001_relevance.sql"],
                "settings_schema": {},
                "runtime_artifacts": ["runtime.py"],
            }
        )
        activated = ActivatedPluginManifest(
            plugin_id=plugin_id,
            name=manifest.name,
            version=manifest.version,
            manifest_path=str(plugin_root / "plugin.json"),
            manifest_digest=_DIGESTS[0],
            manifest=manifest,
            runtime_artifact_revision=_DIGESTS[1],
        )
        sealed = prepare_relevance_provider_database_binding(
            app_home=self.home,
            activated_provider=activated,
            provider_id=f"{plugin_id}.query",
            provider_plugin_id=plugin_id,
            provider_runtime_artifact_digest=_DIGESTS[2],
            operation_binding_digest=_DIGESTS[3],
            mode=RelevanceProviderDatabaseMode.READ,
        )
        self.assertEqual(
            sealed.operation_binding.migrations,
            (
                RelevanceProviderDatabaseMigration(
                    migration_path=migration.migration_path,
                    checksum=migration.checksum,
                ),
            ),
        )

        migration_path.write_text(
            "CREATE TABLE relevance_items (item_id TEXT PRIMARY KEY, body TEXT);",
            encoding="utf-8",
        )
        with self.assertRaises(RelevanceProviderDatabasePreparationUnavailable):
            prepare_relevance_provider_database_binding(
                app_home=self.home,
                activated_provider=activated,
                provider_id=f"{plugin_id}.query",
                provider_plugin_id=plugin_id,
                provider_runtime_artifact_digest=_DIGESTS[2],
                operation_binding_digest=_DIGESTS[3],
                mode=RelevanceProviderDatabaseMode.READ,
            )

    @staticmethod
    def _capture(errors: list[BaseException], work) -> None:
        try:
            work()
        except BaseException as exc:
            errors.append(exc)


if __name__ == "__main__":
    unittest.main()
