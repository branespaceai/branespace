"""Current-source Oracle recovery through Data Pump; no qualification profile repin."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from tests.integration.substrate.restore.oracle import test_core_storage as existing
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.oracle.test_record_lifecycle import disposable_profile


class OracleNativeRecompilationTests(unittest.TestCase):
    def test_unadmitted_invalid_objects_are_not_compiled(self):
        from branespace.data_layer.oracle.runtime import archive

        for kind, name in (("PACKAGE", "UNRELATED"), ("VIEW", "UNRELATED_VIEW")):
            with (
                self.subTest(kind=kind),
                patch.object(
                    archive, "rows", return_value=[{"object_type": kind, "object_name": name}]
                ),
                patch.object(archive, "execute") as execute,
                self.assertRaisesRegex(CoreStorageUnavailable, "not admitted"),
            ):
                archive.compile_recovered_schema(object(), lambda: None)
            execute.assert_not_called()

    def test_failed_native_recompilation_cannot_complete_recovery(self):
        from branespace.data_layer.oracle.runtime import archive

        invalid = [{"object_type": "TRIGGER", "object_name": "STILL_INVALID"}]
        with (
            patch.object(archive, "rows", return_value=invalid),
            patch.object(archive, "execute"),
            self.assertRaisesRegex(CoreStorageUnavailable, "could not be recompiled"),
        ):
            archive.compile_recovered_schema(object(), lambda: None)

    def test_lost_custody_prevents_native_recompilation(self):
        from branespace.data_layer.oracle.runtime import archive

        custody = Mock(side_effect=CoreStorageUnavailable("Synthetic lost custody"))
        with (
            patch.object(archive, "rows") as rows,
            patch.object(archive, "execute") as execute,
            self.assertRaisesRegex(CoreStorageUnavailable, "lost custody"),
        ):
            archive.compile_recovered_schema(object(), custody)
        rows.assert_not_called()
        execute.assert_not_called()

    def test_workspace_readiness_refreshes_only_reads_including_dynamic_tables(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        import oracledb

        from branespace.data_layer.oracle.database import migrations
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        started, closed = [], []

        @contextmanager
        def snapshot():
            self.assertEqual(len(started), len(closed))
            started.append(1)
            try:
                yield
            finally:
                closed.append(1)

        connection = SimpleNamespace(call_timeout=5000)
        stale = oracledb.DatabaseError(SimpleNamespace(code=1466))
        with (
            patch.object(OracleUnitOfWork, "read_snapshot", side_effect=snapshot),
            patch.object(migrations, "rows", side_effect=[[], stale, [], []]) as reads,
            patch.object(migrations, "execute") as writes,
            patch.object(migrations.time, "sleep"),
        ):
            migrations.require_readable_schema_after_ddl(
                connection,
                require_custody=lambda: None,
                tables=("CORE_STORAGE_IDENTITY", "PLUGIN_DYNAMIC_TABLE"),
            )
        self.assertEqual((len(started), len(closed)), (2, 2))
        self.assertEqual(reads.call_args_list[:2], reads.call_args_list[2:])
        self.assertIn("PLUGIN_DYNAMIC_TABLE", reads.call_args_list[1].args[1])
        self.assertEqual(connection.call_timeout, 5000)
        writes.assert_not_called()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"),
    "requires a disposable Data Pump directory",
)
class OracleNativeDataPumpTests(OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        disposable_profile(self)

    def prepare(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        return history, namespace, namespace.drain()

    def test_exact_archive_custody_and_once_only_replacement(self):
        existing.OracleNativeRecoveryTests.test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once(
            self
        )

    def test_restoration_history_and_no_replay(self):
        existing.OracleNativeRecoveryTests.test_replacement_publishes_new_history_and_never_replays_newer_work(
            self
        )

    def test_message_cardinality_and_maintenance_triggers_survive_native_replacement(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.runtime.archive import prepare_replacement
        from tests.integration.relevance.performance.message_cardinality import (
            verify_native_projection,
        )

        verify_native_projection(
            self,
            dialect="oracle",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        statement = "SELECT eligible_count,projection_revision FROM conversation_relevance_state"
        with open_connection(self.operator) as connection:
            before = row(connection, statement)
        history, namespace, departed = self.prepare()
        path, backup = self.capture(history, namespace, departed)
        with open_connection(self.operator) as connection:
            execute(connection, "UPDATE conversation_relevance_messages SET eligible=0")
            connection.commit()
            self.assertEqual(row(connection, statement)["eligible_count"], 0)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared,
        ):
            self.assertEqual(prepared.replace(), backup.fingerprint)
        with open_connection(self.runtime) as connection:
            self.assertEqual(row(connection, statement), before)
            execute(connection, "UPDATE conversation_relevance_messages SET eligible=0")
            changed = row(connection, statement)
            self.assertEqual(changed["eligible_count"], 0)
            self.assertEqual(changed["projection_revision"], before["projection_revision"] + 3)
            connection.rollback()
            self.assertEqual(row(connection, statement), before)

    def test_fact_heads_and_routines_survive_native_replacement(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, rows
        from branespace.data_layer.oracle.runtime.archive import prepare_replacement
        from branespace.kernel.domain.governance.scoped_permissions import (
            scoped_authority_scope_digest,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        provider = self.provider()
        payload = {"schema_version": 1, "synthetic": "retained-head-restore"}
        with provider.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant_in_current_transaction(
                caller_plugin_id="test.heads.restore",
                capability_name="test.heads.read",
                risk_class="low",
                authority_scope_schema_id="test.heads.scope.v1",
                authority_scope=payload,
                authority_scope_digest=scoped_authority_scope_digest(payload),
                scope=scope,
                actor_id="fixture",
            )

        from types import SimpleNamespace

        from tests.integration.relevance.performance.test_native_operation_current import (
            NativeCurrentContract,
        )

        projection = SimpleNamespace(provider=provider)
        projection.permission = lambda session: NativeCurrentContract.permission(
            projection, session
        )
        NativeCurrentContract.arrange_current(projection)

        def heads(connection):
            return tuple(
                rows(connection, "SELECT * FROM " + table + order)
                for table, order in (
                    ("local_identity_fact_state", ""),
                    ("scoped_grant_invalid_state", ""),
                    ("scoped_grant_fact_state", " ORDER BY coordinate_key"),
                )
            ) + (
                rows(
                    connection,
                    "SELECT job_id,source_coordinate_key FROM "
                    "relevance_host_projection_coordination ORDER BY job_id",
                ),
            )

        with open_connection(self.operator) as connection:
            before = heads(connection)
        history, namespace, departed = self.prepare()
        path, backup = self.capture(history, namespace, departed)
        with open_connection(self.operator) as connection:
            execute(connection, "UPDATE scoped_permission_grants SET granted_at=granted_at")
            execute(
                connection,
                "UPDATE branes SET created_at=created_at WHERE id=:1",
                (identity.principal_id,),
            )
            connection.commit()
            self.assertNotEqual(heads(connection), before)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared,
        ):
            self.assertEqual(prepared.replace(), backup.fingerprint)
        with open_connection(self.runtime) as connection:
            self.assertEqual(heads(connection), before)
            self.assertIsNotNone(
                rows(
                    connection,
                    "SELECT scoped_fact_coordinate(caller_plugin_id,capability_name,risk_class,"
                    "authority_scope_schema_id,authority_scope_digest) AS k FROM scoped_grant_fact_state",
                )[0]["k"]
            )
            self.assertEqual(
                rows(
                    connection,
                    "SELECT projection_source_coordinate(source_authority_id,source_corpus_id,"
                    "JSON_VALUE(authorization_json,'$.source_plugin_id.stringOnly()' RETURNING CLOB)) AS k "
                    "FROM relevance_host_projection_coordination",
                )[0]["k"],
                before[3][0]["source_coordinate_key"],
            )
            execute(
                connection,
                "UPDATE relevance_host_projection_coordination SET updated_at=updated_at",
            )
            self.assertEqual(heads(connection)[3], before[3])
            execute(connection, "UPDATE scoped_permission_grants SET granted_at=granted_at")
            self.assertGreater(heads(connection)[2][0]["revision"], before[2][0]["revision"])
            execute(
                connection,
                "UPDATE branes SET created_at=created_at WHERE id=:1",
                (identity.principal_id,),
            )
            self.assertGreater(heads(connection)[0][0]["revision"], before[0][0]["revision"])
            connection.rollback()
            self.assertEqual(heads(connection), before)

    def test_settings_heads_survive_native_replacement(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.runtime.archive import prepare_replacement

        with self.provider().session() as session, session.transaction():
            session.settings.upsert(
                plugin_id="test.settings.restore",
                plugin_version="1.0.0",
                manifest_digest="sha256:" + "a" * 64,
                revision="restore-r1",
                settings={"value": 1},
            )
        statement = "SELECT coordinate_key,revision FROM settings_fact_state"
        with open_connection(self.operator) as connection:
            before = row(connection, statement)
        history, namespace, departed = self.prepare()
        path, backup = self.capture(history, namespace, departed)
        with open_connection(self.operator) as connection:
            execute(connection, "UPDATE settings SET updated_at=updated_at")
            connection.commit()
            self.assertGreater(row(connection, statement)["revision"], before["revision"])
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared,
        ):
            self.assertEqual(prepared.replace(), backup.fingerprint)
        with open_connection(self.runtime) as connection:
            self.assertEqual(row(connection, statement), before)
            execute(connection, "UPDATE settings SET updated_at=updated_at")
            self.assertGreater(row(connection, statement)["revision"], before["revision"])
            connection.rollback()
            self.assertEqual(row(connection, statement), before)

    def test_entered_unknown_replacement_stays_closed(self):
        existing.OracleNativeRecoveryTests.test_unknown_native_replacement_cannot_retry_or_reopen(
            self
        )

    def capture(self, history, namespace, departed):
        from branespace.data_layer.oracle.runtime.archive import export_core

        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            return path, export_core(snapshot, path)

    def test_completed_replacement_is_inspected_without_replay(self):
        from branespace.data_layer.oracle.runtime import archive

        history, namespace, departed = self.prepare()
        path, backup = self.capture(history, namespace, departed)
        from branespace.data_layer.oracle.runtime.restoration import OracleRestoreLease

        uncertain = []

        def lose(lease, fingerprint, **options):
            uncertain.append(fingerprint)
            raise TimeoutError("synthetic lost acknowledgement after database replacement")

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared,
            patch.object(OracleRestoreLease, "confirm_replacement", lose),
            self.assertRaises(archive.NativeRestoreOutcomeUnknown),
        ):
            prepared.replace()
        self.assertEqual(len(uncertain), 1)
        with (
            namespace.restoration(
                expected_history=history, departed=departed, recovery=True
            ) as lease,
            patch.object(
                archive._Pump, "run", side_effect=AssertionError("inspection repeated replacement")
            ),
        ):
            self.assertEqual(
                lease.confirm_replacement(backup.fingerprint, timeout=300), backup.fingerprint
            )
        self.assertEqual(namespace.inspect()[1], "draining")
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()

    def test_failed_export_cleans_only_its_readonly_job_and_preserves_source(self):
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.runtime import archive

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "failed.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            before = snapshot.fingerprint()
            with (
                patch.object(
                    archive._Pump, "wait", side_effect=TimeoutError("synthetic export interruption")
                ),
                self.assertRaises((CoreStorageUnavailable, TimeoutError)),
            ):
                archive.export_core(snapshot, path)
            self.assertEqual(
                row(snapshot._connection, "SELECT COUNT(*) AS n FROM user_datapump_jobs"), {"n": 0}
            )
            self.assertEqual(snapshot.fingerprint(), before)
            pump = archive._pump_for(lease, snapshot._connection, snapshot._deadline)
            self.assertFalse(pump.exists(archive._job(before, "E").lower() + ".dmp"))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"), "requires disposable Oracle Data Pump"
)
class OracleSchemaRecoveryTests(unittest.TestCase):
    from tests.integration.substrate.restore.oracle.test_personal_backup import (
        OraclePersonalRestoreTests as _personal,
    )

    setUp = _personal.setUp
    select = _personal.select
    create = _personal.create
    later_message = _personal.later_message
    apply = _personal.apply
    reconcile = _personal.reconcile
    assert_phase = _personal.assert_phase

    def prepare(self):
        try:
            return self._personal.prepare(self)
        except Exception as failure:
            # Only this disposable fixture's schema definitions are inspected.
            # Preserve the native reason before teardown removes its workspace.
            import json
            import traceback

            from branespace.data_layer.oracle.database.statements import rows

            causes = []
            cause = failure
            seen = set()
            while cause is not None and id(cause) not in seen:
                seen.add(id(cause))
                causes.append(
                    {
                        "exception": type(cause).__name__,
                        "frames": [
                            {
                                "file": Path(frame.filename).name,
                                "function": frame.name,
                                "line": frame.lineno,
                            }
                            for frame in traceback.extract_tb(cause.__traceback__)
                        ],
                    }
                )
                cause = cause.__cause__ or cause.__context__
            try:
                with self.native.admin() as connection:
                    objects = rows(
                        connection,
                        "SELECT object_name,object_type,status FROM dba_objects "
                        "WHERE owner=:owner AND (status<>'VALID' OR object_type NOT IN "
                        "('TABLE','INDEX','SEQUENCE','TRIGGER','LOB','VIEW')) "
                        "ORDER BY object_type,object_name",
                        {"owner": self.workspace()},
                    )
                    errors = rows(
                        connection,
                        "SELECT name,type,line,position,message_number,attribute,text "
                        "FROM dba_errors WHERE owner=:owner ORDER BY name,sequence",
                        {"owner": self.workspace()},
                    )
                print(
                    "ORACLE_RECOVERY_DIAGNOSTICS "
                    + json.dumps(
                        {"invalid_objects": objects, "compiler_errors": errors, "causes": causes}
                    ),
                    flush=True,
                )
            except Exception as diagnostic_error:
                print(
                    "ORACLE_RECOVERY_DIAGNOSTICS_UNAVAILABLE " + type(diagnostic_error).__name__,
                    flush=True,
                )
            raise

    def workspace(self):
        from branespace.data_layer.oracle.runtime.personal import recovery_namespace

        return recovery_namespace(self.operator.namespace)

    def provision_workspace(self):
        name = self.workspace()
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"CREATE USER {name} NO AUTHENTICATION DEFAULT TABLESPACE USERS QUOTA 256M ON USERS"
            )
            self.native.created_users.append(name)
            cursor.execute(
                "GRANT CREATE SESSION,CREATE TABLE,CREATE VIEW,CREATE TRIGGER,"
                f"CREATE SEQUENCE,CREATE PROCEDURE TO {name}"
            )
            cursor.execute(f"GRANT EXECUTE ON SYS.DBMS_CRYPTO TO {name}")
            cursor.execute(f"GRANT EXECUTE ON SYS.DBMS_LOCK TO {name}")
            cursor.execute(f"GRANT EXECUTE ON SYS.DBMS_FLASHBACK TO {name}")
            cursor.execute(
                f"GRANT READ,WRITE ON DIRECTORY {self.operator.backup_directory} TO {name}"
            )
            cursor.execute(
                f"ALTER USER {name} GRANT CONNECT THROUGH {self.operator.user} WITH NO ROLES"
            )

    def test_workspace_rejects_extra_authority_and_existing_objects(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.runtime.personal import recovery_workspace

        self.provision_workspace()
        with recovery_workspace(self.operator, self.runtime) as (_, connection, require_current):
            require_current()
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute("GRANT CREATE ANY TABLE TO " + self.workspace())
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "limited proxy"),
            recovery_workspace(self.operator, self.runtime),
        ):
            self.fail("Broad authority admitted")
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute("REVOKE CREATE ANY TABLE FROM " + self.workspace())
        with recovery_workspace(self.operator, self.runtime) as (_, connection, _):
            execute(connection, "CREATE TABLE retained_partial (id NUMBER PRIMARY KEY)")
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "not empty"),
            recovery_workspace(self.operator, self.runtime),
        ):
            self.fail("Partial workspace adopted")

    def schema_update(self, *, before_update=None):
        import json
        from dataclasses import replace

        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )
        from branespace.app.runtime.storage.selection import admitted_provider
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.data_layer.oracle.database import catalog, migrations, schema
        from branespace.data_layer.oracle.database.change_tracking import _trigger
        from branespace.data_layer.oracle.runtime import personal, provider_selection
        from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

        source_profile = json.loads(
            catalog.resources.files("branespace.data_layer.oracle.database")
            .joinpath("fingerprint_profile.json")
            .read_text()
        )
        source = migrations.load_migrations()
        added = migrations.OracleMigration(
            "9999.0001",
            "recovery-marker",
            "BEGIN EXECUTE IMMEDIATE 'ALTER TABLE branes ADD recovery_marker "
            "VARCHAR2(16 BYTE) DEFAULT ''prepared'' NOT NULL'; "
            f"EXECUTE IMMEDIATE 'ALTER TRIGGER {_trigger('BRANES')} COMPILE'; END;",
        )
        target = (*source, added)
        for module in (migrations, schema, personal, provider_selection):
            self.enterContext(patch.object(module, "load_migrations", return_value=target))
        candidate = replace(admitted_provider(engine="oracle"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "oracle")
            return candidate

        provider.__wrapped__ = provider
        self.enterContext(
            patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider)
        )
        declaration = migrations.OracleRecoverySource(
            source_profile["migration_digest"],
            source_profile["catalog_digest"],
            tuple(source_profile["tables"]),
            (CoreStorageMigration(added.version, added.name, added.checksum),),
        )
        self.enterContext(patch.object(migrations, "APPROVED_RECOVERY_SOURCES", (declaration,)))
        self.enterContext(
            patch.object(personal, "APPROVED_NORMAL_UPDATE_MIGRATIONS", declaration.transformations)
        )
        if before_update is not None:
            before_update(candidate)
        with personal_storage_maintenance(self.home) as custody:
            updated = maintain_selected_core_under_maintenance(
                self.home, custody=custody, vault=self.vault
            )
        self.assertEqual(updated.applied_count, 1)
        disposable_profile(self)
        return self.select().binding

    def update_scope(self, candidate):
        from dataclasses import replace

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
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        original = self.selected.binding
        captured = []

        def capture(candidate):
            scope = self.update_scope(candidate)
            with personal_storage_maintenance(self.home) as custody:
                captured.append(
                    capture_selected_core_update_backup(
                        home=self.home,
                        custody=custody,
                        expected=scope,
                        directory=self.directory,
                        admission_directory=self.external,
                        native_tool_directory=None,
                        vault=self.vault,
                    )
                )
            self.assertEqual(captured[0].revision, original.admitted_revision)
            self.assertEqual(
                captured[0].fingerprint.migration_digest, scope.storage.applied_migration_digest
            )

        self.provision_workspace()
        current = self.schema_update(before_update=capture)
        later = self.later_message()
        finished = self.apply(self.prepare())
        self.assertEqual(finished.phase, "settled")
        selected = self.select()
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.later_message()

    def test_pre_update_inspection_rejects_undeclared_route_and_changed_native_schema(self):
        from branespace.app.runtime.custody.storage import inspect_selected_core_update_backup
        from branespace.data_layer.oracle.database import migrations
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.runtime.personal import backup_for_update

        def inspect(candidate):
            scope = self.update_scope(candidate)
            with (
                patch.object(migrations, "APPROVED_RECOVERY_SOURCES", ()),
                self.assertRaisesRegex(CoreStorageUnavailable, "no declared"),
            ):
                inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            with self.assertRaises(CoreStorageUnavailable):
                backup_for_update(self.operator, self.runtime, scope.storage.before, scope.storage)
            with open_connection(self.operator, maintenance=True) as connection:
                execute(connection, "CREATE VIEW unreviewed_backup_view AS SELECT id FROM branes")
                try:
                    with self.assertRaises(CoreStorageUnavailable):
                        inspect_selected_core_update_backup(
                            self.home, expected=scope, vault=self.vault
                        )
                finally:
                    execute(connection, "DROP VIEW unreviewed_backup_view")
            inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            self.assertFalse(self.directory.exists())
            self.assertFalse(self.external.exists())

        self.provision_workspace()
        self.schema_update(before_update=inspect)

    def _roundtrip(self, *, lost_ack=False):
        import hashlib
        from dataclasses import replace

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.runtime import archive
        from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
        from branespace.data_layer.oracle.runtime.restoration import OraclePersonalCoreRestoration

        backup = self.create()
        with (self.directory / "core.dump").open("rb") as stream:
            before = hashlib.file_digest(stream, "sha256").hexdigest()
        print("ORACLE_SOURCE_NATIVE_BACKUP_CAPTURED", flush=True)
        current = self.schema_update()
        self.provision_workspace()
        later = self.later_message()
        print("ORACLE_CURRENT_SCHEMA_SELECTED", flush=True)
        record = self.prepare()
        print("ORACLE_EARLIER_NATIVE_BACKUP_PREPARED", flush=True)
        self.assertTrue(record.intent.recovery.prepared)
        self.assertEqual(record.intent.recovery.source, backup.revision)
        self.assertEqual(record.intent.recovery.target, current.admitted_revision)
        self.assertNotEqual(
            record.intent.recovery.prepared_fingerprint_digest, backup.fingerprint.digest
        )
        workspace = replace(
            self.operator,
            user=self.workspace(),
            namespace=self.workspace(),
            proxy_user=self.operator.user,
        )
        with open_connection(workspace, namespace_required=False) as connection:
            self.assertEqual(row(connection, "SELECT COUNT(*) AS n FROM user_objects"), {"n": 0})
        if lost_ack:
            original = archive.PreparedNativeReplacement.replace

            def lost(prepared):
                original(prepared)
                raise RuntimeError("Synthetic lost native acknowledgement")

            with (
                patch.object(archive.PreparedNativeReplacement, "replace", lost),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.apply(record)
            self.assert_phase(record, "entered")
            with (
                patch.object(archive._Pump, "run", side_effect=AssertionError("Replay")),
                patch.object(
                    OraclePersonalCoreRestoration,
                    "prepare_recovery",
                    side_effect=AssertionError("Prepare replay"),
                ),
            ):
                finished = self.reconcile(record)
        else:
            finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = self.select()
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.history.current(), finished.admission)
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            self.assertEqual(
                row(connection, "SELECT recovery_marker FROM branes FETCH FIRST 1 ROW ONLY")[
                    "recovery_marker"
                ],
                "prepared",
            )
        with (self.directory / "core.dump").open("rb") as stream:
            self.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), before)
        self.later_message()
        self.assertEqual(self.reconcile(record), finished)

    def test_earlier_native_backup_restores_at_current_schema_and_revision(self):
        self._roundtrip()

    def test_prepared_recovery_reconciles_lost_ack_without_replay(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.oracle.extensions.record_preparation import (
            OracleRecordSchemaMaintenance,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from tests.integration.substrate.restore.oracle.test_record_fields import (
            OracleNativeRecordFieldFixture,
        )
        from tests.integration.substrate.restore.oracle.test_vector_archive import (
            OracleVectorArchiveTests,
        )
        from tests.unit.extensions.test_native_record_fields import (
            PLUGIN,
            record_declaration,
            sample_document,
        )

        self.layout = compile_record_layout(PLUGIN, record_declaration())
        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (self.layout.declaration,)
        )
        OracleRecordSchemaMaintenance(
            self.operator, self.runtime, self.selected.binding.admitted_revision
        ).prepare(self.request)
        self.storage = self.selected.conversation_storage()
        with self.storage.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            self.principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        document = sample_document()
        version = OracleNativeRecordFieldFixture.publish(self, document)
        vectors = OracleVectorArchiveTests._publish_vectors(self, self.storage)
        self._roundtrip(lost_ack=True)
        self.storage = self.select().conversation_storage()
        self.assertEqual(dict(OracleNativeRecordFieldFixture.read(self, version)), document)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for job, vector in vectors:
                self.assertEqual(session.message_vectors.read_page(job_id=job), (vector,))
        # Restored runtime grants must support new records as well as old reads.
        later = OracleNativeRecordFieldFixture.publish(self, document)
        self.assertEqual(dict(OracleNativeRecordFieldFixture.read(self, later)), document)


class OracleRecoveryCatalogTests(unittest.TestCase):
    def test_schema_recovery_requires_a_unique_explicit_route_and_exact_transformations(self):
        from dataclasses import replace

        from branespace.data_layer.oracle.database import migrations as native
        from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

        source = (
            native.OracleMigration("0001.0001", "source", "CREATE TABLE fixture (id NUMBER)"),
        )
        added = native.OracleMigration("0002.0001", "target", "ALTER TABLE fixture ADD title CLOB")
        target = (*source, added)
        declaration = native.OracleRecoverySource(
            native.manifest_digest(source),
            "a" * 64,
            ("FIXTURE",),
            (CoreStorageMigration(added.version, added.name, added.checksum),),
        )
        with patch.object(native, "load_migrations", return_value=target):
            for invalid in (
                (),
                (declaration, declaration),
                (replace(declaration, transformations=()),),
            ):
                with (
                    self.subTest(routes=len(invalid)),
                    patch.object(native, "APPROVED_RECOVERY_SOURCES", invalid),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    native.forward_recovery_catalog(declaration.migration_digest)
            with patch.object(native, "APPROVED_RECOVERY_SOURCES", (declaration,)):
                route = native.forward_recovery_catalog(declaration.migration_digest)
                self.assertEqual(route.source, source)
                self.assertEqual(route.target, target)
                self.assertEqual(route.declaration, declaration)
                for changed in (
                    (
                        replace(source[0], source="CREATE TABLE fixture (id NUMBER, extra CLOB)"),
                        added,
                    ),
                    (*source, replace(added, source="ALTER TABLE fixture ADD changed CLOB")),
                ):
                    with (
                        patch.object(native, "load_migrations", return_value=changed),
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        native.forward_recovery_catalog(declaration.migration_digest)
