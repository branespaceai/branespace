"""Mutation evidence must fail closed on native MySQL guard or authority changes."""

from tests.integration.substrate.restore.mysql.test_relevance_contracts import SelectedMySQLFixture


class MySQLAvailabilityGuardTests(SelectedMySQLFixture):
    def test_missing_or_altered_guard_cannot_prove_availability(self):
        from branespace.data_layer.mysql.database.change_tracking import (
            _trigger,
            change_tracking_statements,
        )
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute

        name = _trigger("events", "INSERT")
        original = next(s for s in change_tracking_statements() if f"TRIGGER {name} " in s)
        altered = (
            f"CREATE TRIGGER {name} BEFORE INSERT ON events FOR EACH ROW "
            "BEGIN SET @ignored_mutation=1; END"
        )
        with open_connection(self.operator) as operator, self.storage.session() as session:
            for replacement in (None, altered):
                with self.subTest(replacement="missing" if replacement is None else "altered"):
                    before = session.relevance_queries.capture_availability_revision()
                    with session.transaction():
                        self.assertTrue(
                            session.relevance_queries.availability_revision_matches(before)
                        )
                    execute(operator, f"DROP TRIGGER {name}")
                    try:
                        if replacement is not None:
                            execute(operator, replacement)
                        after = session.relevance_queries.capture_availability_revision()
                        with session.transaction():
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(before)
                            )
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(after)
                            )
                    finally:
                        execute(operator, f"DROP TRIGGER IF EXISTS {name}")
                        execute(operator, original)
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))

    def test_owner_or_mutable_clock_privileges_cannot_prove_availability(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute

        with self.provider(operator=True).session() as session:
            before = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertFalse(session.relevance_queries.availability_revision_matches(before))
        with open_connection(self.operator) as operator, self.storage.session() as session:
            before = session.relevance_queries.capture_availability_revision()
            execute(
                operator, "GRANT UPDATE ON mysql_storage_changes TO %s@'%%'", (self.runtime.user,)
            )
            try:
                after = session.relevance_queries.capture_availability_revision()
                with session.transaction():
                    self.assertFalse(
                        session.relevance_queries.availability_revision_matches(before)
                    )
                    self.assertFalse(session.relevance_queries.availability_revision_matches(after))
            finally:
                execute(
                    operator,
                    "REVOKE UPDATE ON mysql_storage_changes FROM %s@'%%'",
                    (self.runtime.user,),
                )
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))
