"""Existing application contracts against MySQL, with native corruption fixtures."""

import socket
from unittest.mock import patch

from tests.integration.agents.pending_inputs.test_managed_storage import ManagedQueueStorageContract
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
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.mysql.test_relevance_contracts import (
    SelectedMySQLFixture,
)


def native_fixture_execute(session, statement, values=()):
    from branespace.data_layer.mysql.database.statements import execute

    parts = statement.replace("%s", "?").split("?")
    assert len(parts) == len(values) + 1
    return execute(session._connection, "%s".join(parts), values)


class MySQLDomainRecordContractTests(SelectedRecordContract, SelectedMySQLFixture):
    def test_http_read_uses_native_fields_without_decoding_the_retained_document(self):
        from branespace.data_layer.mysql.substrate.content import (
            MySQLStructuredContentStore,
        )

        self.prepare()
        created, _ = self.create()
        with patch.object(
            MySQLStructuredContentStore, "read", side_effect=AssertionError("JSON document read")
        ):
            response = self.send("read", record_id=created["record_id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["document"]["title"], "Private selected item")

    def edit_projection(self, statement, values):
        with self.storage.session() as session, session.transaction():
            native_fixture_execute(session, statement, values)


class MySQLComputerOperationContractTests(SelectedComputerOperationContract, SelectedMySQLFixture):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.arrange_operations()


class MySQLPendingInputContractTests(PersonalPendingContract, SelectedMySQLFixture):
    placeholder = "?"
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.initialize()


class MySQLCatalogJournalContractTests(SelectedCatalogJournalContract, SelectedMySQLFixture):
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


class MySQLMemoryAuthorizationContractTests(MemoryAuthorizationContract, SelectedMySQLFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.storage

    def reopen(self):
        return self.storage


class MySQLManagedContextualHttpTests(ManagedContextualHttpContract, MySQLRestoreFixture):
    def prepare_storage(self):
        native = MySQLRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.provider = native.provider()
        self.operator_provider = native.provider(operator=True)
        self.namespace = native.namespace


class MySQLScheduledDeletionTests(ScheduledDeletionContract, SelectedMySQLFixture):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.prepare_deletion(self.storage)


class MySQLManagedQueueReviewTests(MySQLRestoreFixture):
    setUp = ManagedQueueStorageContract.setUp
    prepare_storage = MySQLManagedContextualHttpTests.prepare_storage
    transaction = ManagedQueueStorageContract.transaction
    test_review_cannot_acknowledge_running_or_unrelated_future_turn = (
        ManagedQueueStorageContract.test_review_cannot_acknowledge_running_or_unrelated_future_turn
    )
