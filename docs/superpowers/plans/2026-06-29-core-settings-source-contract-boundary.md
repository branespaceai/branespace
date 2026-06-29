# Core Settings Source Contract Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the smallest Milestone 1 `core.settings` source-only contract declaration and prove it remains inert catalog data.

**Architecture:** This plan updates only the repo-local `core.settings` manifest plus tests. It uses the existing manifest schema and declared settings schema catalog; it does not add runtime entrypoints, provider routing, migrations, HTTP routes, Web Shell behavior, settings validators, settings writes, or new kernel primitives.

**Tech Stack:** JSON plugin manifest, Python `unittest`, existing source discovery and architecture tests, `ruff`, `git diff --check`.

---

## Boundary Summary

ADR-062 and ADR-063 require the first Milestone 1 implementation slice to keep
core plugin declarations source-only and composition-safe.

The current manifest schema can express a useful inert `core.settings`
declaration without schema expansion:

```json
"settings_schema": {
  "type": "object",
  "additionalProperties": false,
  "description": "Source-only Core Settings schema boundary. It declares no accepted setting keys yet."
}
```

This is intentionally non-empty so `DeclaredPluginSettingsSchemaCatalog` reports
`ai.branespace.core.settings` as owning a settings schema declaration. It
declares no setting keys and creates no validator, setting value, secret,
runtime entrypoint, provider, migration, route, shell control, or behavior.

Do not add `core.chat`, `core.artifacts`, `core.scene`, model providers,
runtime code, plugin directories, or manifest schema fields in this plan.

## File Structure

Modify only:

- `plugins/core.settings/plugin.json`
  - Add a non-empty, behaviorless `settings_schema` object.

- `tests/test_plugin_source_catalog.py`
  - Add repository-level source discovery coverage proving the core settings
    schema is visible through source catalog data while entrypoints,
    capabilities, migrations, and other contracts remain empty.

- `tests/test_architecture.py`
  - Add a static guard proving `plugins/core.settings` remains source-only
    manifest data with no runtime files, runtime entrypoint, providers,
    migrations, or behavior-implying contracts.

Do not modify runtime services, HTTP surfaces, Web Shell files, database
migrations, app composition, or kernel APIs.

## Task 1: Add Core Settings Source-Only Schema Contract

**Files:**

- Modify: `tests/test_plugin_source_catalog.py`
- Modify: `plugins/core.settings/plugin.json`

- [ ] **Step 1: Add the failing source catalog test import**

In `tests/test_plugin_source_catalog.py`, update imports near the existing
`ActiveCapabilityRegistry` import:

```python
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsSchemaCatalog,
)
```

- [ ] **Step 2: Add the expected schema constant**

In `tests/test_plugin_source_catalog.py`, add this constant below
`PROJECT_ROOT`:

```python
CORE_SETTINGS_SOURCE_ONLY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "description": (
        "Source-only Core Settings schema boundary. "
        "It declares no accepted setting keys yet."
    ),
}
```

- [ ] **Step 3: Add the failing repository manifest test**

In `tests/test_plugin_source_catalog.py`, add this test method after
`test_repository_core_settings_manifest_is_source_discoverable`:

```python
    def test_repository_core_settings_declares_source_only_settings_schema(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}
        manifest = records_by_id["ai.branespace.core.settings"].manifest
        settings_catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
            [manifest],
        )

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, CORE_SETTINGS_SOURCE_ONLY_SCHEMA)
        self.assertEqual(settings_catalog.count(), 1)
        self.assertEqual(
            [(schema.plugin_id, schema.schema) for schema in settings_catalog.schemas()],
            [
                (
                    "ai.branespace.core.settings",
                    CORE_SETTINGS_SOURCE_ONLY_SCHEMA,
                ),
            ],
        )
```

- [ ] **Step 4: Run the source catalog test and verify it fails**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_settings_declares_source_only_settings_schema
```

Expected: `FAIL` because `plugins/core.settings/plugin.json` still has
`"settings_schema": {}`.

- [ ] **Step 5: Update `plugins/core.settings/plugin.json`**

Replace the empty `settings_schema` object:

```json
  "settings_schema": {}
```

with:

```json
  "settings_schema": {
    "type": "object",
    "additionalProperties": false,
    "description": "Source-only Core Settings schema boundary. It declares no accepted setting keys yet."
  }
```

The final manifest must still have:

```json
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": []
```

- [ ] **Step 6: Run the source catalog test and verify it passes**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_settings_declares_source_only_settings_schema
```

Expected: `OK`.

## Task 2: Add Core Settings Source-Only Architecture Guard

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add the failing architecture guard**

In `tests/test_architecture.py`, add this test near the existing source catalog
and active capability registry guards, after
`test_source_catalog_paths_do_not_populate_active_capability_registry`:

```python
    def test_core_settings_manifest_remains_source_only_contract_data(self) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.settings" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.settings")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(
            manifest["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "Source-only Core Settings schema boundary. "
                    "It declares no accepted setting keys yet."
                ),
            },
        )
```

- [ ] **Step 2: Run the architecture guard**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_settings_manifest_remains_source_only_contract_data
```

Expected after Task 1: `OK`.

If this step is executed before Task 1 Step 5, expected result is `FAIL`
because the manifest still has an empty `settings_schema`.

## Task 3: Run Focused Verification

**Files:**

- Verify: `plugins/core.settings/plugin.json`
- Verify: `tests/test_plugin_source_catalog.py`
- Verify: `tests/test_architecture.py`
- Verify: `tests/test_plugin_manifests.py`
- Verify: `tests/test_plugin_settings_schema_catalog.py`

- [ ] **Step 1: Run focused unit tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_manifests tests.test_plugin_settings_schema_catalog tests.test_architecture
```

Expected: all tests pass. At the current baseline this should be the existing
architecture suite plus plugin manifest/source/settings schema coverage.

- [ ] **Step 2: Run focused ruff check**

Run:

```sh
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_architecture.py
```

Expected:

```text
All checks passed!
```

- [ ] **Step 3: Run focused ruff format check**

Run:

```sh
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_architecture.py
```

Expected:

```text
2 files already formatted
```

- [ ] **Step 4: Run whitespace verification**

Run:

```sh
git diff --check
```

Expected: no output and exit code `0`.

## Task 4: Review The Boundary Before Commit

**Files:**

- Review: `plugins/core.settings/plugin.json`
- Review: `tests/test_plugin_source_catalog.py`
- Review: `tests/test_architecture.py`

- [ ] **Step 1: Confirm the implementation diff is bounded**

Run:

```sh
git diff --stat
git diff --name-only
```

Expected changed files:

```text
plugins/core.settings/plugin.json
tests/test_architecture.py
tests/test_plugin_source_catalog.py
```

- [ ] **Step 2: Confirm no forbidden runtime behavior was introduced**

Run:

```sh
find plugins/core.settings -type f -print
```

Expected:

```text
plugins/core.settings/plugin.json
```

- [ ] **Step 3: Inspect the manifest boundary manually**

Run:

```sh
cat plugins/core.settings/plugin.json
```

Expected facts:

- `entrypoints` is `{}`;
- `capabilities.provides` is `[]`;
- `capabilities.requires` is `[]`;
- `brane_types`, `relation_types`, `event_types`, `projections`, `streams`, and
  `migrations` are all `[]`;
- `settings_schema` is non-empty but declares no `properties`;
- no runtime, HTTP, Web Shell, provider, migration, settings value, or secret
  behavior exists.

## Task 5: Commit

**Files:**

- Stage: `plugins/core.settings/plugin.json`
- Stage: `tests/test_architecture.py`
- Stage: `tests/test_plugin_source_catalog.py`

- [ ] **Step 1: Stage the bounded changes**

Run:

```sh
git add plugins/core.settings/plugin.json tests/test_architecture.py tests/test_plugin_source_catalog.py
```

- [ ] **Step 2: Commit**

Run:

```sh
git commit -m "Declare core settings source contract boundary"
```

- [ ] **Step 3: Confirm final state**

Run:

```sh
git status --short --branch
git log --oneline -5
```

Expected:

```text
## main
```

and latest commit:

```text
Declare core settings source contract boundary
```

## Plan Self-Review

- ADR-062 coverage: the plan starts Milestone 1 with `core.settings` as an
  inert source-catalog anchor and adds guard coverage.
- ADR-063 coverage: the plan does not introduce feature ownership, direct
  plugin calls, runtime behavior, provider routing, ad-hoc contract machinery,
  or agentic engine coupling.
- Current schema fit: no manifest schema expansion is needed.
- Runtime boundary: no runtime entrypoint, runtime file, migration, route,
  provider, setting value, secret, Web Shell control, or background worker is
  added.
- TDD path: Task 1 writes a failing repository source catalog test before the
  manifest update; Task 2 adds a guard that also protects the same boundary.
