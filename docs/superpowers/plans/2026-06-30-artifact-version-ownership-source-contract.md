# Artifact Version Ownership Source Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expand the source-only `core.artifacts` manifest with the inert artifact-to-version ownership relation contract.

**Architecture:** ADR-069 accepts `core.artifact.has_version` as the relation contract from a stable `core.artifact` brane to a `core.artifact.version` brane. This plan adds only that source manifest declaration and guard coverage; it does not create artifacts, versions, relations, object writes, artifact events, migrations, HTTP routes, Web Shell behavior, providers, embeddings, search, current-version behavior, or runtime code.

**Tech Stack:** Python 3.14, `unittest`, JSON plugin manifests, existing plugin source discovery, `DeclaredPluginContractCatalog`, ruff.

---

## Scope

Implement only the accepted ADR-069 source contract slice:

- add `core.artifact.has_version` to `plugins/core.artifacts/plugin.json` `relation_types`;
- keep relation contract order deterministic:
  - `core.artifact.has_version`;
  - `core.artifact.has_content_object`;
- update source catalog tests to prove the declared contract catalog sees two brane type declarations and two relation type declarations;
- update architecture guard coverage to prove `core.artifacts` remains manifest-only and inert.

Do not add:

- runtime entrypoints;
- active capability providers;
- capability requirements;
- event types;
- projections;
- streams;
- migrations;
- settings schema contents;
- object writes;
- artifact services;
- artifact persistence;
- artifact creation commands;
- version creation commands;
- relation creation commands;
- current-version behavior;
- artifact-specific events;
- MIME handling;
- file upload;
- extraction;
- chunking;
- previews;
- rendering;
- embeddings;
- vector indexes;
- semantic search;
- HTTP routes;
- Web Shell behavior;
- provider routing.

## Files

- Modify: `plugins/core.artifacts/plugin.json`
  - Add only the inert artifact version ownership relation declaration.
- Modify: `tests/test_plugin_source_catalog.py`
  - Update repository-level source discovery and declared contract catalog expectations.
- Modify: `tests/test_architecture.py`
  - Update the repository architecture guard that keeps `core.artifacts` manifest-only.

---

### Task 1: Update Source Catalog Contract Expectations First

**Files:**
- Modify: `tests/test_plugin_source_catalog.py`

- [ ] **Step 1: Add the artifact version ownership relation constant**

In `tests/test_plugin_source_catalog.py`, replace the current artifact constants:

```python
CORE_ARTIFACTS_PLUGIN_ID = "ai.branespace.core.artifacts"
CORE_ARTIFACT_BRANE_TYPE = "core.artifact"
CORE_ARTIFACT_VERSION_BRANE_TYPE = "core.artifact.version"
CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.artifact.has_content_object"
```

with:

```python
CORE_ARTIFACTS_PLUGIN_ID = "ai.branespace.core.artifacts"
CORE_ARTIFACT_BRANE_TYPE = "core.artifact"
CORE_ARTIFACT_VERSION_BRANE_TYPE = "core.artifact.version"
CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE = "core.artifact.has_version"
CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.artifact.has_content_object"
```

- [ ] **Step 2: Update the core artifacts source contract test**

In `tests/test_plugin_source_catalog.py`,
`test_repository_core_artifacts_declares_source_only_artifact_contracts` should become:

```python
    def test_repository_core_artifacts_declares_source_only_artifact_contracts(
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
        self.assertEqual(
            manifest.brane_types,
            (
                CORE_ARTIFACT_BRANE_TYPE,
                CORE_ARTIFACT_VERSION_BRANE_TYPE,
            ),
        )
        self.assertEqual(
            manifest.relation_types,
            (
                CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            ),
        )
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
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_ARTIFACT_VERSION_BRANE_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
            ],
        )
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.BRANE_TYPE), 2)
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.RELATION_TYPE), 2)
        for kind in (
            PluginContractKind.EVENT_TYPE,
            PluginContractKind.PROJECTION,
            PluginContractKind.STREAM,
        ):
            with self.subTest(kind=kind):
                self.assertEqual(contract_catalog.count_for_kind(kind), 0)
```

- [ ] **Step 3: Run the updated source catalog test and verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_artifacts_declares_source_only_artifact_contracts
```

Expected: `FAIL` with output containing:

```text
core.artifact.has_version
```

Do not commit this failing state.

---

### Task 2: Update Architecture Guard Expectations First

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Update the `core.artifacts` manifest guard**

In `tests/test_architecture.py`, inside
`test_core_artifacts_manifest_remains_source_only_artifact_contract_data`,
replace:

```python
        self.assertEqual(
            manifest["relation_types"],
            ["core.artifact.has_content_object"],
        )
```

with:

```python
        self.assertEqual(
            manifest["relation_types"],
            [
                "core.artifact.has_version",
                "core.artifact.has_content_object",
            ],
        )
```

- [ ] **Step 2: Run the architecture guard and verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_artifacts_manifest_remains_source_only_artifact_contract_data
```

Expected: `FAIL` with output containing:

```text
core.artifact.has_version
```

Do not commit this failing state.

---

### Task 3: Expand The Source-Only Core Artifacts Manifest

**Files:**
- Modify: `plugins/core.artifacts/plugin.json`

- [ ] **Step 1: Update the manifest relation contract list**

In `plugins/core.artifacts/plugin.json`, replace:

```json
  "relation_types": [
    "core.artifact.has_content_object"
  ],
```

with:

```json
  "relation_types": [
    "core.artifact.has_version",
    "core.artifact.has_content_object"
  ],
```

Do not change any other manifest fields.

- [ ] **Step 2: Run the updated source catalog test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_artifacts_declares_source_only_artifact_contracts
```

Expected:

```text
Ran 1 test

OK
```

- [ ] **Step 3: Run the updated architecture guard**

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
git commit -m "Declare artifact version ownership relation contract"
```

Expected commit summary includes:

```text
Declare artifact version ownership relation contract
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
