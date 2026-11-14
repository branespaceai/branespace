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
            "never archive SQL",
            "source/prepared fingerprints, transformations and retained admission",
            "without fabricated events/renumbering",
            "No application/schema downgrade follows",
            "partial transformations retain custody without blind retry",
            "restoration needs separate owner action",
            "a demonstrated schema/artifact route",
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
            "ID and other apps use separate databases",
            "Native whole-database backup/restore replaces schema reconstruction",
            "maintenance authority covers only that DB/recovery workspace",
            "runtime gains no DDL/backup powers",
            "Branespace grants no server-wide create/restore privilege",
            "Other engines may cohost ID/Core with separately owned namespaces",
            "must not rewind a cohosted ID namespace",
        ):
            self.assertIn(clause, text)
        self.assertIn(
            "2026-10-22 SQL Server scope amendment", (ADR_DIRECTORY / "README.md").read_text()
        )

    def test_sql_server_media_custody_does_not_expand_final_archive_or_sql_authority(self):
        records = {number: text for number, _, text in adr_records()}
        text = " ".join(records["175"].split())
        for clause in (
            "DBA-provisioned directory shared only by the Core OS account, SQL Server service",
            "Host-local/server-local paths bind that directory",
            "creates no sharing service, mount, login or broad SQL grant",
            "rejecting links, unexpected objects or broader access",
            "row reconstruction is no fallback",
            "bounded chunks to the owner's private archive",
            "Archive/anchor retain Core-only custody",
            "Unknown outcomes retain exact media and operation records",
        ):
            self.assertIn(clause, text)
        self.assertIn(
            "2026-10-22 SQL Server media amendment", (ADR_DIRECTORY / "README.md").read_text()
        )
