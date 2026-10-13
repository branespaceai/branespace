"""Existing application contracts against Oracle, with native corruption fixtures."""

import re
import socket
from unittest.mock import patch

from tests.integration.agents.pending_inputs.test_queue import PersonalPendingContract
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
