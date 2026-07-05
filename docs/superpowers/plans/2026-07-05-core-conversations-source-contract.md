# Core Conversations Source Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the source-only `core.conversations` plugin manifest declared by ADR-088 and prove it remains inert contract data.

**Architecture:** This slice adds only repo-local plugin source catalog data under `plugins/core.conversations/plugin.json`. The manifest declares `core.conversation`, `core.message`, `core.conversation.has_message`, and `core.message.has_content_object`; it adds no runtime entrypoints, capabilities, events, projections, streams, migrations, settings schema, HTTP routes, CLI commands, object writes, message persistence, or model coupling.

**Tech Stack:** Python unittest, existing plugin source discovery, existing declared plugin contract catalog, JSON plugin manifests, ruff, git.

---

## File Structure

- Create: `plugins/core.conversations/plugin.json`
  - Owns only the inert source contract declarations accepted by ADR-088.
  - Directory must contain only `plugin.json`.
- Modify: `tests/test_plugin_source_catalog.py`
  - Adds repository-level source catalog assertions for the new manifest.
  - Proves the declared brane and relation contracts appear in `DeclaredPluginContractCatalog`.
- Modify: `tests/test_architecture.py`
  - Adds an architecture guard proving the plugin directory remains manifest-only and behavior-free.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/app/**`
- `branespace/surfaces/**`
- `shell/**`
- provider runtime plugins

## Task 1: Add Failing Source Contract Tests

**Files:**
- Modify: `tests/test_plugin_source_catalog.py`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add source catalog constants**

In `tests/test_plugin_source_catalog.py`, place these constants immediately after the existing core artifact constants:

```python
CORE_CONVERSATIONS_PLUGIN_ID = "ai.branespace.core.conversations"
CORE_CONVERSATION_BRANE_TYPE = "core.conversation"
CORE_MESSAGE_BRANE_TYPE = "core.message"
CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE = "core.conversation.has_message"
CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.message.has_content_object"
```

- [ ] **Step 2: Add the repository source catalog test**

In `tests/test_plugin_source_catalog.py`, add this test inside `PluginSourceCatalogTests`, immediately after `test_repository_core_artifacts_declares_source_only_artifact_contracts`:

```python
    def test_repository_core_conversations_declares_source_only_conversation_contracts(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_CONVERSATIONS_PLUGIN_ID, records_by_id)
        manifest = records_by_id[CORE_CONVERSATIONS_PLUGIN_ID].manifest
        contract_catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(
            manifest.brane_types,
            (
                CORE_CONVERSATION_BRANE_TYPE,
                CORE_MESSAGE_BRANE_TYPE,
            ),
        )
        self.assertEqual(
            manifest.relation_types,
            (
                CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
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
                    CORE_CONVERSATION_BRANE_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_MESSAGE_BRANE_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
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

- [ ] **Step 3: Add the architecture manifest guard**

In `tests/test_architecture.py`, add this test immediately after `test_core_artifacts_manifest_remains_source_only_artifact_contract_data`:

```python
    def test_core_conversations_manifest_remains_source_only_conversation_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.conversations")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(
            manifest["brane_types"],
            [
                "core.conversation",
                "core.message",
            ],
        )
        self.assertEqual(
            manifest["relation_types"],
            [
                "core.conversation.has_message",
                "core.message.has_content_object",
            ],
        )
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
```

- [ ] **Step 4: Run the failing source catalog test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_conversations_declares_source_only_conversation_contracts -v
```

Expected: FAIL because `ai.branespace.core.conversations` is not discovered yet.

- [ ] **Step 5: Run the failing architecture guard**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_conversations_manifest_remains_source_only_conversation_contract_data -v
```

Expected: FAIL with `FileNotFoundError` for `plugins/core.conversations/plugin.json`.

## Task 2: Add The Source-Only Manifest

**Files:**
- Create: `plugins/core.conversations/plugin.json`

- [ ] **Step 1: Create the plugin directory and manifest**

Create `plugins/core.conversations/plugin.json` with exactly:

```json
{
  "id": "ai.branespace.core.conversations",
  "name": "Core Conversations",
  "version": "0.1.0",
  "type": "feature",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [
    "core.conversation",
    "core.message"
  ],
  "relation_types": [
    "core.conversation.has_message",
    "core.message.has_content_object"
  ],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

Do not add any other file under `plugins/core.conversations/`.

- [ ] **Step 2: Run the source catalog test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_conversations_declares_source_only_conversation_contracts -v
```

Expected: PASS.

- [ ] **Step 3: Run the architecture guard**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_conversations_manifest_remains_source_only_conversation_contract_data -v
```

Expected: PASS.

## Task 3: Focused Verification

**Files:**
- Verify: `plugins/core.conversations/plugin.json`
- Verify: `tests/test_plugin_source_catalog.py`
- Verify: `tests/test_architecture.py`

- [ ] **Step 1: Run focused plugin source and contract tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_contract_catalog -v
```

Expected: PASS.

- [ ] **Step 2: Run the architecture test module**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 3: Run focused ruff checks**

Run:

```bash
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_architecture.py
```

Expected: PASS with no reported issues.

- [ ] **Step 4: Run focused ruff format check**

Run:

```bash
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_architecture.py
```

Expected: PASS with files already formatted.

- [ ] **Step 5: Run diff whitespace check**

Run:

```bash
git diff --check
```

Expected: no output and exit code `0`.

- [ ] **Step 6: Scan for accidental runtime behavior**

Run:

```bash
rg -n "core\\.conversations|ai\\.branespace\\.core\\.conversations|core\\.conversation|core\\.message|conversation\\.create|conversation\\.message\\.created|conversation\\.list|conversation\\.tokens" branespace plugins shell tests
```

Expected: runtime/source matches only in:

- `plugins/core.conversations/plugin.json`
- `tests/test_plugin_source_catalog.py`
- `tests/test_architecture.py`

Existing fixture mentions in `tests/test_plugin_contract_catalog.py` are
acceptable only when they are generic contract-catalog fixtures and not runtime
behavior.

## Task 4: Commit

**Files:**
- Commit: `plugins/core.conversations/plugin.json`
- Commit: `tests/test_plugin_source_catalog.py`
- Commit: `tests/test_architecture.py`

- [ ] **Step 1: Inspect status**

Run:

```bash
git status --short --branch
```

Expected: only the new manifest and the two test files are modified.

- [ ] **Step 2: Stage the implementation**

Run:

```bash
git add plugins/core.conversations/plugin.json tests/test_plugin_source_catalog.py tests/test_architecture.py
```

- [ ] **Step 3: Commit**

Run:

```bash
git commit -m "Declare core conversations source contract"
```

- [ ] **Step 4: Verify clean final state**

Run:

```bash
git status --short --branch
git log --oneline -3
```

Expected:

- clean `main` worktree;
- latest commit is `Declare core conversations source contract`.

## Out Of Scope

Do not add:

- conversation/message creation services;
- CLI commands;
- HTTP endpoints;
- Web Shell behavior;
- object writes;
- message body schema;
- authorship, participants, ordering, threading, editing, deletion, compaction,
  inbox, or main-conversation behavior;
- model inference coupling;
- memory, embeddings, search, generated app, artifact attachment, or stream
  behavior;
- runtime entrypoints, migrations, settings schema, event types, projections,
  or streams.
