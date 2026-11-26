"""Existing application contracts against SQLServer, with native corruption fixtures."""

import socket
from unittest.mock import patch

from tests.integration.agents.pending_inputs.test_managed_storage import (
    ManagedQueueInspectionContract,
)
from tests.integration.agents.pending_inputs.test_queue import PersonalPendingContract
from tests.integration.agents.pending_inputs.test_scheduled_tasks import ScheduledDeletionContract
from tests.integration.agents.runs.composition.test_sequential_presets import (
    SelectedSequentialProfileContract,
)
from tests.integration.agents.runs.lifecycle.test_managed_execution_http import (
    ManagedContextualHttpContract,
)
from tests.integration.agents.runs.sequential.storage.test_computer_operations import (
    SelectedComputerOperationContract,
)
from tests.integration.domain_records.test_selected_records import SelectedRecordContract
from tests.integration.extensions.catalogs.test_selected_catalog_journal import (
    SelectedCatalogJournalContract,
)
from tests.integration.governance.managed_service.test_metadata_inspection import (
    ManagedMetadataInspectionContract,
)
from tests.integration.governance.managed_service.test_queue_http import QueueHttpContract
from tests.integration.memory.revectorization_storage.test_selected_authorizations import (
    SelectedAuthorizationContract as MemoryAuthorizationContract,
)
from tests.integration.substrate.restore.sqlserver.fixture import (
    SQLServerRestoreFixture,
    native_fixture_execute,
)
from tests.integration.substrate.restore.sqlserver.test_relevance_contracts import (
    SelectedSQLServerFixture,
)


class SQLServerDomainRecordContractTests(SelectedRecordContract, SelectedSQLServerFixture):
    def edit_projection(self, statement, values):
        with self.storage.session() as session, session.transaction():
            native_fixture_execute(session, statement, values)


class SQLServerComputerOperationContractTests(
    SelectedComputerOperationContract, SelectedSQLServerFixture
):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.arrange_operations()


class SQLServerPendingInputContractTests(PersonalPendingContract, SelectedSQLServerFixture):
    placeholder = "?"
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.initialize()


class SQLServerCatalogJournalContractTests(
    SelectedCatalogJournalContract, SelectedSQLServerFixture
):
    expected_commit_cleanup_error = "SQL Server storage cleanup is unconfirmed."

    @staticmethod
    def commit_fixture(storage):
        from branespace.data_layer.sqlserver.database.statements import execute

        execute(storage._connection, "COMMIT TRANSACTION")

    def setUp(self):
        super().setUp()
        del self.binding
        self.database_address = (self.runtime.host, self.runtime.port)
        self.provider = self.storage
        self.initialize()

    def reopen(self):
        return self.storage

    def raw(self, statement, parameters):
        with self.reopen().session() as session, session.transaction():
            native_fixture_execute(session, statement, parameters)

    def no_remote_resolution(self, diagnostic):
        resolve = socket.getaddrinfo

        def only_database(host, port, *args, **kwargs):
            if (host, port) != self.database_address:
                raise AssertionError(diagnostic)
            return resolve(host, port, *args, **kwargs)

        return patch("socket.getaddrinfo", side_effect=only_database)


class SQLServerMemoryAuthorizationContractTests(
    MemoryAuthorizationContract, SelectedSQLServerFixture
):
    def setUp(self):
        super().setUp()
        self.provider = self.storage

    def reopen(self):
        return self.storage


class SQLServerManagedContextualHttpTests(ManagedContextualHttpContract, SQLServerRestoreFixture):
    def prepare_storage(self):
        native = SQLServerRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.provider = native.provider()
        self.operator_provider = native.provider(operator=True)
        self.namespace = native.namespace


class SQLServerSequentialProfileHttpTests(
    SelectedSequentialProfileContract, SelectedSQLServerFixture
):
    def setUp(self):
        super().setUp()
        self.provider = self.storage
        self.destination = self.runtime

    def reopen(self):
        return self.storage


class SQLServerManagedContextListingTests(SelectedSQLServerFixture):
    def test_application_join_list_and_leave_preserve_canonical_context(self):
        from uuid import uuid4

        from branespace.app.services.governance.identity.contexts import (
            complete_managed_context,
            inspect_managed_contexts,
            leave_managed_context,
            prepare_managed_context,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.domain.governance.managed_identity import ManagedContextConfiguration

        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        options = dict(home=self.home, storage_provider=self.storage, command_origin="local.cli")
        self.assertEqual(inspect_managed_contexts(**options), ())
        prepared = prepare_managed_context(
            **options,
            action="join",
            configuration=ManagedContextConfiguration(
                service_origin="https://core.example.test",
                store_id=str(uuid4()),
                history_id=str(uuid4()),
                context_id="Work",
                issuer="https://id.example.test",
                discovery_url="https://id.example.test/.well-known/openid-configuration",
                client_id="native-fixture",
                redirect_uri="http://127.0.0.1:8765/callback",
                signing_algorithm="RS256",
                resource="https://core.example.test/api",
            ),
        )
        context = complete_managed_context(
            home=self.home,
            prepared=prepared,
            remote_scope=PrincipalScope(str(uuid4()), str(uuid4())),
            command_origin="local.cli",
        )
        self.assertEqual(inspect_managed_contexts(**options), (context,))
        left = leave_managed_context(
            **options,
            context_id=context.context_id,
            expected_revision=context.revision,
        )
        self.assertEqual(inspect_managed_contexts(**options), (left,))
        self.assertEqual(left.state, "left")


class SQLServerScheduledDeletionTests(ScheduledDeletionContract, SelectedSQLServerFixture):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.prepare_deletion(self.storage)


def _projection_source_key(authority, corpus, plugin, *, domain="relevance.projection.source"):
    from hashlib import sha256

    if any(value is None for value in (authority, corpus, plugin)):
        return None
    fields = (authority, corpus, plugin, domain, "v1")
    encoded = (value.encode("utf-16-le") for value in fields)
    return sha256(b"".join(len(value).to_bytes(8, "big") + value for value in encoded)).digest()


def _create_source_projection(runtime, projections, scope):
    from branespace.kernel.domain.relevance.host_projection_jobs import (
        RELEVANCE_HOST_PROJECTION_JOB_TYPE,
        RelevanceHostProjectionJobAuthorization,
    )
    from tests.integration.relevance.maintenance._fixtures import NOW, metadata

    selected = metadata(1)
    job = runtime.create_job(job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload)
    return projections.create(
        scope=scope,
        authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
            job_id=job.id, metadata=selected
        ),
        target_corpus_revision=2,
        now=NOW,
    )


class SQLServerProjectionSourceCoordinateTests(SQLServerRestoreFixture):
    def test_exact_source_coordinate_preserves_full_typed_selectors(self):
        import json

        from pyodbc import Error

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import (
            execute,
            native_error_number,
            row,
        )
        from branespace.data_layer.sqlserver.relevance.projection_records import COLUMNS

        query = (
            "SELECT [__core__].core_scoped_grant_coordinate(%(authority)s,%(corpus)s,"
            "[__core__].core_json_scalar(%(document)s,N'$',N'source_plugin_id',N'1'),"
            "N'relevance.projection.source',N'v1') AS source_key"
        )
        sources = (
            ("ab", "c", "d"),
            ("a", "bc", "d"),
            ("Authority", "corpus", "plugin"),
            ("authority", "corpus", "plugin"),
            ("authority ", "corpus", "plugin"),
            ("authority", "corpus ", "plugin"),
            ("authority", "corpus", "plugin "),
            ("x" * 4001, "corpus", "plugin"),
            ("x" * 4000 + "y", "corpus", "plugin"),
            ("ż𝄞" * 5000, "corpus", "plugin"),
            ("authority", "ż𝄞" * 5000, "plugin"),
            ("authority", "corpus", "ż𝄞" * 5000),
        )
        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            observed = []
            for authority, corpus, plugin in sources:
                actual = row(
                    session._connection,
                    query,
                    dict(
                        authority=authority,
                        corpus=corpus,
                        document=json.dumps({"source_plugin_id": plugin}, ensure_ascii=False),
                    ),
                )["source_key"]
                self.assertEqual(actual, _projection_source_key(authority, corpus, plugin))
                observed.append(actual)
            self.assertEqual(len(set(observed)), len(sources))
            for authority, corpus, document in (
                (None, "corpus", '{"source_plugin_id":"plugin"}'),
                ("authority", None, '{"source_plugin_id":"plugin"}'),
                *(
                    ("authority", "corpus", json.dumps({"source_plugin_id": value}))
                    for value in (None, 7, True, [], {})
                ),
                ("authority", "corpus", "{}"),
            ):
                self.assertIsNone(
                    row(
                        session._connection,
                        query,
                        dict(authority=authority, corpus=corpus, document=document),
                    )["source_key"]
                )
        with provider.session() as session, session.transaction() as scope:
            record = _create_source_projection(
                session.runtime, session.relevance_projections, scope
            )
        selectors = {
            name: record.authorization.payload[name]
            for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
        }
        expected = _projection_source_key(*selectors.values())
        with provider.session(readonly=True) as session, session.read_snapshot():
            store = session.relevance_projections
            self.assertEqual(store.get_build_for_source(**selectors), record)
            self.assertEqual(store.get_latest_for_source(**selectors), record)
            self.assertIsNone(store.get_outcome_unknown_for_source(**selectors))
            self.assertIsNone(
                store.get_build_for_source(
                    **dict(selectors, source_plugin_id=selectors["source_plugin_id"].upper())
                )
            )
            self.assertIsNone(
                store.get_latest_for_source(**dict(selectors, source_authority_id="ż𝄞" * 5000))
            )
        with open_connection(self.runtime) as connection:
            selected = (
                "SELECT source_coordinate_key,source_plugin_key FROM "
                "relevance_host_projection_coordination WHERE job_id=%(job)s"
            )
            expected_keys = {
                "source_coordinate_key": expected,
                "source_plugin_key": _projection_source_key(
                    "all",
                    "all",
                    selectors["source_plugin_id"],
                    domain="relevance.projection.plugin",
                ),
            }
            self.assertEqual(row(connection, selected, {"job": record.job_id}), expected_keys)
            for field, value in expected_keys.items():
                with self.subTest(supplied_selector=field), self.assertRaises(Error) as rejected:
                    execute(
                        connection,
                        f"INSERT INTO relevance_host_projection_coordination ({COLUMNS},{field}) "
                        f"SELECT {COLUMNS},%(key)s FROM relevance_host_projection_coordination "
                        "WHERE job_id=%(job)s",
                        {"key": value, "job": record.job_id},
                    )
                self.assertEqual(native_error_number(rejected.exception), 50030)
                self.assertIn("selectors are derived", str(rejected.exception))
                for attempted in (None, value, b"0" * 32):
                    with (
                        self.subTest(updated_selector=field, null=attempted is None),
                        self.assertRaises(Error) as rejected,
                    ):
                        execute(
                            connection,
                            f"UPDATE relevance_host_projection_coordination SET {field}="
                            "%(key)s WHERE job_id=%(job)s",
                            {"key": attempted, "job": record.job_id},
                        )
                    self.assertEqual(native_error_number(rejected.exception), 50030)
                    self.assertIn("selectors are immutable", str(rejected.exception))
            execute(
                connection,
                "UPDATE relevance_host_projection_coordination SET updated_at=updated_at "
                "WHERE job_id=%(job)s",
                {"job": record.job_id},
            )
            self.assertEqual(row(connection, selected, {"job": record.job_id}), expected_keys)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(record.job_id), record)


class SQLServerProjectionSourceBackfillTests(SQLServerRestoreFixture):
    def setUp(self):
        # This case initializes only its exact predecessor on a separate blank target.
        pass

    def test_forward_source_coordinate_covers_existing_projection(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.sqlserver.database.schema import _claim, _initialization_lock
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.extensions.runtime import SQLServerRuntimeStore
        from branespace.data_layer.sqlserver.relevance.projections import (
            SQLServerRelevanceHostProjectionCoordinationStore,
        )
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from tests.support.substrate.sqlserver import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        migrations = load_migrations()
        previous = tuple(item for item in migrations if item.version < "0040.")
        self.assertEqual(
            {item.version.split(".")[0] for item in migrations[len(previous) :]}, {"0040", "0041"}
        )
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            _initialization_lock(connection, native.owner.namespace) as custody,
        ):
            _claim(connection, native.identity, previous)
            run_forward_migrations(
                connection, require_custody=custody.require_held, migrations=previous
            )
            transactions = SQLServerUnitOfWork(connection)
            store = SQLServerRelevanceHostProjectionCoordinationStore(
                connection, transactions=transactions
            )
            with transactions.transaction() as scope:
                record = _create_source_projection(
                    SQLServerRuntimeStore(connection, transactions), store, scope
                )
            selected = (
                "SELECT source_coordinate_key,source_plugin_key FROM "
                "relevance_host_projection_coordination WHERE job_id=%(job)s"
            )
            original_keys = row(connection, selected, {"job": record.job_id})
            self.assertEqual(
                run_forward_migrations(connection, require_custody=custody.require_held),
                len(migrations) - len(previous),
            )
            self.assertEqual(row(connection, selected, {"job": record.job_id}), original_keys)
            self.assertEqual(
                row(connection, "SELECT @@TRANCOUNT AS transactions,XACT_STATE() AS state"),
                {"transactions": 0, "state": 0},
            )
            self.assertEqual(
                row(
                    connection,
                    "SELECT COUNT(*) AS selectors,SUM(CONVERT(int,is_computed)) AS computed "
                    "FROM sys.columns WHERE object_id=OBJECT_ID('relevance_host_projection_coordination') "
                    "AND name IN ('source_coordinate_key','source_plugin_key')",
                ),
                {"selectors": 2, "computed": 0},
            )
            selectors = {
                name: record.authorization.payload[name]
                for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
            }
            self.assertEqual(
                row(
                    connection,
                    "SELECT source_coordinate_key AS source_key FROM relevance_host_projection_coordination "
                    "WHERE job_id=%(job)s",
                    {"job": record.job_id},
                )["source_key"],
                _projection_source_key(*selectors.values()),
            )
            self.assertEqual(store.get_build_for_source(**selectors), record)
            self.assertEqual(
                store.get_latest_for_source(source_plugin_id=selectors["source_plugin_id"]), record
            )


class SQLServerManagedQueueInspectionTests(ManagedQueueInspectionContract, SQLServerRestoreFixture):
    prepare_storage = SQLServerManagedContextualHttpTests.prepare_storage


class SQLServerManagedMetadataInspectionTests(
    ManagedMetadataInspectionContract, SQLServerRestoreFixture
):
    prepare_storage = SQLServerManagedContextualHttpTests.prepare_storage


class SQLServerManagedQueueHttpTests(QueueHttpContract, SQLServerRestoreFixture):
    prepare_storage = SQLServerManagedContextualHttpTests.prepare_storage
