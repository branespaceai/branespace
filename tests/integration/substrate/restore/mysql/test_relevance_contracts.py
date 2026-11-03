"""Existing selected-storage workflows exercised through the native MySQL adapter."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.integration.relevance.custody.test_selected_admission import SelectedAdmissionContract
from tests.integration.relevance.custody.test_selected_authorization import (
    SelectedAuthorizationContract,
)
from tests.integration.relevance.custody.test_selected_catalog import SelectedCatalogContract
from tests.integration.relevance.custody.test_selected_disclosure import SelectedDisclosureContract
from tests.integration.relevance.custody.test_selected_job_custody import SelectedJobCustodyContract
from tests.integration.relevance.custody.test_selected_maintenance_planning import (
    SelectedMaintenancePlanningContract,
)
from tests.integration.relevance.custody.test_selected_projection_coordination import (
    SelectedProjectionContract,
)
from tests.integration.relevance.custody.test_selected_queries import SelectedQueryContract
from tests.integration.relevance.custody.test_selected_settings_history import (
    SelectedSettingsHistoryContract,
)
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.relevance.storage.fixture import MySQLVectorFixture
from tests.integration.relevance.storage.test_projection_generations import (
    ProjectionGenerationContract,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED

if MYSQL_AVAILABLE:
    import pymysql


class SelectedMySQLFixture(MySQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.binding = {"storage_provider": self.storage, "expected_history": self.history}


class MySQLAdmissionContractTests(SelectedAdmissionContract, SelectedMySQLFixture):
    pass


class MySQLAuthorizationContractTests(SelectedAuthorizationContract, SelectedMySQLFixture):
    pass


class MySQLCatalogContractTests(SelectedCatalogContract, SelectedMySQLFixture):
    pass


class MySQLDisclosureContractTests(SelectedDisclosureContract, SelectedMySQLFixture):
    def no_core_fallback(self):
        return patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("Unexpected storage rediscovery"),
        )


class MySQLJobCustodyContractTests(SelectedJobCustodyContract, SelectedMySQLFixture):
    pass


class MySQLMaintenancePlanningContractTests(
    SelectedMaintenancePlanningContract, SelectedMySQLFixture
):
    pass


class MySQLProjectionContractTests(SelectedProjectionContract, SelectedMySQLFixture):
    database_violation = pymysql.DatabaseError if MYSQL_AVAILABLE else RuntimeError


class MySQLSettingsHistoryContractTests(SelectedSettingsHistoryContract, SelectedMySQLFixture):
    commits_during_snapshot = True

    def reader_module(self):
        from branespace.data_layer.mysql.relevance import source_settings

        return source_settings


class MySQLSourcesContractTests(SelectedSourcesContract, SelectedMySQLFixture):
    pass


class MySQLQueryContractTests(SelectedQueryContract, SelectedMySQLFixture):
    @staticmethod
    def fixture_execute(session, statement):
        from branespace.data_layer.mysql.database.statements import execute

        return execute(session._connection, statement)


class MySQLMessageCardinalityTests(MySQLRestoreFixture):
    def insert_message(self, connection, *, eligible=1):
        from uuid import uuid4

        from branespace.data_layer.mysql.database.statements import execute, row

        event = row(connection, "SELECT MAX(sequence) AS sequence FROM events")["sequence"]
        execute(
            connection,
            "INSERT INTO conversation_relevance_messages(message_id,conversation_id,turn_id,"
            "content_object_id,role,eligible,source_event_sequence,changed_event_sequence) "
            "VALUES(%s,%s,%s,%s,'user',%s,%s,%s)",
            (*(str(uuid4()) for _ in range(4)), eligible, event, event),
        )

    def counter(self, connection):
        from branespace.data_layer.mysql.database.statements import row

        return row(
            connection,
            "SELECT eligible_count,projection_revision FROM conversation_relevance_state",
        )

    def test_native_projection_and_undeclared_trigger_drift(self):
        from branespace.data_layer.mysql.database.catalog import require_catalog
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from tests.integration.relevance.performance.message_cardinality import (
            verify_native_projection,
        )

        verify_native_projection(
            self,
            dialect="mysql",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        with open_connection(self.operator) as connection:
            require_catalog(connection, runtime=self.runtime)
            execute(
                connection,
                "CREATE TRIGGER undeclared_counter_probe AFTER UPDATE ON "
                "conversation_relevance_state FOR EACH ROW SET @counter_probe=1",
            )
            try:
                with self.assertRaises(CoreStorageUnavailable):
                    require_catalog(connection, runtime=self.runtime)
            finally:
                execute(connection, "DROP TRIGGER undeclared_counter_probe")
            require_catalog(connection, runtime=self.runtime)

    def test_two_committed_writers_preserve_old_snapshot_and_exact_final_count(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row

        ready = Barrier(2)

        def write():
            with open_connection(self.runtime) as connection:
                execute(connection, "START TRANSACTION")
                ready.wait(timeout=5)
                self.insert_message(connection)
                connection.commit()

        with open_connection(self.runtime) as observer:
            execute(observer, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            before = self.counter(observer)
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(write) for _ in range(2)]
                for future in futures:
                    future.result(timeout=10)
            self.assertEqual(self.counter(observer), before)
            observer.rollback()
            after = self.counter(observer)
            self.assertEqual(after["eligible_count"], before["eligible_count"] + 2)
            self.assertEqual(after["projection_revision"], before["projection_revision"] + 2)
            self.assertEqual(
                row(
                    observer,
                    "SELECT COUNT(*) AS n FROM conversation_relevance_messages WHERE eligible=1",
                )["n"],
                after["eligible_count"],
            )

    def test_prior_schema_rows_are_backfilled_before_first_runtime_read(self):
        from uuid import uuid4

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.mysql.database.schema import _claim, _initialization_lock
        from branespace.data_layer.mysql.database.statements import execute
        from tests.support.substrate.mysql import initialize_fixture

        prior = initialize_fixture(self, initialize=False)
        migrations = load_migrations()
        previous = tuple(item for item in migrations if int(item.version.split(".", 1)[0]) < 24)
        self.assertLess(len(previous), len(migrations))
        with (
            open_connection(prior.owner, namespace_required=False) as connection,
            _initialization_lock(connection, prior.owner.database) as custody,
        ):
            _claim(connection, prior.identity, previous)
            run_forward_migrations(
                connection, require_custody=custody.require_held, migrations=previous
            )
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES(%s,'fixture.counter','fixture','{}')",
                (str(uuid4()),),
            )
            for eligible in (1, 0, 1):
                self.insert_message(connection, eligible=eligible)
            self.assertEqual(
                run_forward_migrations(connection, require_custody=custody.require_held),
                len(migrations) - len(previous),
            )
            self.assertEqual(
                self.counter(connection), {"eligible_count": 2, "projection_revision": 0}
            )

    def test_native_archive_replacement_preserves_counter_and_trigger_authority(self):
        import os
        from dataclasses import replace

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.runtime import archive
        from branespace.data_layer.mysql.runtime.privileges import require_runtime_privileges
        from tests.integration.substrate.restore.mysql.test_native_tools import ContainerMySQLTools

        if not os.environ.get("BRANESPACE_TEST_MYSQL_CONTAINER"):
            self.skipTest("requires an explicitly owned MySQL native utility container")
        stage = Path(os.environ["BRANESPACE_TEST_MYSQL_FIXTURE"])
        (stage / "docker-config").mkdir(mode=0o700, exist_ok=True)
        tools = ContainerMySQLTools(Path("/usr/bin/mysqldump"), Path("/usr/bin/mysql"))
        self.enterContext(patch.object(archive, "_tools", return_value=tools))
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.mysql.database.statements import row
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            scoped_authority_scope_digest,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        authority = {"fixture": "restored-fact-head"}
        coordinates = dict(
            caller_plugin_id="fixture.restore",
            capability_name="fixture.read",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="fixture.scope.v1",
            authority_scope_digest=scoped_authority_scope_digest(authority),
        )
        with self.provider().session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant_in_current_transaction(
                **coordinates, authority_scope=authority, scope=scope, actor_id="fixture"
            )

        with self.provider().session() as session, session.transaction():
            session.settings_registry.set_value(
                scope_type="fixture", scope_id="restored-head", key="settings", value={"version": 1}
            )

        def fact_heads(connection):
            return tuple(
                row(connection, "SELECT revision FROM " + table)["revision"]
                for table in (
                    "local_identity_fact_state",
                    "scoped_grant_fact_state",
                    "scoped_grant_invalid_state",
                    "settings_fact_state",
                )
            )

        from types import SimpleNamespace

        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from tests.integration.relevance.storage.test_message_vectors import MessageVectorContract

        resources = MySQLRuntimeConnections(self.runtime)
        self.addCleanup(resources.close)
        vectors_provider = replace(self.provider(), resources=resources)
        helper = SimpleNamespace(
            provider=vectors_provider,
            addCleanup=self.addCleanup,
            retire_fixture_job=lambda _job: None,
        )
        vector_job, vector_space, vectors, _ = MessageVectorContract.fixture(helper)
        with vectors_provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=vector_job, vector_space=vector_space, vectors=vectors, scope=scope
            )
        with open_connection(self.runtime) as connection:
            for _ in range(3):
                self.insert_message(connection)
            before = self.counter(connection)
            heads_before = fact_heads(connection)
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "counter.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with open_connection(self.runtime) as connection:
            self.insert_message(connection)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with (
            replace(vectors_provider, expected_history=current).session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.message_vectors.read_page(job_id=vector_job), vectors)
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            self.assertEqual(self.counter(connection), before)
            self.assertEqual(fact_heads(connection), heads_before)
            self.insert_message(connection)
            self.assertEqual(
                self.counter(connection),
                {
                    "eligible_count": before["eligible_count"] + 1,
                    "projection_revision": before["projection_revision"] + 1,
                },
            )
        with self.provider(current).session() as session, session.transaction() as scope:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke_in_current_transaction(**coordinates, scope=scope, actor_id="fixture")
        with open_connection(self.runtime) as connection:
            self.assertEqual(
                fact_heads(connection),
                (heads_before[0], heads_before[1] + 2, heads_before[2], heads_before[3]),
            )
        with self.provider(current).session() as session, session.transaction():
            session.settings_registry.set_value(
                scope_type="fixture", scope_id="restored-head", key="settings", value={"version": 2}
            )
        with open_connection(self.runtime) as connection:
            self.assertEqual(fact_heads(connection)[3], heads_before[3] + 1)


# The public contracts above exercise application behavior. These native cases
# inspect the changed artifact representation and its exact payload custody.


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLVectorArtifactTests(MySQLVectorFixture, unittest.TestCase):
    fixture = ProjectionGenerationContract.fixture
    retire_fixture_job = ProjectionGenerationContract.retire_fixture_job
    open_operation = ProjectionGenerationContract.open_operation
    save = ProjectionGenerationContract.save
    generation = ProjectionGenerationContract.generation
    save_generation = ProjectionGenerationContract.save_generation
    initial = ProjectionGenerationContract.initial
    dispatch = ProjectionGenerationContract.dispatch
    complete = ProjectionGenerationContract.complete
    freeze = ProjectionGenerationContract.freeze
    retire = ProjectionGenerationContract.retire

    def publish_private(self):
        reserved, building, space, vectors = self.initial(with_vectors=True)
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=reserved.job_id, vector_space=space, vectors=vectors, scope=scope
            )
        return reserved, building, space, vectors

    def counts(self, session):
        from branespace.data_layer.mysql.database.statements import row

        return tuple(
            row(session._connection, "SELECT COUNT(*) AS n FROM " + name)["n"]
            for name in (
                "relevance_vector_artifacts",
                "relevance_vector_payloads",
                "relevance_vector_changes",
                "relevance_vector_memberships",
            )
        )

    def test_private_source_erasure_retains_content_free_membership_metadata(self):
        reserved, _, _, vectors = self.publish_private()
        with self.provider.session() as session, session.transaction() as scope:
            self.assertEqual(self.counts(session), (2, 2, 2, 0))
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            self.assertEqual(self.counts(session), (2, 1, 2, 0))
            self.assertEqual(session.message_vectors.count(job_id=reserved.job_id), 1)
            self.assertEqual(
                session.message_vectors.read_page(job_id=reserved.job_id), (vectors[1],)
            )

    def test_missing_live_payload_is_typed_failure_in_count_page_and_lexical(self):
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError

        reserved, _, _, _ = self.publish_private()
        with self.provider.session() as session, session.transaction():
            execute(session._connection, "DELETE FROM relevance_vector_payloads")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(self.counts(session), (2, 0, 2, 0))
            for method in (
                session.message_vectors.count,
                session.message_vectors.read_page,
                session.message_vectors.read_lexical_page,
            ):
                with (
                    self.subTest(method=method.__name__),
                    self.assertRaises(MessageVectorStorageError),
                ):
                    method(job_id=reserved.job_id)

    def test_exact_retirement_releases_only_private_payload_and_keeps_unknown_journal(self):
        reserved, _, _, _ = self.publish_private()
        dispatched = self.dispatch(reserved)
        self.freeze(reserved.job_id)
        receipt = self.retire(reserved.job_id)
        self.assertEqual(self.retire(reserved.job_id), receipt)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(self.counts(session), (2, 0, 2, 0))
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=reserved.job_id, operation_id=reserved.operation.operation_id
                ),
                dispatched,
            )
            self.assertEqual(session.message_vectors.count(job_id=reserved.job_id), 0)
