from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.system.memory.provider_database.memory_provider_database_restart_probe import (
    EXPECTED_VALUES,
    GENERATION_PIN,
    PROVIDER_IDS,
    PROVIDER_PLUGIN_IDS,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"
PROBE = Path(__file__).with_name("memory_provider_database_restart_probe.py")


class MemoryProviderDatabaseRestartTests(unittest.TestCase):
    def test_two_memory_plugins_recall_only_own_state_after_fresh_process_load(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            self._write_source_catalog(plugin_source_root)

            written = self._run_probe(
                phase="write",
                app_home=app_home,
                plugin_source_root=plugin_source_root,
            )
            recalled = self._run_probe(
                phase="read",
                app_home=app_home,
                plugin_source_root=plugin_source_root,
            )

            self.assertEqual(written["phase"], "write")
            self.assertEqual(
                written["results"],
                {
                    "a": {"schema_version": 1, "disposition": "retained"},
                    "b": {"schema_version": 1, "disposition": "retained"},
                },
            )
            self.assertEqual(recalled["phase"], "read")
            self.assertEqual(
                recalled["results"],
                {
                    suffix: {
                        "schema_version": 1,
                        "items": [{"text": EXPECTED_VALUES[suffix]}],
                    }
                    for suffix in ("a", "b")
                },
            )
            expected_provider_ids = sorted(
                provider_id
                for provider_ids in PROVIDER_IDS.values()
                for provider_id in provider_ids.values()
            )
            self.assertEqual(written["active_provider_ids"], expected_provider_ids)
            self.assertEqual(recalled["active_provider_ids"], expected_provider_ids)

    def _run_probe(
        self,
        *,
        phase: str,
        app_home: Path,
        plugin_source_root: Path,
    ) -> dict[str, Any]:
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        existing_pythonpath = env.get("PYTHONPATH")
        env["PYTHONPATH"] = (
            str(PROJECT_ROOT)
            if not existing_pythonpath
            else os.pathsep.join((str(PROJECT_ROOT), existing_pythonpath))
        )
        completed = subprocess.run(
            (
                sys.executable,
                str(PROBE),
                "--phase",
                phase,
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ),
            cwd=PROJECT_ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            completed.returncode,
            0,
            completed.stderr or completed.stdout,
        )
        return json.loads(completed.stdout)

    def _write_source_catalog(self, plugin_source_root: Path) -> None:
        core_dir = plugin_source_root / "core.memory"
        core_dir.mkdir(parents=True)
        core_manifest_path = core_dir / "plugin.json"
        core_manifest_path.write_bytes(CORE_MEMORY_MANIFEST.read_bytes())
        core_manifest = json.loads(core_manifest_path.read_text(encoding="utf-8"))
        if core_manifest["entrypoints"] != {} or core_manifest.get("runtime_artifacts", []) != []:
            raise AssertionError("contract steward fixture must remain source-only")
        for suffix, plugin_id in zip(("a", "b"), PROVIDER_PLUGIN_IDS, strict=True):
            self._write_provider(
                plugin_source_root=plugin_source_root,
                suffix=suffix,
                plugin_id=plugin_id,
            )

    def _write_provider(
        self,
        *,
        plugin_source_root: Path,
        suffix: str,
        plugin_id: str,
    ) -> None:
        plugin_dir = plugin_source_root / f"memory-{suffix}"
        plugin_dir.mkdir(parents=True)
        observe_provider_id = PROVIDER_IDS[suffix][MEMORY_OBSERVE_CAPABILITY_NAME]
        recall_provider_id = PROVIDER_IDS[suffix][MEMORY_RECALL_CAPABILITY_NAME]

        (plugin_dir / "runtime.py").write_text(
            _runtime_source(
                observe_provider_id=observe_provider_id,
                recall_provider_id=recall_provider_id,
            )
            + "\n",
            encoding="utf-8",
        )
        _write_json(
            plugin_dir / "plugin.json",
            _provider_manifest(
                plugin_id=plugin_id,
            ),
        )


def _provider_manifest(
    *,
    plugin_id: str,
) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {
            "provides": [
                {
                    "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": (MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID),
                            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
                            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
                        }
                    ],
                },
                {
                    "name": MEMORY_RECALL_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": (MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID),
                            "contract_id": MEMORY_RECALL_CONTRACT_ID,
                            "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
                        }
                    ],
                },
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "runtime_artifacts": ["runtime.py"],
        "settings_schema": {},
    }


def _runtime_source(*, observe_provider_id: str, recall_provider_id: str) -> str:
    return f"""\
import struct

from branespace.plugin_api.memory.corpus_v1 import (
    MemoryCorpusGeneration,
    MemoryRetainedItem,
    ModelEmbeddingVectorSpace,
)


def observe(request, provider_context):
    value = request["input"][0]["text"]
    space = ModelEmbeddingVectorSpace.from_parts(
        provider_id="test.embedding",
        provider_plugin_id="test.model",
        provider_artifact_digest="sha256:" + "a" * 64,
        model_id="synthetic-only",
        revision_kind="immutable",
        revision_id="1",
        dimensions=3,
        query_preprocessing_id="q1",
        document_preprocessing_id="d1",
        normalization="unit_l2",
    )
    generation = MemoryCorpusGeneration({GENERATION_PIN!r}, space, "restart-settings")
    item = MemoryRetainedItem("shared-key", 1, value, struct.pack("<fff", 1, 0, 0))

    def retain(database):
        database.reserve()
        return database.retain(generation=generation, items=(item,))

    receipt = provider_context.with_transaction(retain)
    return {{"schema_version": 1, "disposition": receipt.disposition}}


def recall(_request, provider_context):
    (row,) = provider_context.with_transaction(lambda database: database.read_page())
    if row.item.memory_id != "shared-key":
        raise RuntimeError("fixture memory missing")
    return {{"schema_version": 1, "items": [{{"text": row.item.proposition}}]}}


def register(context):
    context.provide_capability(
        provider_id={observe_provider_id!r},
        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=observe,
    )
    context.declare_provider_contract(
        provider_id={observe_provider_id!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
    context.provide_capability(
        provider_id={recall_provider_id!r},
        capability_name={MEMORY_RECALL_CAPABILITY_NAME!r},
        risk_class="high",
        handler=recall,
    )
    context.declare_provider_contract(
        provider_id={recall_provider_id!r},
        steward_plugin_id={MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
""".strip()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
