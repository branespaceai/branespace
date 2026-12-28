from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    load_migrations,
)


class AgentRunCompositionPresetPersistenceTests(unittest.TestCase):
    def test_migration_is_discovered_once_with_family_specific_tables(self) -> None:
        names = [migration.name for migration in load_migrations()]
        self.assertEqual(names.count("agent_configuration"), 1)

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                tables = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

        self.assertIn("agent_run_model_only_composition_presets", tables)
        self.assertIn("agent_run_model_only_composition_preset_default", tables)
        self.assertNotIn("profiles", tables)


if __name__ == "__main__":
    unittest.main()
