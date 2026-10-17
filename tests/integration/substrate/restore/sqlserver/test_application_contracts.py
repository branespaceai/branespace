"""Existing application contracts against SQLServer, with native corruption fixtures."""

import socket
from unittest.mock import patch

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
from tests.integration.memory.revectorization_storage.test_selected_authorizations import (
    SelectedAuthorizationContract as MemoryAuthorizationContract,
)
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.integration.substrate.restore.sqlserver.test_relevance_contracts import (
    SelectedSQLServerFixture,
)


def native_fixture_execute(session, statement, values=()):
    from branespace.data_layer.sqlserver.database.statements import execute

    parts = statement.replace("%s", "?").split("?")
    assert len(parts) == len(values) + 1
    sql = "".join(
        part + ("%(" + str(index + 1) + ")s" if index < len(values) else "")
        for index, part in enumerate(parts)
    )
    return execute(session._connection, sql, values)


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
