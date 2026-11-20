"""MySQL composition/history contracts and native same-deployment replacement."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.conversations.test_private_conversation_storage import (
    ResourceOwnershipEvidenceContract,
)
from tests.integration.substrate.restore.contracts.sessions import HistorySessionContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED, initialize_fixture


class MySQLHistoryCompositionTests(HistorySessionContract, MySQLRestoreFixture):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLRuntimeResourceTests(unittest.TestCase):
    def test_selected_runtime_reuses_native_profiles_and_retires_views(self):
        import pymysql

        from branespace.data_layer.mysql.agents.composition.provider import (
            MySQLConversationProofProvider,
        )
        from branespace.data_layer.mysql.database.connection import SESSION_SQL_MODE
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.extensions.composition import (
            MySQLPluginConfigurationProofProvider,
        )
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStorageRevision,
        )

        native = initialize_fixture(self)
        password_reads = Mock(wraps=native.runtime.password)
        native = replace(native, runtime=replace(native.runtime, password=password_reads))
        revision = CoreStorageRevision(
            native.identity, 1, "1" * 64, native.identity.bootstrap_digest
        )
        history = CoreHistoryAdmission(native.identity, native.identity.history_id)
        resources = MySQLRuntimeConnections(
            native.runtime, expected_revision=revision, expected_history=history
        )
        self.addCleanup(resources.close)
        provider = MySQLConversationProofProvider(
            native.runtime,
            native.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            resources=resources,
        )
        configuration = MySQLPluginConfigurationProofProvider(
            native.runtime,
            native.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            resources=resources,
        )
        key = dict(scope_type="test", scope_id="runtime_resources", key="value")
        lock_name = "brane_resources_" + uuid4().hex
        with patch.object(pymysql, "connect", wraps=pymysql.connect) as opened:
            for changes in (
                {"expected_revision": replace(revision, revision=2)},
                {"expected_history": None},
            ):
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    replace(provider, **changes).session(readonly=True),
                ):
                    self.fail("Changed configured pins reached native MySQL")
            opened.assert_not_called()
            password_reads.assert_not_called()
            with provider.session(readonly=True) as first, first.read_snapshot():
                first_identity = row(first._connection, "SELECT CONNECTION_ID() AS value")["value"]
                old_repository = first.conversations
                old_method = first._connection.get_autocommit
                cursor = first._connection.cursor()
                cursor.execute("SELECT 1 UNION ALL SELECT 2")
                self.assertEqual(next(cursor), (1,))
                old_fetch = cursor.fetchone
            with provider.session(readonly=True) as second, second.read_snapshot():
                self.assertEqual(
                    row(second._connection, "SELECT CONNECTION_ID() AS value")["value"],
                    first_identity,
                )
                for old_action in (
                    old_method,
                    old_fetch,
                    lambda: old_repository.corpus_revision_watermarks(
                        event_types=("test.changed",),
                        feedback_event_type="test.feedback",
                        projection_job_type="test.projection",
                    ),
                ):
                    with self.assertRaises(TransactionScopeError):
                        old_action()
            self.assertEqual(opened.call_count, 1)
            with provider.session() as writer, writer.transaction():
                writer.settings_registry.set_value(**key, value={"revision": 1})
            with configuration.session(readonly=True) as reader, reader.read_snapshot():
                self.assertEqual(reader.settings_registry.get(**key).value["revision"], 1)
            confirmation = provider.preparation_reader()
            self.addCleanup(confirmation.close)
            confirmation.restrict_to_current_admission()
            for _ in range(2):
                self.assertEqual(confirmation.observe_current().history.identity, native.identity)
                self.assertIsNone(confirmation._connection)
                self.assertEqual(resources._owner.state().active, 0)
            self.assertEqual(opened.call_count, 3)
            with provider.session(readonly=True) as dirty:
                execute(dirty._connection, "SET @brane_resource_probe = 7")
                execute(dirty._connection, "SET SESSION time_zone = '+03:00'")
                self.assertEqual(
                    row(dirty._connection, "SELECT GET_LOCK(%s, 0) AS value", (lock_name,))[
                        "value"
                    ],
                    1,
                )
            with provider.session(readonly=True) as clean:
                state = row(
                    clean._connection,
                    "SELECT CONNECTION_ID() AS connection_id, @brane_resource_probe AS probe, "
                    "@@session.time_zone AS time_zone, @@session.sql_mode AS sql_mode, "
                    "IS_FREE_LOCK(%s) AS lock_free",
                    (lock_name,),
                )
                self.assertEqual(state["connection_id"], first_identity)
                self.assertIsNone(state["probe"])
                self.assertEqual(state["time_zone"], "+00:00")
                self.assertEqual(
                    set(state["sql_mode"].split(",")), set(SESSION_SQL_MODE.split(","))
                )
                self.assertEqual(state["lock_free"], 1)
            self.assertEqual(opened.call_count, 3)
            resources.close()
            self.assertEqual(resources._owner.state().owned, 0)


class MySQLNativeRecoveryTests(MySQLRestoreFixture):
    def test_service_custody_admits_and_closes_from_other_threads(self):
        from concurrent.futures import ThreadPoolExecutor

        service = self.namespace.start_service()
        self.addCleanup(service.close)

        def admitted():
            with (
                self.provider().session() as session,
                service.admission(session),
                session.transaction() as scope,
            ):
                service.validate_transaction(session, scope)
                return session.events.head_sequence()

        with ThreadPoolExecutor(max_workers=1) as caller:
            self.assertGreaterEqual(caller.submit(admitted).result(), 0)
            caller.submit(service.close).result()
            with self.assertRaises(NamespaceAdmissionError):
                caller.submit(admitted).result()
        replacement = self.namespace.start_service()
        self.addCleanup(replacement.close)
        self.assertGreater(replacement.stamp.generation, service.stamp.generation)

    def prepare(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        return history, namespace, namespace.drain()

    def test_catalog_and_snapshot_are_complete_exact_and_lifetime_bound(self):
        from branespace.data_layer.mysql.database.catalog import require_catalog
        from branespace.data_layer.mysql.database.connection import _SUBSTRATE_TABLES

        history, namespace, departed = self.prepare()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            catalog = require_catalog(
                snapshot._connection, transactions=snapshot._transactions, runtime=self.runtime
            )
            first = snapshot.fingerprint()
            self.assertEqual(first, snapshot.fingerprint())
            self.assertEqual({name for name, _ in first.table_counts}, _SUBSTRATE_TABLES)
            self.assertEqual(len(catalog["tables"]), len(_SUBSTRATE_TABLES))
            self.assert_invoker_commands(catalog)
            with self.assertRaises(NamespaceAdmissionError):
                namespace.start_service()
        with self.assertRaises((NamespaceAdmissionError, CoreStorageUnavailable)):
            snapshot.fingerprint()

    def test_duplicate_service_drain_and_current_writer_authority(self):
        first = self.namespace.start_service()
        self.addCleanup(first.close)
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()
        with self.provider().session() as session, first.admission(session):
            self.namespace.drain()
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("DDL overtook an admitted disclosure")
            with session.transaction() as scope, self.assertRaises(NamespaceAdmissionError):
                first.validate_transaction(session, scope)
        first.close()
        self.namespace.resume_after_drain()
        second = self.namespace.start_service()
        self.addCleanup(second.close)
        self.assertGreater(second.stamp.generation, first.stamp.generation)

    def test_runtime_privileges_exclude_operator_tables_and_ddl(self):
        import pymysql

        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.runtime.privileges import require_runtime_privileges

        with self.provider().session() as session:
            require_runtime_privileges(session._connection, self.runtime)
            for statement in (
                "CREATE TABLE runtime_ddl (id BIGINT)",
                "DELETE FROM managed_namespace_history",
                "UPDATE core_storage_identity SET singleton=singleton",
                "DELETE FROM events",
            ):
                with self.subTest(statement=statement), self.assertRaises(pymysql.MySQLError):
                    execute(session._connection, statement)
                session._connection.rollback()
        with (
            self.provider().session(readonly=True) as session,
            self.assertRaises(TransactionScopeError),
            session.transaction(),
        ):
            self.fail("read-only session acquired a writer")

    def test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once(self):
        from branespace.data_layer.mysql.runtime.archive import export_core, prepare_replacement

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, path)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with (
                self.assertRaises(CoreStorageUnavailable),
                prepare_replacement(
                    lease,
                    archive_path=path,
                    expected_archive_digest="0" * 64,
                    expected_fingerprint=artifact.fingerprint,
                ),
            ):
                self.fail("a corrupt archive was prepared")
            with prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                path.write_bytes(b"replaced after preparation")
                self.assertEqual(prepared.replace(), artifact.fingerprint)
                with self.assertRaises(CoreStorageUnavailable):
                    prepared.replace()
        self.assertEqual(namespace.inspect()[1], "draining")

    def test_replacement_publishes_new_history_and_never_replays_newer_work(self):
        from branespace.data_layer.mysql.runtime.restoration import MySQLManagedStorageRestoration

        history = self.enroll()
        provider = self.provider(history)
        key = dict(scope_type="test", scope_id="restore", key="document")
        with provider.session() as session, session.transaction():
            session.settings_registry.set_value(
                **key, value={"body": "Unicode 🧠", "empty": "", "missing": None}
            )
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        restoration = MySQLManagedStorageRestoration(
            self.operator, self.runtime, self.revision, expected_history=history
        )
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=home / "backup",
        ) as backup:
            self.assertEqual(backup.object_roster, ())
        namespace.resume_after_drain()
        with provider.session() as session, session.transaction():
            session.settings_registry.set_value(**key, value={"body": "newer"})
            newer = session.events.append(
                event_type="test.newer.fact",
                actor_id=None,
                source="test",
                payload={"value": "not replayed"},
            )
        departed = namespace.drain()
        boundary = (
            backup.fingerprint.history.history_id,
            backup.fingerprint.event_id,
            backup.fingerprint.event_sequence,
        )
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=home / "safety",
            boundary=boundary,
        ) as current:
            retention = current.retention
        transition = replace(
            self.transition(history, departed),
            backup_event_id=backup.fingerprint.event_id,
            backup_event_sequence=backup.fingerprint.event_sequence,
            backup_digest=backup.archive_digest,
            fingerprint_digest=backup.fingerprint.digest,
            tail_digest=retention.tail_digest,
            review_digest=retention.review_digest,
            exclusions_digest=retention.exclusions_digest,
        )
        with restoration.restoration(expected_history=history, departed=departed) as lease:
            with lease.prepare_replacement(
                native_tool_directory=None,
                archive_path=home / "backup",
                archive_digest=backup.archive_digest,
                fingerprint=backup.fingerprint,
                tool_version=backup.tool_version,
            ) as prepared:
                self.assertEqual(prepared.replace(), backup.fingerprint)
            admission = lease.publish_history(transition, retention)
        restoration.verify_publication(admission, retention)
        stamp = restoration.finish_restoration(transition, admission)
        self.assertEqual(stamp.history_id, transition.history_id)
        with self.provider(admission).session() as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(newer.id))
            self.assertEqual(session.settings_registry.get(**key).value["body"], "Unicode 🧠")
            self.assertEqual(session.history.current(), admission)
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("old history reopened after restoration")

    def test_unknown_native_replacement_cannot_retry_or_reopen(self):
        self._unknown_replacement(after_native=False)

    def test_completed_native_restore_with_lost_ack_is_inspected_without_replay(self):
        self._unknown_replacement(after_native=True)

    def _unknown_replacement(self, *, after_native):
        from branespace.data_layer.mysql.runtime import archive

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
        ):
            run = archive.MySQLTools._run
            calls = []

            def lose_acknowledgement(tools, kind, arguments, **kwargs):
                calls.append(kind)
                if after_native:
                    run(tools, kind, arguments, **kwargs)
                raise OSError("synthetic native acknowledgement loss")

            with (
                patch.object(
                    archive.MySQLTools, "_run", autospec=True, side_effect=lose_acknowledgement
                ),
                self.assertRaises(archive.NativeRestoreOutcomeUnknown),
            ):
                prepared.replace()
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
            self.assertEqual(calls, ["mysql"])
        # Complete native replacement restores the backup's closed drain state;
        # before replacement, the current migration state remains. Neither is READY.
        self.assertEqual(namespace.inspect()[1], "draining" if after_native else "migrating")
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()
        if after_native:
            with (
                patch.object(archive.MySQLTools, "_run", side_effect=AssertionError("replay")),
                namespace.restoration(
                    expected_history=history, departed=departed, recovery=True
                ) as recovered,
            ):
                self.assertEqual(
                    recovered.confirm_replacement(artifact.fingerprint), artifact.fingerprint
                )

    def test_schema_drift_is_refused_without_adopting_a_new_profile(self):
        from branespace.data_layer.mysql.database.catalog import require_catalog
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute

        with open_connection(self.operator) as connection:
            require_catalog(connection)
            execute(connection, "CREATE TABLE unrelated_data (id BIGINT PRIMARY KEY)")
            with self.assertRaises(CoreStorageUnavailable):
                require_catalog(connection)


class MySQLResourceOwnershipTests(ResourceOwnershipEvidenceContract, MySQLRestoreFixture):
    pass


class MySQLSettingsRevisionTests(MySQLRestoreFixture):
    @staticmethod
    def coordinate(value="settings-α😀"):
        from branespace.data_layer.mysql.substrate.settings import _key

        return _key(("fixture", value, "document"))

    @classmethod
    def source(cls, connection, value="settings-α😀"):
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.substrate.settings import _key

        execute(
            connection,
            "INSERT INTO settings(coordinate_key,scope_key,document_key,scope_type,scope_id,setting_key,value_json) "
            "VALUES(%s,%s,%s,'fixture',%s,'document','{}')",
            (cls.coordinate(value), _key(("fixture", value)), _key(("fixture", "document")), value),
        )

    @classmethod
    def head(cls, connection, value="settings-α😀"):
        from branespace.data_layer.mysql.database.statements import row

        found = row(
            connection,
            "SELECT revision FROM settings_fact_state WHERE coordinate_key=%s",
            (cls.coordinate(value),),
        )
        return None if found is None else found["revision"]

    def test_actual_physical_keys_tombstones_rollback_missing_overflow_and_acl(self):
        import pymysql

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.runtime.privileges import require_runtime_privileges

        with open_connection(self.runtime) as connection:
            self.source(connection)
            self.assertEqual(self.head(connection), 1)
            execute(
                connection,
                "UPDATE settings SET scope_id='inconsistent',value_json='[]' WHERE coordinate_key=%s",
                (self.coordinate(),),
            )
            self.assertEqual(self.head(connection), 2)
            self.assertIsNone(self.head(connection, "inconsistent"))
            execute(connection, "START TRANSACTION")
            execute(connection, "SAVEPOINT settings_probe")
            execute(
                connection,
                "UPDATE settings SET value_json='{}' WHERE coordinate_key=%s",
                (self.coordinate(),),
            )
            self.assertEqual(self.head(connection), 3)
            execute(connection, "ROLLBACK TO SAVEPOINT settings_probe")
            self.assertEqual(self.head(connection), 2)
            execute(
                connection, "DELETE FROM settings WHERE coordinate_key=%s", (self.coordinate(),)
            )
            self.assertEqual(self.head(connection), 3)
            execute(connection, "ROLLBACK")
            self.assertEqual(self.head(connection), 2)
            execute(
                connection,
                "UPDATE settings SET coordinate_key=%s WHERE coordinate_key=%s",
                (self.coordinate("moved"), self.coordinate()),
            )
            self.assertEqual((self.head(connection), self.head(connection, "moved")), (3, 1))
            execute(
                connection,
                "DELETE FROM settings WHERE coordinate_key=%s",
                (self.coordinate("moved"),),
            )
            self.assertEqual(self.head(connection, "moved"), 2)
            self.source(connection, "moved")
            self.assertEqual(self.head(connection, "moved"), 3)
            require_runtime_privileges(connection, self.runtime)
            for sql in (
                "UPDATE settings_fact_state SET revision=revision+1",
                "DELETE FROM settings_fact_state",
                "INSERT INTO settings_fact_state VALUES (UNHEX(REPEAT('11',32)),1)",
            ):
                with self.subTest(sql=sql.split()[0]), self.assertRaises(pymysql.Error):
                    execute(connection, sql)
        with open_connection(self.operator) as connection:
            execute(
                connection,
                "DELETE FROM settings_fact_state WHERE coordinate_key=%s",
                (self.coordinate("moved"),),
            )
            for sql in (
                "UPDATE settings SET value_json='{}' WHERE coordinate_key=%s",
                "DELETE FROM settings WHERE coordinate_key=%s",
            ):
                with self.assertRaises(pymysql.Error):
                    execute(connection, sql, (self.coordinate("moved"),))
            self.assertIsNotNone(
                row(
                    connection,
                    "SELECT 1 FROM settings WHERE coordinate_key=%s",
                    (self.coordinate("moved"),),
                )
            )
            execute(
                connection,
                "INSERT INTO settings_fact_state VALUES(%s,9223372036854775807)",
                (self.coordinate("moved"),),
            )
            with self.assertRaises(pymysql.Error):
                execute(
                    connection,
                    "UPDATE settings SET value_json='{}' WHERE coordinate_key=%s",
                    (self.coordinate("moved"),),
                )
            self.assertEqual(self.head(connection, "moved"), 2**63 - 1)

    def test_populated_prior_schema_backfills_zero_and_two_writers_preserve_snapshot(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.mysql.database.schema import _claim, _initialization_lock
        from branespace.data_layer.mysql.database.statements import execute

        native = initialize_fixture(self, initialize=False)
        migrations = load_migrations()
        previous = tuple(item for item in migrations if int(item.version.split(".", 1)[0]) < 26)
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            _initialization_lock(connection, native.owner.database) as custody,
        ):
            _claim(connection, native.identity, previous)
            run_forward_migrations(
                connection, require_custody=custody.require_held, migrations=previous
            )
            self.source(connection)
            self.source(connection, "other")
            execute(
                connection,
                "UPDATE settings SET scope_id='inconsistent' WHERE coordinate_key=%s",
                (self.coordinate(),),
            )
            run_forward_migrations(connection, require_custody=custody.require_held)
            self.assertEqual((self.head(connection), self.head(connection, "other")), (0, 0))
        barrier = Barrier(2)

        def write():
            with open_connection(native.owner) as connection:
                barrier.wait(timeout=5)
                execute(
                    connection,
                    "UPDATE settings SET value_json=value_json WHERE coordinate_key=%s",
                    (self.coordinate(),),
                )

        with open_connection(native.owner) as snapshot:
            execute(snapshot, "START TRANSACTION WITH CONSISTENT SNAPSHOT")
            self.assertEqual(self.head(snapshot), 0)
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(write) for _ in range(2)]
                for future in futures:
                    future.result(timeout=10)
            self.assertEqual(self.head(snapshot), 0)
            execute(snapshot, "ROLLBACK")
            self.assertEqual(self.head(snapshot), 2)
            self.assertEqual(self.head(snapshot, "other"), 0)

    def test_selected_fact_retention_crosses_facets_and_observes_settings_mutation(self):
        from dataclasses import asdict

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.mysql.agents.composition.provider import (
            MySQLConversationProofProvider,
        )
        from branespace.data_layer.mysql.extensions import settings as settings_module
        from branespace.data_layer.mysql.extensions.composition import (
            MySQLPluginConfigurationProofProvider,
        )
        from branespace.data_layer.mysql.governance.identity import current as identity_module
        from branespace.data_layer.mysql.governance.permissions import scoped as grant_module
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrant,
            scoped_authority_scope_digest,
        )
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.unit.substrate.storage.resources.test_preparation_reader import (
            verify_native_preparation_batch,
        )

        history = CoreHistoryAdmission(self.identity, self.identity.history_id)
        owner = MySQLRuntimeConnections(
            self.runtime, expected_revision=self.revision, expected_history=history
        )
        self.addCleanup(owner.close)
        provider = MySQLConversationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
            resources=owner,
        )
        config = MySQLPluginConfigurationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
            resources=owner,
        )
        authority = {"fixture": "retained"}
        key = ScopedPermissionGrant(
            "fixture.retained",
            "fixture.read",
            RiskClass.LOW,
            "fixture.scope.v1",
            scoped_authority_scope_digest(authority),
        )

        def permission(session):
            return ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )

        def settings(session, version):
            session.settings.upsert(
                plugin_id="fixture.retained",
                plugin_version="1.0.0",
                manifest_digest="sha256:" + "a" * 64,
                revision=str(uuid4()),
                settings={"version": version},
            )

        with provider.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            permission(session).grant_in_current_transaction(
                **asdict(key), authority_scope=authority, scope=scope, actor_id="fixture"
            )
            settings(session, 1)
        with (
            patch.object(
                identity_module, "_decode_local_groups", wraps=identity_module._decode_local_groups
            ) as identity_decode,
            patch.object(
                grant_module, "_record_from_row", wraps=grant_module._record_from_row
            ) as grant_decode,
            patch.object(
                settings_module, "_snapshot", wraps=settings_module._snapshot
            ) as settings_decode,
        ):
            for _ in range(2):
                with provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(session.local_identity.read(), identity)
                    original = session.scoped_permissions.get_current_with_event_revision(
                        **asdict(key)
                    )
                    self.assertEqual(
                        session.settings.get(plugin_id="fixture.retained").settings, {"version": 1}
                    )
            with config.session(readonly=True) as session:
                self.assertEqual(
                    session.settings.get(plugin_id="fixture.retained").settings, {"version": 1}
                )
            self.assertEqual(
                (identity_decode.call_count, grant_decode.call_count, settings_decode.call_count),
                (1, 1, 1),
            )
            with provider.session() as session, session.transaction() as scope:
                settings(session, 2)
                permission(session).revoke_in_current_transaction(
                    **asdict(key), scope=scope, actor_id="fixture"
                )
            for _ in range(2):
                with provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(session.local_identity.read(), identity)
                    changed = session.scoped_permissions.get_current_with_event_revision(
                        **asdict(key)
                    )
                    self.assertNotEqual(changed, original)
                    self.assertEqual(
                        session.settings.get(plugin_id="fixture.retained").settings, {"version": 2}
                    )
            self.assertEqual(identity_decode.call_count, 1)
            self.assertEqual(settings_decode.call_count, 2)
        verify_native_preparation_batch(self, provider)


class MySQLNotificationProjectionTests(MySQLRestoreFixture):
    def test_native_notification_projection_and_runtime_protection(self):
        from pymysql import Error

        from branespace.data_layer.mysql.database.statements import execute, rows
        from tests.integration.substrate.status.notification_projection import (
            verify_notification_projection,
        )

        verify_notification_projection(
            self,
            self.provider(self.enroll()),
            lambda session, sql: execute(session._connection, sql),
            lambda session, sql: rows(session._connection, sql),
            (Error,),
        )

    def test_dismissed_history_does_not_grow_current_page_row_reads(self):
        from branespace.data_layer.mysql.database.statements import rows
        from branespace.kernel.domain.substrate.notifications import NotificationDraft
        from branespace.kernel.services.status.notifications import NotificationService

        provider = self.provider(self.enroll())
        draft = NotificationDraft(
            source_kind="kernel",
            source_id="notification.work.check",
            source_key="first",
            title="Synthetic notice",
            body="Bounded page observation.",
            severity="info",
            evidence=(),
        )
        observed = []
        with provider.session() as session:
            service = NotificationService(
                session.notifications,
                session.events,
                session.branes,
                session.relations,
                session,
            )

            def counters():
                return sum(
                    int(record["Value"])
                    for record in rows(
                        session._connection,
                        "SHOW SESSION STATUS WHERE Variable_name IN "
                        "('Handler_read_first','Handler_read_key','Handler_read_last',"
                        "'Handler_read_next','Handler_read_prev','Handler_read_rnd','Handler_read_rnd_next')",
                    )
                )

            prior = 0
            for count in (0, 32, 512):
                with session.transaction() as scope:
                    for index in range(prior, count):
                        notice = service.publish(replace(draft, source_key=str(index)), scope=scope)
                        service.dismiss(notice.notification_id, scope=scope)
                prior = count
                with session.read_snapshot():
                    before = counters()
                    self.assertEqual(service.list_page(limit=1).items, ())
                    self.assertEqual(
                        service.list_page(limit=1, attention_filter="unread").items, ()
                    )
                    observed.append((count, counters() - before))
            with session.transaction() as scope:
                service.publish(replace(draft, source_key="visible"), scope=scope)
            with session.read_snapshot():
                before = counters()
                self.assertEqual(len(service.list_page(limit=1).items), 1)
                occupied = counters() - before
        # Fixed page sizes may pay index-height cost, but never historical row visits.
        self.assertLessEqual(max(work for _, work in observed), observed[0][1] + 32, observed)
        self.assertLessEqual(occupied, 64, occupied)
        print({"notification_history_row_reads": observed, "occupied_page_row_reads": occupied})

    def test_native_archive_restores_notification_state_and_trigger_only_routine(self):
        from pymysql import Error

        from tests.integration.substrate.restore.mysql.test_native_tools import native_fixture

        native_fixture(self)

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row, rows
        from branespace.data_layer.mysql.runtime.archive import export_core, prepare_replacement
        from tests.integration.substrate.status.notification_projection import (
            verify_notification_projection,
        )

        history = self.enroll()
        provider = self.provider(history)
        verify_notification_projection(
            self,
            provider,
            lambda session, sql: execute(session._connection, sql),
            lambda session, sql: rows(session._connection, sql),
            (Error,),
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            before = session.notifications.list_page(include_dismissed=True)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = directory / "notifications.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, archive)
        with open_connection(self.operator) as connection:
            # Deliberate projection loss on this disposable schema only. The
            # canonical ledger remains unchanged; actual native import repairs it.
            execute(connection, "DELETE FROM notification_attention")
            execute(connection, "DELETE FROM notifications")
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                archive_path=archive,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.notifications.list_page(include_dismissed=True), before)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                row(
                    connection,
                    "SELECT intake_json_key_count(%s,'state') AS observed",
                    ('{"state":"pending","st\\u0061te":"completed"}',),
                )["observed"],
                2,
            )
        with self.provider(current).session() as session:
            with self.assertRaises(Error), session.transaction():
                execute(session._connection, "SELECT intake_json_key_count('{}','state')")
            with self.assertRaises(Error), session.transaction():
                execute(
                    session._connection, "UPDATE notification_projection_state SET actual_notices=0"
                )

    def test_prior_schema_notification_backfill_preserves_order_and_marker(self):
        import json

        from branespace.data_layer.mysql.database import schema
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.substrate.notifications import MySQLNotificationRepository
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.domain.substrate.notifications import (
            NOTIFICATION_BRANE_TYPE,
            NOTIFICATION_SCOPE,
            NOTIFICATION_SOURCE,
            PUBLISHED,
            NotificationDraft,
        )

        previous = initialize_fixture(self, initialize=False)
        migrations = load_migrations()
        prior = tuple(item for item in migrations if not item.version.startswith("0031."))
        with (
            open_connection(previous.owner, namespace_required=False) as connection,
            schema._initialization_lock(connection, previous.owner.database) as custody,
        ):
            schema._claim(connection, previous.identity, prior)
            run_forward_migrations(
                connection, migrations=prior, require_custody=custody.require_held
            )
            identities = []
            for key in ("first", "second", "third"):
                draft = NotificationDraft(
                    source_kind="kernel",
                    source_id="notification.backfill",
                    source_key=key,
                    title="Retained notice",
                    body="Native σχήμα.",
                    severity="info",
                    evidence=(),
                )
                event_id = str(uuid4())
                execute(
                    connection,
                    "INSERT INTO events(id,event_type,actor_id,source,payload_json) "
                    "VALUES(%s,%s,%s,%s,%s)",
                    (
                        event_id,
                        PUBLISHED,
                        draft.source_id,
                        NOTIFICATION_SOURCE,
                        json.dumps(
                            {
                                "schema_version": 1,
                                "notification_id": draft.notification_id,
                                "scope": NOTIFICATION_SCOPE,
                                "revision": 1,
                                "notice": draft.payload(),
                            }
                        ),
                    ),
                )
                sequence = row(connection, "SELECT sequence FROM events WHERE id=%s", (event_id,))[
                    "sequence"
                ]
                execute(
                    connection,
                    "INSERT INTO branes(id,brane_type,source_event_id) VALUES(%s,%s,%s)",
                    (draft.notification_id, NOTIFICATION_BRANE_TYPE, event_id),
                )
                execute(
                    connection,
                    "INSERT INTO notifications(notification_id,source_kind,source_id,source_key,"
                    "source_scope,release_id,title,body,severity,evidence_json,published_event_sequence) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'[]',%s)",
                    (
                        draft.notification_id,
                        draft.source_kind,
                        draft.source_id,
                        draft.source_key,
                        draft.source_scope,
                        draft.release_id,
                        draft.title,
                        draft.body,
                        draft.severity,
                        sequence,
                    ),
                )
                execute(
                    connection,
                    "INSERT INTO notification_attention"
                    "(notification_id,recipient_scope,revision,last_event_sequence) VALUES(%s,%s,1,%s)",
                    (draft.notification_id, NOTIFICATION_SCOPE, sequence),
                )
                identities.append(draft.notification_id)
            execute(
                connection,
                "UPDATE notification_projection SET event_sequence=%s,notice_count=3,"
                "inbox_count=3,unread_count=3",
                (sequence,),
            )
            run_forward_migrations(
                connection, migrations=migrations, require_custody=custody.require_held
            )
            repository = MySQLNotificationRepository(connection, MySQLUnitOfWork(connection))
            self.assertEqual(
                [item.notification_id for item in repository.list_page().items],
                list(reversed(identities)),
            )
            self.assertEqual(
                row(connection, "SELECT * FROM notification_projection_state"),
                dict(
                    singleton=1,
                    actual_notices=3,
                    actual_attention=3,
                    actual_inbox=3,
                    actual_unread=3,
                ),
            )
