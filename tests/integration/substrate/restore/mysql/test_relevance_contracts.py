"""Existing selected-storage workflows exercised through the native MySQL adapter."""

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
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE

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
