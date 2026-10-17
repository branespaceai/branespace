"""Existing application contracts against Oracle, with native corruption fixtures."""

import json
import re
import shutil
import socket
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.backup_objects import capture_objects
from branespace.data_layer.oracle.runtime.objects import capture_object_roster
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.agents.pending_inputs.test_queue import PersonalPendingContract
from tests.integration.agents.pending_inputs.test_scheduled_tasks import ScheduledDeletionContract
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
from tests.integration.memory.revectorization_storage.test_selected_authorizations import (
    SelectedAuthorizationContract as MemoryAuthorizationContract,
)
from tests.integration.substrate.restore.native import test_record_objects as record_scenario
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.oracle.test_relevance_contracts import (
    SelectedOracleFixture,
)


def native_fixture_execute(session, statement, values=()):
    from branespace.data_layer.oracle.database.statements import execute, numbered_bindings

    # Only the closed fixture statements use these scalar placeholders. This is
    # test-data corruption, not a production SQL compatibility layer.
    statement = statement.replace("mode =", '"MODE" =')
    before, separator, predicate = statement.partition(" WHERE ")
    if separator:
        predicate = re.sub(
            r"\b(relation_type|brane_type)='([^']+)'",
            lambda match: f"DBMS_LOB.COMPARE({match[1]},'{match[2]}')=0",
            predicate,
        )
        statement = before + separator + predicate
    parts = statement.replace("%s", "?").split("?")
    assert len(parts) == len(values) + 1
    native = parts[0] + "".join(f":{index}" + part for index, part in enumerate(parts[1:], 1))
    return execute(session._connection, native, numbered_bindings(values))


class OracleDomainRecordContractTests(SelectedRecordContract, SelectedOracleFixture):
    def test_http_read_uses_native_fields_without_decoding_the_retained_document(self):
        from branespace.data_layer.oracle.substrate.content import (
            OracleStructuredContentStore,
        )

        self.prepare()
        created, _ = self.create()
        with patch.object(
            OracleStructuredContentStore, "read", side_effect=AssertionError("JSON document read")
        ):
            response = self.send("read", record_id=created["record_id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["document"]["title"], "Private selected item")

    def edit_projection(self, statement, values):
        if statement.startswith("UPDATE command_idempotency "):
            statement = statement.replace(
                "idempotency_key=?", "DBMS_LOB.COMPARE(idempotency_key,?)=0"
            )
            statement = statement.replace(
                "command_name='domain.record.create'",
                "DBMS_LOB.COMPARE(command_name,'domain.record.create')=0",
            )
        with self.storage.session() as session, session.transaction():
            native_fixture_execute(session, statement, values)

    def assert_native_constraint_error(self, error):
        seen = set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            if error.args and getattr(error.args[0], "code", None) in (2291, 2292, 20071):
                return
            error = error.__cause__ or error.__context__
        self.fail("A native Oracle integrity constraint must reject this write.")


class OracleComputerOperationContractTests(
    SelectedComputerOperationContract, SelectedOracleFixture
):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.arrange_operations()


class OraclePendingInputContractTests(PersonalPendingContract, SelectedOracleFixture):
    placeholder = "?"
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.initialize()


class OracleCatalogJournalContractTests(SelectedCatalogJournalContract, SelectedOracleFixture):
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


class OracleMemoryAuthorizationContractTests(MemoryAuthorizationContract, SelectedOracleFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.storage

    def reopen(self):
        return self.storage


class OracleManagedContextualHttpTests(ManagedContextualHttpContract, OracleRestoreFixture):
    def prepare_storage(self):
        native = OracleRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.provider = native.provider()
        self.operator_provider = native.provider(operator=True)
        self.namespace = native.namespace


class OracleRecordContentBackupTests(OracleRestoreFixture):
    prepare_record_schema = SelectedRecordContract.prepare_record_schema
    arrange = record_scenario.PostgreSQLRecordObjectBackupTests.arrange
    prepare = record_scenario.PostgreSQLRecordObjectBackupTests.prepare
    create = record_scenario.PostgreSQLRecordObjectBackupTests.create
    send = record_scenario.PostgreSQLRecordObjectBackupTests.send
    current = record_scenario.PostgreSQLRecordObjectBackupTests.current
    record_versions = record_scenario.PostgreSQLRecordObjectBackupTests.record_versions
    database_document = record_scenario.PostgreSQLRecordObjectBackupTests.database_document

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = self.provider()
        self.prepare()

    @contextmanager
    def snapshot(self):
        history = self.enroll()
        self.storage = self.provider(history)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            yield snapshot

    def test_historical_and_tombstoned_documents_are_database_data_without_plugin_files(self):
        first, current = self.record_versions()
        self.assertEqual(
            self.send(
                "tombstone",
                action_id=str(uuid4()),
                record_id=current.record_id,
                expected_revision=2,
            ).status_code,
            200,
        )
        shutil.rmtree(self.root)
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "archive"
        directory.mkdir(mode=0o700)
        with self.snapshot() as snapshot:
            roster = capture_object_roster(snapshot)
            self.assertEqual(roster, ())
            self.assertEqual(capture_objects(self.home, directory, roster).object_count, 0)
        for row, title in ((first, "Original record"), (current, "Revised record")):
            self.assertEqual(json.loads(self.database_document(row))["value"]["title"], title)
            self.assertFalse(self.objects.exists(ObjectId(row.content_object_id)))

    def test_native_foreign_key_protects_historical_database_reference(self):
        first, _ = self.record_versions()
        with (
            self.assertRaises(Exception) as caught,
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            session.structured_content.remove_references(
                brane_id=first.current_version_brane_id, scope=scope
            )
        OracleDomainRecordContractTests.assert_native_constraint_error(self, caught.exception)
        with self.snapshot() as snapshot:
            self.assertEqual(capture_object_roster(snapshot), ())

    def test_missing_historical_graph_relation_blocks_capture_despite_database_body(self):
        first, _ = self.record_versions()
        with self.storage.session() as session, session.transaction():
            native_fixture_execute(
                session,
                "DELETE FROM relations WHERE id IN (SELECT relation_id FROM relation_participants "
                "WHERE role='content' AND target_type='object' AND target_id=?)",
                (first.content_object_id,),
            )
        with self.snapshot() as snapshot, self.assertRaises(CoreStorageUnavailable):
            capture_object_roster(snapshot)


class OracleScheduledDeletionTests(ScheduledDeletionContract, SelectedOracleFixture):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.prepare_deletion(self.storage)
