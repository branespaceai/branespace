from __future__ import annotations

import unittest
from pathlib import Path

from tests.support.architecture.import_references import (
    imported_module_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import PACKAGE_ROOT


class BackupStorageBoundaryTests(unittest.TestCase):
    def test_backup_application_and_cli_modules_contain_no_sqlite_adapter_logic(self) -> None:
        application_paths = (
            *(PACKAGE_ROOT / "app" / "services" / "backups").glob("*.py"),
            PACKAGE_ROOT / "app" / "cli" / "main" / "__init__.py",
            PACKAGE_ROOT / "app" / "cli" / "main" / "backups.py",
        )
        forbidden_sql = ("PRAGMA ", "SELECT ", "BEGIN ", "ROLLBACK", "sqlite3.connect")
        offenders = []
        for path in application_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, ("sqlite3",)):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            source = path.read_text(encoding="utf-8")
            for marker in forbidden_sql:
                if marker in source:
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} contains {marker!r}")

        self.assertEqual(offenders, [])

    def test_personal_capture_composition_does_not_import_concrete_database_implementations(self):
        paths = (
            PACKAGE_ROOT / "app/cli/main/backups.py",
            PACKAGE_ROOT / "app/services/backups/personal.py",
            PACKAGE_ROOT / "app/runtime/custody/storage.py",
            PACKAGE_ROOT / "app/services/backups/personal_restore.py",
            PACKAGE_ROOT / "app/services/backups/restore_evidence.py",
            PACKAGE_ROOT / "app/runtime/storage/backup_configuration.py",
            PACKAGE_ROOT / "app/runtime/storage/backup_archive.py",
        )
        forbidden = ("branespace.data_layer", "sqlite3", "psycopg", "oracledb", "pyodbc", "pymysql")
        offenders = [
            f"{path.relative_to(PACKAGE_ROOT)} imports {name}"
            for path in paths
            for name in imported_module_names(path)
            if imports_forbidden_prefix(name, forbidden)
        ]
        self.assertEqual(offenders, [])

    def test_backup_sqlite_adapter_is_owned_by_the_data_layer(self) -> None:
        adapter = PACKAGE_ROOT / "data_layer" / "sqlite" / "database" / "snapshot_inspection.py"
        source = adapter.read_text(encoding="utf-8")

        self.assertIn("import sqlite3", source)
        self.assertIn("PRAGMA quick_check", source)
        self.assertIn("PRAGMA foreign_key_check", source)
        self.assertIn("BEGIN EXCLUSIVE", source)

    def test_personal_recovery_keeps_separate_native_ownership_and_restore_authority(self):
        decisions = PACKAGE_ROOT.parent / "docs/adr/decisions"
        storage = " ".join(
            (decisions / "substrate/ADR-175-startup-selected-core-storage-adapters.md")
            .read_text()
            .split()
        )
        runtime = " ".join(
            (
                decisions
                / "surfaces/ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        for clause in (
            "the personal native owner, without managed enrollment",
            "Typed ports provide native exclusion, coherent export and schema/archive validation",
            "Capture referenced files and non-secret configuration separately",
            "complete current tail, including ADR-143 deletion exclusions",
            "restoration needs separate owner action and a demonstrated schema/artifact route",
        ):
            self.assertIn(clause, storage)
        self.assertIn("Amended by ADR-175 on 2026-10-18", runtime)
        self.assertIn("It never delegates restoration or managed-service enrollment", runtime)

    def test_personal_restore_preserves_fresh_pairing_without_old_browser_authority(self):
        root = PACKAGE_ROOT.parent
        decision = " ".join(
            (
                root
                / "docs/adr/decisions/surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        companion = " ".join(
            (root / "docs/adr/companions/2026-09-05-local-shell-browser-binding-v2-contract.md")
            .read_text()
            .split()
        )
        for clause in (
            "Prior-history registrations remain historical facts",
            "active-binding quotas use only registrations canonically created in the admitted current history",
            "existing trusted launch and dual-proof pairing flow",
            "Restoration itself creates no pairing",
        ):
            self.assertIn(clause, decision)
        self.assertIn("canonically verified transition event sequence", companion)
        self.assertIn("an exact registration replay conflicts", companion)
        self.assertIn("no wire fields or signing frame change", companion)

    def test_personal_recovery_preserves_history_without_dispatch_authority(self):
        root = PACKAGE_ROOT.parent
        turn = " ".join(
            (root / "docs/adr/ADR-134-durable-agent-session-and-conversation-turn-boundary.md")
            .read_text()
            .split()
        )
        for clause in (
            "Amended by ADR-175 on 2026-10-18",
            "Historical reads retain private ownership and verified lineage",
            "mutation and dispatch require the admitted current history",
            "without managed enrollment or a managed Resume arm",
            "Initial-history behavior and ordinary permission checks are unchanged",
        ):
            self.assertIn(clause, turn)

    def test_selected_sessions_expose_captured_history_without_implicit_adoption(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationSession
        from branespace.kernel.ports.substrate.storage import CoreHistoryReader

        for contract in (ConversationStorageSession, PluginConfigurationSession):
            self.assertIsInstance(contract.admitted_history, property)
            self.assertIsNone(contract.admitted_history.fset)
            self.assertIn("caller-supplied", contract.admitted_history.__doc__)
        self.assertIn("absence never adopts history", CoreHistoryReader.require_current.__doc__)
        adapter_context = PACKAGE_ROOT / "plugin_api/infrastructure/core_storage_v1.py"
        for name in imported_module_names(adapter_context):
            self.assertFalse(
                imports_forbidden_prefix(
                    name, ("branespace.app", "branespace.bootstrap", "branespace.data_layer")
                )
            )

    def test_personal_backup_contract_has_no_database_or_host_authority_implementation(self):
        contract = PACKAGE_ROOT / "plugin_api/infrastructure/backup_v1.py"
        forbidden = (
            "branespace.data_layer",
            "branespace.app",
            "branespace.bootstrap",
            "psycopg",
            "sqlite3",
        )
        self.assertFalse(
            any(
                imports_forbidden_prefix(name, forbidden)
                for name in imported_module_names(contract)
            )
        )
        from branespace.kernel.ports.infrastructure import backup as owner
        from branespace.plugin_api.infrastructure import backup_v1 as public

        self.assertIs(public.PersonalCoreStorageBackup, owner.PersonalCoreStorageBackup)
        self.assertIs(public.PersonalCoreStorageRestoration, owner.PersonalCoreStorageRestoration)
        owner_path = Path(owner.__file__)
        for name in imported_module_names(owner_path):
            self.assertFalse(imports_forbidden_prefix(name, forbidden))
        source = owner_path.read_text()
        self.assertIn("class PersonalCoreStorageBackup(Protocol)", source)
        self.assertIn("A yielded capture is database evidence", source)
        self.assertIn("class PersonalCoreStorageRestoration(Protocol)", source)


if __name__ == "__main__":
    unittest.main()
