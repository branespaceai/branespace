"""Earlier backups require an explicit forward route, never rollback authority."""

import unittest

from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_records, adr_status


class ForwardStorageRecoveryAdrTests(unittest.TestCase):
    def test_forward_recovery_preserves_current_admission_and_original_history(self):
        records = {number: text for number, _, text in adr_records()}
        self.assertEqual(adr_status(records["175"]), "Accepted")
        text = " ".join(records["175"].split())
        for clause in (
            "trusted adapter-declared exact forward recovery route",
            "never archive-supplied executable SQL",
            "source/prepared fingerprints, transformations and retained current admission",
            "without fabricated admission events or renumbered history",
            "no application/schema downgrade follows",
            "partial transformation retains explicit recovery custody without blind retry",
            "restoration requires a separate owner action",
            "exact schema/artifact recovery route must be demonstrated",
        ):
            self.assertIn(clause, text)
        self.assertIn(
            "2026-10-22 forward-recovery amendment", (ADR_DIRECTORY / "README.md").read_text()
        )
        self.assertIn("changes no installer authority", records["162"])

    def test_sql_server_dedicated_database_keeps_other_engines_and_id_independent(self):
        records = {number: text for number, _, text in adr_records()}
        text = " ".join(records["175"].split())
        for clause in (
            "SQL Server requires one dedicated database per Core instance",
            "ID and unrelated applications use separate databases",
            "Native whole-database backup/restore replaces schema-scoped reconstruction",
            "maintenance authority covers only that database and its explicit recovery workspace",
            "runtime gains no DDL/backup authority",
            "Branespace grants no server-wide create/restore privileges",
            "Other engines may cohost ID/Core only with separately owned namespaces",
            "must not rewind a cohosted ID namespace",
        ):
            self.assertIn(clause, text)
        self.assertIn(
            "2026-10-22 SQL Server scope amendment", (ADR_DIRECTORY / "README.md").read_text()
        )
