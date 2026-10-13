"""SQL Server mutation evidence rejects native guard and runtime authority drift."""

from tests.integration.substrate.restore.sqlserver.test_relevance_contracts import (
    SelectedSQLServerFixture,
)


class SQLServerAvailabilityGuardTests(SelectedSQLServerFixture):
    def test_disabled_or_altered_guard_cannot_prove_availability(self):
        from branespace.data_layer.sqlserver.database.change_tracking import _definition, _name
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute

        name = _name("events")
        original = _definition("events")
        with open_connection(self.operator) as operator, self.storage.session() as session:
            for alteration in (False, True):
                with self.subTest(altered=alteration):
                    before = session.relevance_queries.capture_availability_revision()
                    with session.transaction():
                        self.assertTrue(
                            session.relevance_queries.availability_revision_matches(before)
                        )
                    if alteration:
                        execute(operator, f"DROP TRIGGER {name}")
                        execute(
                            operator,
                            f"CREATE TRIGGER {name} ON events AFTER INSERT,UPDATE,DELETE AS BEGIN SET NOCOUNT ON; END",
                        )
                    else:
                        execute(operator, f"DISABLE TRIGGER {name} ON events")
                    try:
                        after = session.relevance_queries.capture_availability_revision()
                        with session.transaction():
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(before)
                            )
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(after)
                            )
                    finally:
                        execute(operator, f"DROP TRIGGER {name}")
                        execute(operator, original)
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))

    def test_owner_or_mutable_clock_privileges_cannot_prove_availability(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute

        with self.provider(operator=True).session() as session:
            before = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertFalse(session.relevance_queries.availability_revision_matches(before))
        with open_connection(self.operator) as operator, self.storage.session() as session:
            before = session.relevance_queries.capture_availability_revision()
            principal = self.runtime.user
            execute(operator, f"GRANT UPDATE ON sqlserver_storage_changes TO {principal}")
            try:
                after = session.relevance_queries.capture_availability_revision()
                with session.transaction():
                    self.assertFalse(
                        session.relevance_queries.availability_revision_matches(before)
                    )
                    self.assertFalse(session.relevance_queries.availability_revision_matches(after))
            finally:
                execute(operator, f"REVOKE UPDATE ON sqlserver_storage_changes FROM {principal}")
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))
