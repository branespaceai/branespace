"""Existing selected-storage workflows exercised through the native Oracle adapter."""

import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationValidationError,
)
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
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.substrate.oracle import oracledb

if oracledb is not None:
    from branespace.data_layer.oracle.database.statements import execute


class SelectedOracleFixture(OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.binding = {"storage_provider": self.storage, "expected_history": self.history}


class OracleAdmissionContractTests(SelectedAdmissionContract, SelectedOracleFixture):
    pass


class OracleAuthorizationContractTests(SelectedAuthorizationContract, SelectedOracleFixture):
    pass


class OracleCatalogContractTests(SelectedCatalogContract, SelectedOracleFixture):
    pass


class OracleDisclosureContractTests(SelectedDisclosureContract, SelectedOracleFixture):
    def no_core_fallback(self):
        return patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("Unexpected storage rediscovery"),
        )


class OracleJobCustodyContractTests(SelectedJobCustodyContract, SelectedOracleFixture):
    pass


class OracleMaintenancePlanningContractTests(
    SelectedMaintenancePlanningContract, SelectedOracleFixture
):
    pass


class OracleProjectionContractTests(SelectedProjectionContract, SelectedOracleFixture):
    database_violation = oracledb.DatabaseError if oracledb is not None else RuntimeError


class OracleQueryContractTests(SelectedQueryContract, SelectedOracleFixture):
    def test_missing_or_altered_mutation_guard_rejects_availability(self):
        from branespace.data_layer.oracle.database.change_tracking import (
            _trigger,
            change_tracking_statements,
        )
        from branespace.data_layer.oracle.database.connection import open_connection

        name = _trigger("EVENTS")
        original = next(s for s in change_tracking_statements() if f"TRIGGER {name} " in s)
        restore = original.replace("CREATE TRIGGER", "CREATE OR REPLACE TRIGGER", 1)
        mutations = (
            f"ALTER TRIGGER {name} DISABLE",
            f"CREATE OR REPLACE TRIGGER {name} BEFORE INSERT OR UPDATE OR DELETE ON EVENTS BEGIN NULL; END;",
        )
        with open_connection(self.operator) as operator, self.storage.session() as session:
            for mutation in mutations:
                with self.subTest(mutation=mutation):
                    before = session.relevance_queries.capture_availability_revision()
                    with session.transaction():
                        self.assertTrue(
                            session.relevance_queries.availability_revision_matches(before)
                        )
                    try:
                        execute(operator, mutation)
                        altered = session.relevance_queries.capture_availability_revision()
                        with session.transaction():
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(before)
                            )
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(altered)
                            )
                    finally:
                        execute(operator, restore)
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))

    def test_namespace_owner_or_mutable_clock_authority_cannot_prove_availability(self):
        from branespace.data_layer.oracle.database.connection import open_connection

        with self.provider(operator=True).session() as session:
            revision = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertFalse(session.relevance_queries.availability_revision_matches(revision))
        with open_connection(self.operator) as operator, self.storage.session() as session:
            before = session.relevance_queries.capture_availability_revision()
            try:
                execute(operator, f"GRANT UPDATE ON oracle_storage_changes TO {self.runtime.user}")
                elevated = session.relevance_queries.capture_availability_revision()
                with session.transaction():
                    self.assertFalse(
                        session.relevance_queries.availability_revision_matches(before)
                    )
                    self.assertFalse(
                        session.relevance_queries.availability_revision_matches(elevated)
                    )
            finally:
                execute(
                    operator, f"REVOKE UPDATE ON oracle_storage_changes FROM {self.runtime.user}"
                )
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))

    def test_missing_projection_cannot_hide_pending_canonical_custody(self):
        with self.storage.session() as session:
            record = self.create(session)
            with session.transaction():
                execute(session._connection, "DELETE FROM relevance_query_operations")
            with self.assertRaises(RelevanceQueryOperationValidationError):
                session.relevance_queries.get(record.operation_id)
            with self.assertRaises(RelevanceQueryOperationValidationError):
                session.relevance_queries.list_prior_runtime_pending(
                    runtime_generation=str(uuid4())
                )

    def test_foreign_committed_change_back_invalidates_availability(self):
        with self.fresh_provider(self.storage).session() as writer:
            record = self.create(writer)
            with self.storage.session() as reader:
                unchanged = reader.relevance_queries.capture_availability_revision()
                with reader.transaction():
                    self.assertTrue(
                        reader.relevance_queries.availability_revision_matches(unchanged)
                    )
                revision = reader.relevance_queries.capture_availability_revision()
                with writer.transaction():
                    execute(
                        writer._connection,
                        "UPDATE relevance_query_operations SET updated_at='transient'",
                    )
                with writer.transaction():
                    execute(
                        writer._connection,
                        "UPDATE relevance_query_operations SET updated_at='2026-10-07T12:00:00.000Z'",
                    )
                with reader.transaction():
                    self.assertEqual(reader.relevance_queries.get(record.operation_id), record)
                    self.assertFalse(
                        reader.relevance_queries.availability_revision_matches(revision)
                    )

    def test_current_writer_change_including_rollback_invalidates_availability(self):
        with self.storage.session() as session:
            record = self.create(session)
        for rollback in (False, True):
            with self.subTest(rollback=rollback), self.storage.session() as session:
                revision = session.relevance_queries.capture_availability_revision()
                with session.transaction():
                    execute(session._connection, "SAVEPOINT fixture_changed")
                    execute(
                        session._connection,
                        "UPDATE relevance_query_operations SET updated_at=updated_at",
                    )
                    if rollback:
                        execute(session._connection, "ROLLBACK TO SAVEPOINT fixture_changed")
                    self.assertFalse(
                        session.relevance_queries.availability_revision_matches(revision)
                    )
                    self.assertEqual(session.relevance_queries.get(record.operation_id), record)

    def test_intervening_rolled_back_writer_invalidates_availability(self):
        with self.storage.session() as session:
            self.create(session)
            revision = session.relevance_queries.capture_availability_revision()
            with self.assertRaisesRegex(RuntimeError, "discard"), session.transaction():
                execute(
                    session._connection,
                    "UPDATE relevance_query_operations SET updated_at=updated_at",
                )
                raise RuntimeError("discard")
            with session.transaction():
                self.assertFalse(session.relevance_queries.availability_revision_matches(revision))


class OracleSettingsHistoryContractTests(SelectedSettingsHistoryContract, SelectedOracleFixture):
    commits_during_snapshot = True

    def reader_module(self):
        from branespace.data_layer.oracle.relevance import source_settings

        return source_settings


class OracleSourcesContractTests(SelectedSourcesContract, SelectedOracleFixture):
    pass
