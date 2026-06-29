# Core Artifacts Source Contract Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a source-only `core.artifacts` plugin manifest that declares only the `core.artifact` brane type and guards that it remains inert catalog data.

**Architecture:** `plugins/core.artifacts/plugin.json` will mirror the source-only `core.settings` pattern while declaring exactly one brane type contract. Tests will prove source discovery loads the manifest as data, the declared contract catalog sees one artifact brane type, and the repository plugin directory contains no runtime files. No kernel behavior, persistence, HTTP, Web Shell, embedding, provider, setting, or migration code changes are allowed.

**Tech Stack:** Python 3.14, `unittest`, JSON plugin manifests, existing plugin source discovery, `DeclaredPluginContractCatalog`, ruff.

---

## Scope

Implement only the accepted ADR-066 source contract slice:

- create `plugins/core.artifacts/plugin.json`;
- declare plugin id `ai.branespace.core.artifacts`;
- declare brane type `core.artifact`;
- add source catalog and contract catalog test coverage;
- add an architecture guard proving the manifest stays source-only and inert.

Do not add:

- runtime entrypoints;
- active capability providers;
- capability requirements;
- relation types;
- event types;
- projections;
- streams;
- migrations;
- settings schema contents;
- object storage behavior;
- artifact creation commands;
- persistence;
- embeddings;
- vector indexes;
- semantic search;
- HTTP routes;
- Web Shell behavior;
- provider routing.

## Files

- Create: `plugins/core.artifacts/plugin.json`
  - Source-only manifest data for the future Core Artifacts plugin.
- Modify: `tests/test_plugin_source_catalog.py`
  - Repository-level source discovery and declared contract catalog coverage.
- Modify: `tests/test_architecture.py`
  - Repository architecture guard that keeps `core.artifacts` manifest-only.

---

### Task 1: Add Source Catalog And Contract Catalog Failing Test

**Files:**
- Modify: `tests/test_plugin_source_catalog.py`

- [ ] **Step 1: Add contract catalog imports**

In `tests/test_plugin_source_catalog.py`, add this import after the existing
`ActiveCapabilityRegistry` import:

```python
from branespace.kernel.services.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)
```

- [ ] **Step 2: Add artifact constants**

In `tests/test_plugin_source_catalog.py`, add these constants after
`PROJECT_ROOT = Path(__file__).resolve().parents[1]`:

```python
CORE_ARTIFACTS_PLUGIN_ID = "ai.branespace.core.artifacts"
CORE_ARTIFACT_BRANE_TYPE = "core.artifact"
```

- [ ] **Step 3: Add repository artifact source contract test**

In `tests/test_plugin_source_catalog.py`, add this test method after
`test_repository_core_settings_declares_source_only_settings_schema` and before
`write_manifest`:

```python
    def test_repository_core_artifacts_declares_source_only_artifact_brane_contract(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_ARTIFACTS_PLUGIN_ID, records_by_id)
        manifest = records_by_id[CORE_ARTIFACTS_PLUGIN_ID].manifest
        contract_catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, (CORE_ARTIFACT_BRANE_TYPE,))
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
        self.assertEqual(
            [
                (declaration.kind, declaration.contract_name, declaration.plugin_id)
                for declaration in contract_catalog.declarations()
            ],
            [
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_ARTIFACT_BRANE_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
            ],
        )
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.BRANE_TYPE), 1)
        for kind in (
            PluginContractKind.RELATION_TYPE,
            PluginContractKind.EVENT_TYPE,
            PluginContractKind.PROJECTION,
            PluginContractKind.STREAM,
        ):
            with self.subTest(kind=kind):
                self.assertEqual(contract_catalog.count_for_kind(kind), 0)
```

- [ ] **Step 4: Run the new test and verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_artifacts_declares_source_only_artifact_brane_contract
```

Expected: `FAIL` with output containing:

```text
AssertionError: 'ai.branespace.core.artifacts' not found in
```

Do not commit this failing state.

---

### Task 2: Add Architecture Guard Failing Test

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add `core.artifacts` manifest guard**

In `tests/test_architecture.py`, add this method immediately after
`test_core_settings_manifest_remains_source_only_contract_data`:

```python
    def test_core_artifacts_manifest_remains_source_only_artifact_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.artifacts" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.artifacts")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(manifest["brane_types"], ["core.artifact"])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
```

- [ ] **Step 2: Run the new guard and verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_artifacts_manifest_remains_source_only_artifact_contract_data
```

Expected: `ERROR` with output containing:

```text
FileNotFoundError
```

Do not commit this failing state.

---

### Task 3: Add Source-Only Core Artifacts Manifest

**Files:**
- Create: `plugins/core.artifacts/plugin.json`

- [ ] **Step 1: Create the manifest**

Create `plugins/core.artifacts/plugin.json` with exactly this JSON:

```json
{
  "id": "ai.branespace.core.artifacts",
  "name": "Core Artifacts",
  "version": "0.1.0",
  "type": "feature",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [
    "core.artifact"
  ],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

- [ ] **Step 2: Run the source catalog test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_artifacts_declares_source_only_artifact_brane_contract
```

Expected:

```text
Ran 1 test

OK
```

- [ ] **Step 3: Run the architecture guard**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_artifacts_manifest_remains_source_only_artifact_contract_data
```

Expected:

```text
Ran 1 test

OK
```

- [ ] **Step 4: Run focused Python test groups**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_contract_catalog tests.test_architecture
```

Expected: all tests in those modules pass with final output containing:

```text
OK
```

---

### Task 4: Lint, Whitespace Check, And Commit

**Files:**
- Verify: `plugins/core.artifacts/plugin.json`
- Verify: `tests/test_plugin_source_catalog.py`
- Verify: `tests/test_architecture.py`

- [ ] **Step 1: Run ruff check for touched Python tests**

Run:

```bash
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_architecture.py
```

Expected:

```text
All checks passed!
```

- [ ] **Step 2: Run ruff format check for touched Python tests**

Run:

```bash
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_architecture.py
```

Expected output contains:

```text
2 files already formatted
```

- [ ] **Step 3: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 4: Inspect final diff**

Run:

```bash
git diff --stat
```

Expected output includes only:

```text
 plugins/core.artifacts/plugin.json
 tests/test_architecture.py
 tests/test_plugin_source_catalog.py
```

- [ ] **Step 5: Commit**

Run:

```bash
git add plugins/core.artifacts/plugin.json tests/test_plugin_source_catalog.py tests/test_architecture.py
git commit -m "Declare core artifacts source brane contract"
```

Expected commit summary includes:

```text
Declare core artifacts source brane contract
```

- [ ] **Step 6: Confirm clean worktree**

Run:

```bash
git status --short --branch
```

Expected:

```text
## main
```
