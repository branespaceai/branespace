"""Existing selected-storage workflows exercised through the native SQLServer adapter."""

import tempfile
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
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    restore_fixture_runtime_artifact_acls,
)

if SQLSERVER_AVAILABLE:
    import pyodbc


class SelectedSQLServerFixture(SQLServerRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.binding = {"storage_provider": self.storage, "expected_history": self.history}


class SQLServerAdmissionContractTests(SelectedAdmissionContract, SelectedSQLServerFixture):
    pass


class SQLServerAuthorizationContractTests(SelectedAuthorizationContract, SelectedSQLServerFixture):
    pass


class SQLServerCatalogContractTests(SelectedCatalogContract, SelectedSQLServerFixture):
    pass


class SQLServerDisclosureContractTests(SelectedDisclosureContract, SelectedSQLServerFixture):
    def no_core_fallback(self):
        return patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("Unexpected storage rediscovery"),
        )


class SQLServerJobCustodyContractTests(SelectedJobCustodyContract, SelectedSQLServerFixture):
    pass


class SQLServerMaintenancePlanningContractTests(
    SelectedMaintenancePlanningContract, SelectedSQLServerFixture
):
    pass


class SQLServerProjectionContractTests(SelectedProjectionContract, SelectedSQLServerFixture):
    database_violation = pyodbc.DatabaseError if SQLSERVER_AVAILABLE else RuntimeError


class SQLServerSettingsHistoryContractTests(
    SelectedSettingsHistoryContract, SelectedSQLServerFixture
):
    commits_during_snapshot = True

    def reader_module(self):
        from branespace.data_layer.sqlserver.relevance import source_settings

        return source_settings


class SQLServerSourcesContractTests(SelectedSourcesContract, SelectedSQLServerFixture):
    pass


class SQLServerQueryContractTests(SelectedQueryContract, SelectedSQLServerFixture):
    @staticmethod
    def fixture_savepoint(session):
        return session.transactions.savepoint()

    @staticmethod
    def fixture_execute(session, statement):
        from branespace.data_layer.sqlserver.database.statements import execute

        return execute(session._connection, statement)
