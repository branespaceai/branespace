"""Native PostgreSQL pre-update archives prepared through one declared additive route."""

import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from psycopg import sql

from branespace.app.runtime.storage.maintenance import maintain_selected_core_under_maintenance
from branespace.app.runtime.storage.selection import admitted_provider, select_core_storage
from branespace.app.services.backups.personal_restore import reconcile_personal_restore
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.common.native_files import resources
from branespace.data_layer.postgresql.database import catalog, migrations, native_tools
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.native_tools import native_workspace
from branespace.data_layer.postgresql.runtime.restoration import (
    PostgreSQLPersonalCoreRestoration,
)
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration
from tests.integration.substrate.restore.native_vectors.fixture import VectorContainerTools
from tests.integration.substrate.restore.postgresql import test_personal_restore as personal_fixture


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "Owned PostgreSQL fixture required."
)
class PostgreSQLSchemaRecoveryTests(unittest.TestCase):
    setUp = personal_fixture.PostgreSQLPersonalRestoreTests.setUp
    remove_native_fixture = personal_fixture.PostgreSQLPersonalRestoreTests.remove_native_fixture
    facts = personal_fixture.PostgreSQLPersonalRestoreTests.facts
    initial_request = personal_fixture.PostgreSQLPersonalRestoreTests.initial_request
    retain_initial = personal_fixture.PostgreSQLPersonalRestoreTests.retain_initial
    native_query = personal_fixture.PostgreSQLPersonalRestoreTests.native_query
    message = personal_fixture.PostgreSQLPersonalRestoreTests.message
    create = personal_fixture.PostgreSQLPersonalRestoreTests.create
    prepare = personal_fixture.PostgreSQLPersonalRestoreTests.prepare
    apply = personal_fixture.PostgreSQLPersonalRestoreTests.apply
    assert_phase = personal_fixture.PostgreSQLPersonalRestoreTests.assert_phase

    def reconcile(self, record):
        return reconcile_personal_restore(
            home=self.home,
            restore_id=record.intent.restore_id,
            native_tool_directory=Path("/native/tools"),
            vault=self.vault,
        )

    def schema_update(self, *, before_update=None):
        original_files = resources.files
        profiles = self.root / "profiles"
        profiles.mkdir()
        for name in ("archive_profile.json", "fingerprint_profile.json"):
            (profiles / name).write_bytes(
                original_files("branespace.data_layer.postgresql.database")
                .joinpath(name)
                .read_bytes()
            )
        source_catalog = json.loads((profiles / "fingerprint_profile.json").read_text())["personal"]
        source_archive = json.loads((profiles / "archive_profile.json").read_text())["personal"]
        source_migrations = migrations.load_migrations()
        scripts = self.root / "migrations"
        shutil.copytree(original_files("branespace.data_layer.postgresql.migrations"), scripts)
        version = str(max(int(item.version) for item in source_migrations) + 1).zfill(4)
        script = (
            "CREATE TABLE recovery_probe (id TEXT PRIMARY KEY REFERENCES branes(id), "
            "marker TEXT NOT NULL); INSERT INTO recovery_probe SELECT id, 'prepared' FROM branes;"
        )
        (scripts / "substrate" / (version + "_recovery_probe.sql")).write_text(script)
        identity = CoreStorageMigration(
            version, "recovery_probe", hashlib.sha256(script.encode()).hexdigest()
        )
        self.enterContext(
            patch.object(
                resources,
                "files",
                side_effect=lambda package: (
                    scripts
                    if package == "branespace.data_layer.postgresql.migrations"
                    else profiles
                    if package == "branespace.data_layer.postgresql.database"
                    else original_files(package)
                ),
            )
        )
        candidate = replace(admitted_provider(engine="postgresql"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "postgresql")
            return candidate

        provider.__wrapped__ = provider
        self.enterContext(
            patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider)
        )
        declaration = migrations.PostgreSQLRecoverySource(
            source_catalog["migration_digest"],
            source_catalog["catalog_digest"],
            tuple(source_catalog["tables"]),
            tuple(source_catalog["sequences"]),
            source_archive["roster_digest"],
            source_archive["object_count"],
            (identity,),
        )
        self.enterContext(patch.object(migrations, "APPROVED_RECOVERY_SOURCES", (declaration,)))
        from branespace.data_layer.postgresql.runtime import personal

        self.enterContext(patch.object(personal, "APPROVED_NORMAL_UPDATE_MIGRATIONS", (identity,)))
        if before_update is not None:
            before_update(candidate)
        with personal_storage_maintenance(self.home) as custody:
            updated = maintain_selected_core_under_maintenance(
                self.home, custody=custody, vault=self.vault
            )
        self.assertEqual(updated.applied_count, 1)
        with open_connection(self.target.operator(self.vault)) as connection:
            actual = catalog.read_catalog(connection)
        profile = json.loads((profiles / "fingerprint_profile.json").read_text())
        profile["personal"] = catalog.catalog_profile(actual)
        (profiles / "fingerprint_profile.json").write_text(json.dumps(profile))
        tools = VectorContainerTools(self.target.operator(self.vault))
        with tempfile.TemporaryFile(buffering=0) as native:
            tools._run(
                "pg_dump",
                ["--format=custom", "--no-owner", "--no-acl", "--schema=" + self.target.namespace],
                output=native,
                deadline=time.monotonic() + 30,
            )
            native.seek(0)
            toc = tools._run(
                "pg_restore", ["--list"], source=native, deadline=time.monotonic() + 10
            )
        roster = native_tools.normalized_archive_roster(toc, self.target.namespace)
        from branespace.data_layer.postgresql.database.native_catalog import archive_entries
        from branespace.data_layer.postgresql.extensions.record_recovery import (
            archive_entries as record_entries,
        )

        additions = archive_entries(actual.get("native_vectors", [])) + record_entries(
            actual.get("record_fields", [])
        )
        self.assertTrue(all(row in roster for row in additions))
        roster = [row for row in roster if row not in additions]
        archive = json.loads((profiles / "archive_profile.json").read_text())
        archive["personal"] = dict(
            schema_version=1,
            tool_version=native_tools.TOOL_VERSION,
            object_count=len(roster),
            roster_digest=storage_payload_digest(roster),
        )
        (profiles / "archive_profile.json").write_text(json.dumps(archive))
        self.addCleanup(self.remove_test_workspace)
        return select_core_storage(self.home, vault=self.vault).binding

    def update_scope(self, candidate):
        from branespace.app.runtime.custody.storage import inspect_selected_core_update

        before = self.selected.binding
        after = replace(
            before,
            artifact_digest=candidate.artifact_digest,
            selection_revision=before.selection_revision + 1,
        )
        return inspect_selected_core_update(self.home, before=before, after=after, vault=self.vault)

    def test_candidate_native_backup_captures_old_schema_and_restores_forward(self):
        from branespace.app.runtime.custody.storage import capture_selected_core_update_backup
        from branespace.data_layer.postgresql.runtime.personal import PostgreSQLPersonalCoreBackup

        earlier = self.message("Synthetic pre-update message")
        original = self.selected.binding
        captured = []

        def capture(candidate):
            scope = self.update_scope(candidate)
            tools = VectorContainerTools(self.target.operator(self.vault))
            with (
                personal_storage_maintenance(self.home) as custody,
                patch.object(PostgreSQLPersonalCoreBackup, "_tools", return_value=tools),
            ):
                captured.append(
                    capture_selected_core_update_backup(
                        home=self.home,
                        custody=custody,
                        expected=scope,
                        directory=self.directory,
                        admission_directory=self.external,
                        native_tool_directory=Path("/native/tools"),
                        vault=self.vault,
                    )
                )
            self.assertEqual(captured[0].revision, original.admitted_revision)
            self.assertEqual(
                captured[0].fingerprint.migration_digest, scope.storage.applied_migration_digest
            )

        current = self.schema_update(before_update=capture)
        later = self.message("Synthetic post-update message")
        record = self.prepare()
        finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = select_core_storage(self.home, vault=self.vault)
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNotNone(session.branes.get_brane(earlier.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.message("Synthetic fresh message after pre-update backup restoration")

    def test_pre_update_inspection_rejects_undeclared_route_and_changed_native_schema(self):
        from branespace.app.runtime.custody.storage import inspect_selected_core_update_backup
        from branespace.data_layer.postgresql.runtime.personal import backup_for_update

        def inspect(candidate):
            scope = self.update_scope(candidate)
            with (
                patch.object(migrations, "APPROVED_RECOVERY_SOURCES", ()),
                self.assertRaisesRegex(CoreStorageUnavailable, "no declared"),
            ):
                inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            with self.assertRaises(CoreStorageUnavailable):
                backup_for_update(
                    self.target.operator(self.vault),
                    self.target.runtime(self.vault),
                    scope.storage.before,
                    scope.storage,
                )
            with open_connection(self.target.operator(self.vault)) as connection:
                connection.execute("CREATE VIEW unreviewed_backup_view AS SELECT id FROM branes")
                try:
                    with self.assertRaises(CoreStorageUnavailable):
                        inspect_selected_core_update_backup(
                            self.home, expected=scope, vault=self.vault
                        )
                finally:
                    connection.execute("DROP VIEW unreviewed_backup_view")
            inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            self.assertFalse(self.directory.exists())
            self.assertFalse(self.external.exists())

        self.schema_update(before_update=inspect)

    def remove_test_workspace(self):
        locator = self.root / "safety" / "prepared-core.dump.workspace.json"
        if not locator.exists():
            return
        name = json.loads(locator.read_text())["database"]
        self.assertTrue(name.startswith("brane_recovery_"))
        self.assertNotEqual(name, self.target.database)
        with open_connection(self.target.operator(self.vault)) as connection:
            connection.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))

    def assert_workspace_removed(self):
        locator = self.root / "safety" / "prepared-core.dump.workspace.json"
        name = json.loads(locator.read_text())["database"]
        with open_connection(self.target.operator(self.vault)) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT oid FROM pg_database WHERE datname=%s", (name,)
                ).fetchone()
            )

    def _roundtrip(self, *, lost_ack=False):
        earlier = self.message("Synthetic message in pre-update backup")
        backup = self.create()
        with (self.directory / "core.dump").open("rb") as original_archive:
            before = hashlib.file_digest(original_archive, "sha256").hexdigest()
        current = self.schema_update()
        later = self.message("Synthetic message after update")
        record = self.prepare()
        self.assertEqual(record.intent.recovery.source, backup.revision)
        self.assertEqual(record.intent.recovery.target, current.admitted_revision)
        self.assertTrue(record.intent.recovery.prepared)
        self.assertNotEqual(
            record.intent.recovery.prepared_fingerprint_digest, backup.fingerprint.digest
        )
        self.assert_workspace_removed()
        if lost_ack:
            original = native_tools.PreparedNativeReplacement.replace

            def lost(prepared):
                original(prepared)
                raise RuntimeError("Synthetic lost acknowledgement")

            with (
                patch.object(native_tools.PreparedNativeReplacement, "replace", lost),
                self.assertRaisesRegex(RuntimeError, "Synthetic lost"),
            ):
                self.apply(record)
            with (
                patch.object(
                    native_tools.PreparedNativeReplacement,
                    "replace",
                    side_effect=AssertionError("Replacement replay"),
                ),
                patch.object(
                    PostgreSQLPersonalCoreRestoration,
                    "prepare_recovery",
                    side_effect=AssertionError("Preparation replay"),
                ),
            ):
                finished = self.reconcile(record)
        else:
            finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = select_core_storage(self.home, vault=self.vault)
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.history.current(), finished.admission)
            self.assertIsNotNone(session.branes.get_brane(earlier.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
            self.assertEqual(
                session._connection.execute(
                    "SELECT marker FROM recovery_probe WHERE id=%s", (earlier.message_id,)
                ).fetchone()["marker"],
                "prepared",
            )
        with (self.directory / "core.dump").open("rb") as archive:
            self.assertEqual(hashlib.file_digest(archive, "sha256").hexdigest(), before)
        self.message("Synthetic fresh write after schema recovery")
        self.assertEqual(self.reconcile(record), finished)

    def test_older_archive_restores_at_current_schema_and_revision(self):
        self._roundtrip()

    def test_lost_ack_reconciles_without_preparation_or_replacement_replay(self):
        self._roundtrip(lost_ack=True)

    def test_native_vector_search_survives_schema_forward_recovery(self):
        from branespace.data_layer.postgresql.runtime.provider import compose_core_storage
        from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext

        with open_connection(self.target.operator(self.vault)) as connection:
            connection.execute(
                sql.SQL("ALTER SCHEMA public OWNER TO {}").format(
                    sql.Identifier(self.target.operator_user)
                )
            )
            connection.execute(
                "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public VERSION '0.8.7'"
            )
        services = compose_core_storage(
            CoreStorageContext(
                self.selected.binding.admitted_revision, self.target.to_bytes(), self.vault
            )
        )
        self.provider, self.provisioner = (
            services.conversations,
            services.memory_native_vector_layouts,
        )
        request, items, _ = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        self.retain_initial(request, items)
        self.assertEqual({result.item for result in self.native_query(request, items)}, set(items))
        self._roundtrip()
        self.provider = select_core_storage(self.home, vault=self.vault).conversation_storage()
        self.assertEqual({result.item for result in self.native_query(request, items)}, set(items))

    def test_changed_prepared_bytes_refuse_before_replacement_entry(self):
        self.create()
        self.schema_update()
        record = self.prepare()
        with (self.root / "safety" / "prepared-core.dump").open("ab") as archive:
            archive.write(b"changed")
        with self.assertRaises(CoreStorageUnavailable):
            self.apply(record)
        self.assert_phase(record, "prepared")

    def test_unknown_route_refuses_before_safety_capture(self):
        self.create()
        current = self.schema_update()
        with (
            patch.object(migrations, "APPROVED_RECOVERY_SOURCES", ()),
            self.assertRaisesRegex(CoreStorageUnavailable, "no declared"),
        ):
            self.prepare()
        self.assertFalse((self.root / "safety").exists())
        self.assertEqual(select_core_storage(self.home, vault=self.vault).binding, current)

    def test_partial_transformation_retains_workspace_and_keeps_current_admission(self):
        self.create()
        current = self.schema_update()
        original = native_tools.run_forward_migrations

        def interrupted(connection, **kwargs):
            self.assertFalse(
                connection.execute(
                    "SELECT has_database_privilege(%s, current_database(), 'CONNECT') AS allowed",
                    (self.target.runtime_user,),
                ).fetchone()["allowed"]
            )
            original(connection, **kwargs)
            raise RuntimeError("Synthetic preparation interruption")

        with (
            patch.object(native_tools, "run_forward_migrations", interrupted),
            self.assertRaisesRegex(RuntimeError, "Synthetic preparation"),
        ):
            self.prepare()
        self.assertEqual(select_core_storage(self.home, vault=self.vault).binding, current)
        locator = self.root / "safety" / "prepared-core.dump.workspace.json"
        name = json.loads(locator.read_text())["database"]
        with open_connection(self.target.operator(self.vault)) as connection:
            self.assertIsNotNone(
                connection.execute(
                    "SELECT oid FROM pg_database WHERE datname=%s", (name,)
                ).fetchone()
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.prepare()
        self.message("Synthetic ordinary write after preparation refusal")

    def test_workspace_preserves_an_explicit_database_locale(self):
        from uuid import uuid4

        operator = self.target.operator(self.vault)
        source = replace(operator, database="locale_probe_" + uuid4().hex)
        with open_connection(operator) as admin:
            admin.execute(
                sql.SQL(
                    "CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8' "
                    "LOCALE_PROVIDER libc LC_COLLATE 'C' LC_CTYPE 'C'"
                ).format(sql.Identifier(source.database))
            )
            try:
                with (
                    open_connection(source, namespace_required=False) as control,
                    native_workspace(
                        source,
                        control,
                        deadline=time.monotonic() + 15,
                        record_path=self.root / "locale-workspace.json",
                    ) as workspace,
                ):
                    row = workspace._connection.execute(
                        "SELECT datcollate, datctype FROM pg_database "
                        "WHERE datname=current_database()"
                    ).fetchone()
                    self.assertEqual(row, dict(datcollate="C", datctype="C"))
            finally:
                admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(source.database)))

    def test_runtime_role_cannot_create_recovery_workspace(self):
        destination = self.target.runtime(self.vault)
        locator = self.root / "denied-workspace.json"
        with (
            open_connection(destination) as connection,
            self.assertRaisesRegex(CoreStorageUnavailable, "CREATEDB"),
            native_workspace(
                destination, connection, deadline=time.monotonic() + 10, record_path=locator
            ),
        ):
            self.fail("Runtime obtained native preparation authority")
        self.assertFalse(locator.exists())
