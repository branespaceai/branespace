from __future__ import annotations

import unittest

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

    def test_backup_sqlite_adapter_is_owned_by_the_data_layer(self) -> None:
        adapter = PACKAGE_ROOT / "data_layer" / "sqlite" / "database" / "snapshot_inspection.py"
        source = adapter.read_text(encoding="utf-8")

        self.assertIn("import sqlite3", source)
        self.assertIn("PRAGMA quick_check", source)
        self.assertIn("PRAGMA foreign_key_check", source)
        self.assertIn("BEGIN EXCLUSIVE", source)


if __name__ == "__main__":
    unittest.main()
