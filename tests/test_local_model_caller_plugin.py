from __future__ import annotations

import json
import unittest
from pathlib import Path

from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_MODEL_CALLER_PLUGIN_ID = "ai.branespace.core.local_model_caller"
LOCAL_MODEL_CALLER_PLUGIN_DIR = PROJECT_ROOT / "plugins" / "core.local_model_caller"


class LocalModelCallerPluginTests(unittest.TestCase):
    def test_repo_manifest_is_source_only_model_caller_contract(self) -> None:
        manifest_path = LOCAL_MODEL_CALLER_PLUGIN_DIR / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(
            sorted(path.name for path in LOCAL_MODEL_CALLER_PLUGIN_DIR.iterdir()),
            ["plugin.json"],
        )
        self.assertEqual(manifest["id"], LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(manifest["name"], "Local Model Caller")
        self.assertEqual(manifest["version"], "0.1.0")
        self.assertEqual(manifest["type"], "feature")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [MODEL_INFER_CAPABILITY_NAME])
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
        self.assertNotIn("connection_types", manifest)


def write_local_model_caller_manifest(source_root: Path) -> Path:
    plugin_dir = source_root / "core.local_model_caller"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": LOCAL_MODEL_CALLER_PLUGIN_ID,
        "name": "Local Model Caller",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {
            "provides": [],
            "requires": [MODEL_INFER_CAPABILITY_NAME],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


if __name__ == "__main__":
    unittest.main()
