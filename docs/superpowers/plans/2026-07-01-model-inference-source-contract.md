# Model Inference Source Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first source-only model inference contract owner, `ai.branespace.core.models`, declaring `model.infer` without adding runtime provider behavior.

**Architecture:** Follow ADR-071 and ADR-064. `core.models` is an inert source plugin manifest that owns the initial model inference capability vocabulary; it has no runtime entrypoints, provider handlers, settings, secrets, migrations, branes, relations, events, projections, streams, HTTP behavior, Web Shell behavior, or SDK dependencies. The only behavior change is source discovery seeing an additional manifest and existing catalog code listing an inert capability declaration.

**Tech Stack:** JSON plugin manifest data, Python `unittest`, existing source plugin discovery, existing capability catalog, existing architecture guard tests, `ruff`, `git diff --check`.

---

## Boundary Summary

ADR-071 accepts this direction:

```text
model inference = capability contract
provider APIs   = plugin implementations
selection       = policy/routing
credentials     = secret refs
responses       = durable invocation facts
conversation    = separate plugin/projection behavior
```

This plan implements only the first source declaration:

```text
plugin id:    ai.branespace.core.models
contract:     model.infer
risk class:   high
source state: inert source-discovered data
```

The `high` risk class is deliberate and conservative under the current manifest
schema. It prevents the first model inference contract from being treated like
a low-risk probe. Provider/model scoped policy, local-only refinements, budget
policy, and data-egress classification remain future accepted work.

Do not add:

- OpenAI, Anthropic, Gemini, Ollama, or local model code;
- provider SDK dependencies;
- runtime entrypoints;
- active provider descriptors;
- provider handlers;
- settings schemas;
- secret refs or secret storage;
- provider/model scoped permission grants;
- durable invocation tables;
- streams;
- conversation contracts;
- prompt input;
- model picker UI;
- HTTP routes;
- Web Shell behavior.

## File Structure

Create:

- `plugins/core.models/plugin.json`
  - Source-only first-party contract owner manifest.
  - Declares `model.infer` as an inert provided capability contract with
    `risk_class: high`.
  - Leaves every runtime and non-capability contract field empty.

Modify:

- `tests/test_plugin_source_catalog.py`
  - Add constants for `core.models` and `model.infer`.
  - Add a source-discovery/catalog guard proving the manifest is inert and does
    not register an active provider.

- `tests/test_architecture.py`
  - Add a static architecture guard proving the plugin directory contains only
    `plugin.json` and the manifest has no runtime surface.

Do not modify:

- `branespace/kernel/domain/plugins.py`;
- `branespace/kernel/services/capabilities/catalog.py`;
- `branespace/kernel/services/capabilities/registry.py`;
- `branespace/kernel/services/plugins/source_catalog.py`;
- `branespace/app/services/plugin_runtime/commands.py`;
- `branespace/surfaces/http`;
- `shell/web`;
- `pyproject.toml`.

---

### Task 1: Guard And Add Source-Only `core.models`

**Files:**

- Create: `plugins/core.models/plugin.json`
- Modify: `tests/test_plugin_source_catalog.py`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add source-catalog imports and constants**

In `tests/test_plugin_source_catalog.py`, add this import near the existing
branespace imports:

```python
from branespace.kernel.domain.permissions import RiskClass
```

Extend the existing capability catalog import block by adding
`CapabilityCatalog`:

```python
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
```

Add these constants after `PROJECT_ROOT`:

```python
CORE_MODELS_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CAPABILITY = "model.infer"
```

- [ ] **Step 2: Add the failing source-catalog guard**

In `tests/test_plugin_source_catalog.py`, add this test after
`test_repository_core_settings_declares_source_only_settings_schema` and before
`test_repository_core_artifacts_declares_source_only_artifact_contracts`:

```python
    def test_repository_core_models_declares_source_only_model_inference_contract(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_MODELS_PLUGIN_ID, records_by_id)
        manifest = records_by_id[CORE_MODELS_PLUGIN_ID].manifest
        capability_catalog = CapabilityCatalog.from_manifests([manifest])
        active_registry = ActiveCapabilityRegistry()

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(len(manifest.capabilities.provides), 1)
        provided = manifest.capabilities.provides[0]
        self.assertEqual(provided.name, MODEL_INFER_CAPABILITY)
        self.assertIs(provided.risk_class, RiskClass.HIGH)
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
        self.assertEqual(
            capability_catalog.providers_for(MODEL_INFER_CAPABILITY),
            (CORE_MODELS_PLUGIN_ID,),
        )
        declarations = capability_catalog.provided_declarations_for(
            MODEL_INFER_CAPABILITY,
        )
        self.assertEqual(len(declarations), 1)
        self.assertEqual(declarations[0].plugin_id, CORE_MODELS_PLUGIN_ID)
        self.assertIs(declarations[0].risk_class, RiskClass.HIGH)
        self.assertEqual(active_registry.providers_for(MODEL_INFER_CAPABILITY), ())
```

- [ ] **Step 3: Add the failing architecture guard**

In `tests/test_architecture.py`, add this test after
`test_core_settings_manifest_remains_source_only_contract_data` and before
`test_core_artifacts_manifest_remains_source_only_artifact_contract_data`:

```python
    def test_core_models_manifest_remains_source_only_model_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.models")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [
                    {
                        "name": "model.infer",
                        "risk_class": "high",
                    },
                ],
                "requires": [],
            },
        )
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
```

- [ ] **Step 4: Run the new tests and verify they fail before the manifest exists**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_models_declares_source_only_model_inference_contract tests.test_architecture.ArchitectureBoundaryTests.test_core_models_manifest_remains_source_only_model_contract_data
```

Expected: command exits non-zero. The source-catalog test fails because
`ai.branespace.core.models` is not discovered, and the architecture test fails
because `plugins/core.models/plugin.json` does not exist.

- [ ] **Step 5: Create the source-only manifest**

Create `plugins/core.models/plugin.json` with exactly this JSON:

```json
{
  "id": "ai.branespace.core.models",
  "name": "Core Models",
  "version": "0.1.0",
  "type": "feature",
  "entrypoints": {},
  "capabilities": {
    "provides": [
      {
        "name": "model.infer",
        "risk_class": "high"
      }
    ],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

- [ ] **Step 6: Run the new tests and verify they pass**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_models_declares_source_only_model_inference_contract tests.test_architecture.ArchitectureBoundaryTests.test_core_models_manifest_remains_source_only_model_contract_data
```

Expected:

```text
OK
```

- [ ] **Step 7: Run neighboring source-only manifest guards**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_settings_declares_source_only_settings_schema tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_artifacts_declares_source_only_artifact_contracts tests.test_architecture.ArchitectureBoundaryTests.test_core_settings_manifest_remains_source_only_contract_data tests.test_architecture.ArchitectureBoundaryTests.test_core_artifacts_manifest_remains_source_only_artifact_contract_data
```

Expected:

```text
OK
```

- [ ] **Step 8: Commit Task 1**

Run:

```sh
git add plugins/core.models/plugin.json tests/test_plugin_source_catalog.py tests/test_architecture.py
git commit -m "Declare model inference source contract"
```

### Task 2: Focused Boundary Verification

**Files:**

- Verify: `plugins/core.models/plugin.json`
- Verify: `tests/test_plugin_source_catalog.py`
- Verify: `tests/test_architecture.py`
- Verify: `pyproject.toml`

- [ ] **Step 1: Verify the plugin directory has no runtime files**

Run:

```sh
find plugins/core.models -maxdepth 2 -type f -print
```

Expected:

```text
plugins/core.models/plugin.json
```

- [ ] **Step 2: Verify no provider dependencies were added**

Run:

```sh
git diff HEAD~1..HEAD -- pyproject.toml
```

Expected: no output.

- [ ] **Step 3: Verify the source-only tests as a group**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_architecture
```

Expected:

```text
OK
```

- [ ] **Step 4: Verify formatting and whitespace**

Run:

```sh
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_architecture.py
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_architecture.py
git diff --check HEAD~1..HEAD
```

Expected: each command exits 0 with no reported formatting, lint, or
whitespace errors.

- [ ] **Step 5: Verify final repository state**

Run:

```sh
git status --short --branch
git log --oneline -5
```

Expected: branch is `main`; worktree is clean; latest commit is
`Declare model inference source contract`.

## Execution Handoff

Use Subagent-Driven execution for this plan. The first task has a clear
red-green implementation boundary and one commit. The second task is
verification only; edit source files during that task only when verification
uncovers a concrete failure that needs a separate review.
