from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from tests.support.extensions.plugin_activation import feature_manifest_data


class PluginSourceCatalogTests(unittest.TestCase):
    def test_activation_candidate_reports_missing_declared_migration_file(self) -> None:
        self._check_migration(present=False)

    def test_activation_candidate_accepts_existing_declared_migration_file(self) -> None:
        self._check_migration(present=True)

    def _check_migration(self, *, present: bool) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            manifest_path = root / "migrating.plugin" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "001_init.sql"
            if present:
                migration_path.parent.mkdir(parents=True)
                migration_path.write_text("-- migration placeholder\n", encoding="utf-8")
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.migrating",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/001_init.sql",),
            )

            discovery = discover_source_plugins([root])
            candidates = discover_activation_manifest_candidates(discovery)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertIsNotNone(candidate.manifest)
        self.assertIsNone(candidate.validation_error)
        self.assertEqual(
            candidate.missing_migration_paths, () if present else (str(migration_path.resolve()),)
        )


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    entrypoints: dict[str, str] | None = None,
    migrations: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = feature_manifest_data(plugin_id)
    data["entrypoints"] = entrypoints if entrypoints is not None else {}
    data["capabilities"] = {
        "provides": [
            {"name": capability_name, "risk_class": "low"} for capability_name in provides
        ],
        "requires": [],
    }
    data["migrations"] = list(migrations)
    path.write_text(json.dumps(data), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
