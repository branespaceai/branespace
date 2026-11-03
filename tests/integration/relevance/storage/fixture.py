"""Only disposable selected databases; no configured development home is opened."""

import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.oracle import OracleFixture


class _SelectedRecordFixture:
    """Native record activation needs the selected namespace's maintenance owner."""

    def setUp(self):
        from branespace.data_layer.sqlite.database.manager import database_path

        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = select_initialized_native_provider(
            self, self.provider(), engine=self.record_engine, identity=self.identity
        )
        self.history = self.storage.expected_history
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))


class SelectedPostgreSQLRecordFixture(_SelectedRecordFixture, PostgreSQLRestoreFixture):
    record_engine = "postgresql"


class SelectedMySQLRecordFixture(_SelectedRecordFixture, MySQLRestoreFixture):
    record_engine = "mysql"


class SelectedOracleRecordFixture(_SelectedRecordFixture, OracleRestoreFixture):
    record_engine = "oracle"


class SelectedSQLServerRecordFixture(_SelectedRecordFixture, SQLServerRestoreFixture):
    record_engine = "sqlserver"

    def setUp(self):
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        super().setUp()
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)


def select_initialized_native_provider(case, provider, *, engine, identity):
    """Select one initial fixture revision before mounting consumers; never adopt on reads."""
    from dataclasses import replace
    from importlib import import_module

    from branespace.kernel.domain.substrate.storage import CoreStorageRevision

    owners = {
        "postgresql": ("database.connection", "PostgreSQLConnectionOwner", "connection_owner"),
        "mysql": ("transactions.connections", "MySQLRuntimeConnections", "resources"),
        "oracle": ("database.connection", "OracleConnectionOwner", "connection_owner"),
        "sqlserver": ("transactions.ownership", "SQLServerRuntimeConnections", "connections"),
    }
    module, name, slot = owners[engine]
    revision = provider.expected_revision or CoreStorageRevision(
        identity, 1, ("a" if engine == "postgresql" else "1") * 64, identity.bootstrap_digest
    )
    case.assertEqual(provider.expected_store_id, identity.store_id)
    case.assertEqual(revision.identity, identity)
    case.assertEqual(revision.revision, 1)
    validator = import_module(
        f"branespace.data_layer.{engine}.runtime.provider_selection"
    ).require_selected_revision
    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
        case.assertEqual(history.identity, identity)
        case.assertIsNone(history.transition_event_id)
        validator(
            session._connection,
            revision,
            **({} if engine == "postgresql" else {"transactions": session.transactions}),
        )
    previous = getattr(provider, slot)
    if previous is not None:
        previous.close()
    owner_type = getattr(import_module(f"branespace.data_layer.{engine}.{module}"), name)
    owner = owner_type(provider.destination, expected_revision=revision, expected_history=history)
    case.addCleanup(owner.close)
    case.assertEqual(owner._revision, revision)
    case.assertEqual(owner._history, history)
    selected = replace(
        provider, expected_revision=revision, expected_history=history, **{slot: owner}
    )
    with selected.session(readonly=True) as session, session.read_snapshot():
        case.assertEqual(session._expected_revision, revision)
        case.assertEqual(session.require_observed_history(history), history)
    return selected


class SQLiteVectorFixture:
    def setUp(self):
        import sqlite3

        self.native_error = sqlite3.IntegrityError
        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )
        from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = self.home / "instance.sqlite3"
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        SQLiteCoreStorageBootstrap(path).initialize(identity)
        owner = SQLiteConnectionOwner(path)
        self.addCleanup(owner.close)
        self.provider = SQLiteConversationStorageProvider(
            path, expected_identity=identity, connection_owner=owner
        )


class PostgreSQLVectorFixture(PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        import psycopg

        self.native_error = psycopg.Error
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = self.provider()


class OracleVectorFixture(OracleFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.runtime.identity import publish_initial_identity
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        with open_connection(cls.owner) as connection:
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction() as scope:
                publish_initial_identity(
                    connection, transactions, cls.initialization_identity, scope=scope
                )

    def setUp(self):
        import oracledb

        self.native_error = oracledb.DatabaseError
        from branespace.data_layer.oracle.agents.composition.provider import (
            OracleConversationProofProvider,
        )
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = OracleConversationProofProvider(
            self.runtime,
            self.initialization_identity.store_id,
            connection_owner=OracleConnectionOwner(self.runtime),
        )
        self.addCleanup(self.provider.close)


class IsolatedOracleVectorFixture(OracleVectorFixture):
    @classmethod
    def setUpClass(cls):
        # Frozen source-wide quarantine belongs to the preserved test history.
        # Each case therefore gets a schema; cleanup never falsifies that history.
        pass

    def setUp(self):
        test_case = self

        class Database(OracleVectorFixture):
            @classmethod
            def addClassCleanup(cls, function, *args, **kwargs):
                test_case.addCleanup(function, *args, **kwargs)

        Database.setUpClass()
        self.owner = Database.owner
        self.runtime = Database.runtime
        self.initialization_identity = Database.initialization_identity
        super().setUp()


class MySQLVectorFixture:
    def setUp(self):
        import pymysql

        self.native_error = pymysql.DatabaseError
        from branespace.data_layer.mysql.agents.composition.provider import (
            MySQLConversationProofProvider,
        )
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from tests.support.substrate.mysql import initialize_fixture

        native = initialize_fixture(self)
        self.native = native
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        resources = MySQLRuntimeConnections(native.runtime)
        self.addCleanup(resources.close)
        self.provider = MySQLConversationProofProvider(
            native.runtime, native.identity.store_id, resources=resources
        )


class SQLServerVectorFixture:
    def setUp(self):
        import pyodbc

        self.native_error = pyodbc.Error
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from tests.support.substrate.sqlserver import initialize_fixture

        native = initialize_fixture(self)
        self.native = native
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = SQLServerConversationProofProvider(
            native.runtime, native.identity.store_id, connections=native.connections
        )


@contextmanager
def native_immutable_guard(test, *, sqlserver_code):
    """Assert the native refusal across the complete transaction lifetime."""
    if not isinstance(test, SQLServerVectorFixture):
        with (
            test.provider.session() as session,
            session.transaction(),
            test.assertRaises(test.native_error),
        ):
            yield session
        return

    from branespace.kernel.ports.substrate.transactions import (
        TransactionRollbackOutcomeUnknownError,
    )

    # SQL Server's XACT_ABORT trigger has already ended the transaction. The
    # adapter correctly preserves the failed rollback's uncertain outcome.
    with (
        test.assertRaises(TransactionRollbackOutcomeUnknownError) as observed,
        test.provider.session() as session,
        session.transaction(),
    ):
        yield session
    pending = [observed.exception]
    visited = set()
    native_refusal = False
    while pending:
        error = pending.pop()
        if id(error) in visited:
            continue
        visited.add(id(error))
        if isinstance(error, test.native_error) and error.args[0] == "42000":
            native_refusal |= f"({sqlserver_code})" in str(error.args[1:])
        pending.extend(
            linked for linked in (error.__cause__, error.__context__) if linked is not None
        )
    test.assertTrue(native_refusal, "Exact native immutable-fact refusal was not preserved")


def reserve_vector_apply(session, parent, count, now):
    """Open the exact local operation used by raw adapter conformance cases."""
    from branespace.kernel.domain.relevance.host_projection_jobs import (
        RelevanceHostProjectionOperationKind,
    )

    store = session.relevance_projections
    parent = store.acquire(
        job_id=parent.job_id,
        authorization_digest=parent.authorization_digest,
        expected_lifecycle_state=parent.lifecycle_state,
        expected_acquisition_generation=parent.acquisition_generation,
        now=now,
    )
    return store.begin_operation(
        job_id=parent.job_id,
        authorization_digest=parent.authorization_digest,
        expected_acquisition_generation=parent.acquisition_generation,
        expected_checkpoint_revision=parent.checkpoint.revision,
        expected_target_revision=parent.checkpoint.target_revision,
        operation_id=str(uuid4()),
        operation_kind=RelevanceHostProjectionOperationKind.APPLY,
        from_revision=1,
        through_revision=count,
        batch_digest="sha256:" + "4" * 64,
        now=now,
    )


def advance_vector_apply(session, job_id, now):
    """Settle raw-fixture output before testing a distinct source mutation.

    Adapter tests do not dispatch a model or use provider receipts. This is the
    synthetic host settlement for those tests, followed by a new sealed batch.
    """
    from branespace.kernel.domain.relevance.host_projection_jobs import (
        RelevanceHostProjectionCoverageState,
        RelevanceHostProjectionOperationKind,
    )

    store = session.relevance_projections
    parent = store.get(job_id)
    operation = parent.inflight_operation
    parent = store.advance_checkpoint(
        job_id=parent.job_id,
        authorization_digest=parent.authorization_digest,
        expected_acquisition_generation=parent.acquisition_generation,
        expected_checkpoint_revision=parent.checkpoint.revision,
        expected_target_revision=parent.checkpoint.target_revision,
        operation_id=operation.operation_id,
        operation_kind=operation.operation_kind,
        batch_digest=operation.batch_digest,
        indexed_through_revision=operation.through_revision,
        coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        ranking_descriptor=parent.ranking_descriptor,
        provider_receipt_digest="sha256:" + "5" * 64,
        now=now,
    )
    parent = store.coalesce_target(
        job_id=parent.job_id,
        authorization_digest=parent.authorization_digest,
        expected_target_revision=parent.checkpoint.target_revision,
        target_corpus_revision=parent.checkpoint.target_corpus_revision + 1,
        now=now,
    )
    return store.begin_operation(
        job_id=parent.job_id,
        authorization_digest=parent.authorization_digest,
        expected_acquisition_generation=parent.acquisition_generation,
        expected_checkpoint_revision=parent.checkpoint.revision,
        expected_target_revision=parent.checkpoint.target_revision,
        operation_id=str(uuid4()),
        operation_kind=RelevanceHostProjectionOperationKind.APPLY,
        from_revision=parent.checkpoint.indexed_through_revision + 1,
        through_revision=parent.checkpoint.target_corpus_revision,
        batch_digest="sha256:" + "6" * 64,
        now=now,
    )
