# Core Artifacts Source Contract Boundary Audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Audit the ADR-065 through ADR-070 core artifact source-contract boundary without adding behavior.

**Architecture:** Keep this audit read-only. Use independent passes over artifact ADRs, specs, plans, source manifest data, guard tests, generic brane/relation substrate, and repository behavior leaks. Produce findings with file references, then decide whether a separate cleanup ADR or implementation plan is needed.

**Tech Stack:** `rg`, `sed`, Python `unittest`, JSON manifest data, existing source catalog and architecture tests, no new dependencies.

---

## Boundary Audit Summary

The accepted ADR-070 boundary says:

- no manifest declarations;
- no brane type names;
- no relation type names;
- no event type names;
- no projections;
- no streams;
- no capabilities;
- no settings or secrets;
- no migrations;
- no runtime entrypoints;
- no artifact creation behavior;
- no artifact version creation behavior;
- no relation creation behavior;
- no object writes;
- no import or upload behavior;
- no MIME, file-name, media-kind, extraction, chunking, preview, or rendering
  behavior;
- no current-version semantics;
- no version ordering, supersession, or derivation;
- no embedding generation, vector indexes, or semantic search;
- no provider routing;
- no memory, chat, agent runtime, or generated app behavior;
- no HTTP routes;
- no Web Shell behavior;
- no background workers;
- no cloud sync.

The audit should inspect documentation, manifest data, code, and tests, then
report findings. It should not edit source files. If cleanup is needed, create
a separate follow-up plan after the audit.

Because this plan is read-only, Subagent-Driven workers must not stage,
commit, or modify files. Each worker returns findings only.

## File Structure

Read only:

- `docs/adr/ADR-065-artifact-materiality-and-semantic-index-boundary.md`
- `docs/adr/ADR-066-core-artifacts-source-contract-name-boundary.md`
- `docs/adr/ADR-067-artifact-content-reference-and-version-boundary.md`
- `docs/adr/ADR-068-artifact-identity-and-materiality-contract-boundary.md`
- `docs/adr/ADR-069-artifact-version-ownership-relation-boundary.md`
- `docs/adr/ADR-070-core-artifacts-source-contract-boundary-audit.md`
- `docs/superpowers/specs/2026-06-29-artifact-materiality-and-semantic-index-boundary-design.md`
- `docs/superpowers/specs/2026-06-29-core-artifacts-source-contract-name-boundary-design.md`
- `docs/superpowers/specs/2026-06-29-artifact-content-reference-and-version-boundary-design.md`
- `docs/superpowers/specs/2026-06-29-artifact-identity-and-materiality-contract-boundary-design.md`
- `docs/superpowers/specs/2026-06-30-artifact-version-ownership-relation-boundary-design.md`
- `docs/superpowers/specs/2026-06-30-core-artifacts-source-contract-boundary-audit-design.md`
- `docs/superpowers/plans/2026-06-29-core-artifacts-source-contract-boundary.md`
- `docs/superpowers/plans/2026-06-29-artifact-content-reference-version-source-contracts.md`
- `docs/superpowers/plans/2026-06-30-artifact-version-ownership-source-contract.md`
- `plugins/core.artifacts/plugin.json`
- `tests/test_plugin_source_catalog.py`
- `tests/test_architecture.py`
- `branespace/kernel/domain/branes.py`
- `branespace/kernel/services/branes/service.py`
- `branespace/data_layer/sqlite/relations/store.py`
- `branespace/data_layer/sqlite/migrations/0001_baseline.sql`
- `tests/test_branes.py`
- `tests/test_branes_sqlite.py`

Do not modify files during this audit.

---

### Task 1: Repo State And Artifact ADR Chain Audit

**Files:**

- Read: `docs/adr/ADR-065-artifact-materiality-and-semantic-index-boundary.md`
- Read: `docs/adr/ADR-066-core-artifacts-source-contract-name-boundary.md`
- Read: `docs/adr/ADR-067-artifact-content-reference-and-version-boundary.md`
- Read: `docs/adr/ADR-068-artifact-identity-and-materiality-contract-boundary.md`
- Read: `docs/adr/ADR-069-artifact-version-ownership-relation-boundary.md`
- Read: `docs/adr/ADR-070-core-artifacts-source-contract-boundary-audit.md`
- Read: `docs/superpowers/specs/2026-06-29-artifact-materiality-and-semantic-index-boundary-design.md`
- Read: `docs/superpowers/specs/2026-06-29-core-artifacts-source-contract-name-boundary-design.md`
- Read: `docs/superpowers/specs/2026-06-29-artifact-content-reference-and-version-boundary-design.md`
- Read: `docs/superpowers/specs/2026-06-29-artifact-identity-and-materiality-contract-boundary-design.md`
- Read: `docs/superpowers/specs/2026-06-30-artifact-version-ownership-relation-boundary-design.md`
- Read: `docs/superpowers/specs/2026-06-30-core-artifacts-source-contract-boundary-audit-design.md`
- Read: `docs/superpowers/plans/2026-06-29-core-artifacts-source-contract-boundary.md`
- Read: `docs/superpowers/plans/2026-06-29-artifact-content-reference-version-source-contracts.md`
- Read: `docs/superpowers/plans/2026-06-30-artifact-version-ownership-source-contract.md`

- [ ] **Step 1: Confirm repo state**

Run:

```sh
git status --short --branch
git log --oneline -12
```

Expected: branch is `main`; worktree is clean before audit execution; recent
history includes `Draft core artifacts source contract audit`, `Declare
artifact version ownership relation contract`, and the accepted artifact
boundary commits.

- [ ] **Step 2: Extract accepted artifact vocabulary and non-goals**

Run:

```sh
rg -n "## Status|## Decision|Non-Goals|core\\.artifact|core\\.artifact\\.version|core\\.artifact\\.has_version|core\\.artifact\\.has_content_object|current-version|current version|supersession|embedding|semantic search|provider|object writes|HTTP|Web Shell|runtime entrypoints" docs/adr/ADR-065-artifact-materiality-and-semantic-index-boundary.md docs/adr/ADR-066-core-artifacts-source-contract-name-boundary.md docs/adr/ADR-067-artifact-content-reference-and-version-boundary.md docs/adr/ADR-068-artifact-identity-and-materiality-contract-boundary.md docs/adr/ADR-069-artifact-version-ownership-relation-boundary.md docs/adr/ADR-070-core-artifacts-source-contract-boundary-audit.md docs/superpowers/specs/2026-06-29-artifact-materiality-and-semantic-index-boundary-design.md docs/superpowers/specs/2026-06-29-core-artifacts-source-contract-name-boundary-design.md docs/superpowers/specs/2026-06-29-artifact-content-reference-and-version-boundary-design.md docs/superpowers/specs/2026-06-29-artifact-identity-and-materiality-contract-boundary-design.md docs/superpowers/specs/2026-06-30-artifact-version-ownership-relation-boundary-design.md docs/superpowers/specs/2026-06-30-core-artifacts-source-contract-boundary-audit-design.md
```

Expected: ADR-065 through ADR-070 are accepted; the vocabulary is exactly
`core.artifact`, `core.artifact.version`, `core.artifact.has_version`, and
`core.artifact.has_content_object`; currentness, supersession, embeddings,
semantic search, providers, object writes, HTTP, Web Shell, and runtime
entrypoints remain deferred.

- [ ] **Step 3: Compare docs against implementation plans**

Run:

```sh
rg -n "core\\.artifact|core\\.artifact\\.version|core\\.artifact\\.has_version|core\\.artifact\\.has_content_object|source-only|inert|manifest-only|no runtime|no behavior|current-version|embedding|semantic search|object writes|HTTP|Web Shell" docs/superpowers/plans/2026-06-29-core-artifacts-source-contract-boundary.md docs/superpowers/plans/2026-06-29-artifact-content-reference-version-source-contracts.md docs/superpowers/plans/2026-06-30-artifact-version-ownership-source-contract.md
```

Expected: plans match the accepted ADR sequence and only add source manifest
declarations plus guard coverage.

- [ ] **Step 4: Record ADR-chain findings**

Return findings in this shape:

```text
Task 1 findings:
- no issue: ADR chain consistently preserves artifact source contracts as inert vocabulary.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 2: Manifest And Source Catalog Guard Audit

**Files:**

- Read: `plugins/core.artifacts/plugin.json`
- Read: `tests/test_plugin_source_catalog.py`
- Read: `tests/test_architecture.py`
- Read: `branespace/kernel/domain/plugins.py`
- Read: `branespace/kernel/services/plugins/source_catalog.py`
- Read: `branespace/kernel/services/plugins/contract_catalog.py`

- [ ] **Step 1: Inspect plugin directory shape**

Run:

```sh
find plugins/core.artifacts -maxdepth 2 -type f -print
```

Expected: the only file is `plugins/core.artifacts/plugin.json`.

- [ ] **Step 2: Inspect manifest data and guard assertions**

Run:

```sh
rg -n "CORE_ARTIFACT|core\\.artifact|core_artifacts|ai\\.branespace\\.core\\.artifacts|entrypoints|capabilities|brane_types|relation_types|event_types|projections|streams|migrations|settings_schema|plugin_files" plugins/core.artifacts/plugin.json tests/test_plugin_source_catalog.py tests/test_architecture.py
```

Expected: manifest declares exactly two brane types and two relation types;
entrypoints, capabilities, event types, projections, streams, migrations, and
settings schema remain empty; architecture guard proves the plugin directory
contains only `plugin.json`.

- [ ] **Step 3: Inspect source catalog and contract catalog behavior**

Run:

```sh
rg -n "DeclaredPluginContractCatalog|from_manifests|PluginContractKind|brane_types|relation_types|event_types|projections|streams|discover_source_plugins|plugin\\.json|entrypoints|importlib|__import__" branespace/kernel/domain/plugins.py branespace/kernel/services/plugins/source_catalog.py branespace/kernel/services/plugins/contract_catalog.py tests/test_plugin_source_catalog.py
```

Expected: source discovery reads manifest JSON as data; declared contracts are
cataloged from manifest fields; no runtime import path is used by source
discovery or contract cataloging.

- [ ] **Step 4: Run focused manifest and guard tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_artifacts_declares_source_only_artifact_contracts tests.test_architecture.ArchitectureBoundaryTests.test_core_artifacts_manifest_remains_source_only_artifact_contract_data
```

Expected: tests pass.

- [ ] **Step 5: Record manifest and guard findings**

Return findings in this shape:

```text
Task 2 findings:
- no issue: core.artifacts manifest and guard tests preserve source-only contract data.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 3: Generic Brane, Relation, Object Target, And Event Substrate Audit

**Files:**

- Read: `branespace/kernel/domain/branes.py`
- Read: `branespace/kernel/services/branes/service.py`
- Read: `branespace/data_layer/sqlite/relations/store.py`
- Read: `branespace/data_layer/sqlite/migrations/0001_baseline.sql`
- Read: `tests/test_branes.py`
- Read: `tests/test_branes_sqlite.py`

- [ ] **Step 1: Inspect generic brane and relation domain facts**

Run:

```sh
rg -n "BRANE_CREATED_EVENT_TYPE|RELATION_CREATED_EVENT_TYPE|kernel\\.brane\\.created|kernel\\.relation\\.created|class Brane|class Relation|class RelationParticipant|RelationTargetType|OBJECT|target_type|participants|relation_to_event_payload" branespace/kernel/domain/branes.py tests/test_branes.py
```

Expected: brane and relation creation use generic event types; relation
participants support `object` targets; artifact-specific event types are not
required by the domain model.

- [ ] **Step 2: Inspect brane service and SQLite relation persistence**

Run:

```sh
rg -n "create_brane|create_relation|append|BRANE_CREATED_EVENT_TYPE|RELATION_CREATED_EVENT_TYPE|RelationTargetType|target_type|object|relation_participants|kernel\\.relation\\.created|kernel\\.brane\\.created" branespace/kernel/services/branes/service.py branespace/data_layer/sqlite/relations/store.py branespace/data_layer/sqlite/migrations/0001_baseline.sql tests/test_branes_sqlite.py
```

Expected: generic brane/relation services and SQLite schema can represent the
artifact graph with brane-to-brane and brane-to-object relation participants;
no artifact-specific table or migration exists.

- [ ] **Step 3: Run focused brane and relation substrate tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_branes tests.test_branes_sqlite
```

Expected: tests pass.

- [ ] **Step 4: Record substrate findings**

Return findings in this shape:

```text
Task 3 findings:
- no issue: generic brane, relation, object-target, and event substrate fits the current artifact vocabulary.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 4: Runtime Behavior Leak Audit

**Files:**

- Read: `branespace/`
- Read: `plugins/`
- Read: `shell/web/`
- Read: `tests/`

- [ ] **Step 1: Search for artifact runtime behavior outside docs and manifest guard tests**

Run:

```sh
rg -n "core\\.artifact|core\\.artifact\\.version|core\\.artifact\\.has_version|core\\.artifact\\.has_content_object|artifact creation|artifact version|current_version|current-version|has_content_object|has_version|embedding|semantic search|vector index|object write|upload|import artifact|artifact route|artifact service" branespace plugins shell tests --glob '!shell/web/node_modules/**' --glob '!shell/web/dist/**' --glob '!shell/web/.vite/**' --glob '!shell/web/coverage/**'
```

Expected: artifact contract names appear only as source manifest data, source
catalog tests, architecture guard tests, or generic sample data; no artifact
runtime service, route, Web Shell behavior, object write, embedding, semantic
search, provider, current-version, or artifact-specific persistence behavior
appears.

- [ ] **Step 2: Search for direct source plugin imports or runtime entrypoints**

Run:

```sh
rg -n "from plugins|import plugins|plugins\\.core\\.artifacts|ai\\.branespace\\.core\\.artifacts|entrypoints.*core\\.artifacts|importlib.*core\\.artifacts|__import__.*core\\.artifacts" branespace plugins shell tests --glob '!shell/web/node_modules/**' --glob '!shell/web/dist/**' --glob '!shell/web/.vite/**' --glob '!shell/web/coverage/**'
```

Expected: no direct imports from top-level `plugins/`; no runtime import of
`core.artifacts`; source discovery remains inert.

- [ ] **Step 3: Search for accidental HTTP or Web Shell artifact surfaces**

Run:

```sh
rg -n "artifact|core\\.artifact|upload|semantic search|embedding|vector|current version|current_version" branespace/app/server branespace/surfaces/http shell/web/src --glob '!shell/web/node_modules/**' --glob '!shell/web/dist/**' --glob '!shell/web/.vite/**' --glob '!shell/web/coverage/**'
```

Expected: no artifact HTTP route, schema, app-service command, bridge, panel,
or Web Shell control exists.

- [ ] **Step 4: Record behavior leak findings**

Return findings in this shape:

```text
Task 4 findings:
- no issue: no accidental artifact runtime behavior or inbound surface exists.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 5: Synthesis And Next-Step Recommendation

**Files:**

- Read: findings from Tasks 1 through 4.
- Read: `docs/adr/ADR-070-core-artifacts-source-contract-boundary-audit.md`
- Read: `docs/superpowers/specs/2026-06-30-core-artifacts-source-contract-boundary-audit-design.md`

- [ ] **Step 1: Consolidate findings**

Group findings by category:

```text
boundary drift
guard gap
over-broad guard
naming drift
duplication risk
underdefined next behavior
no issue
```

Expected: duplicate findings are merged, and each remaining issue has a file
reference and a concrete recommendation.

- [ ] **Step 2: Apply decision rule**

Use this decision rule:

```text
blocker or material boundary drift -> propose separate cleanup ADR before code
minor guard or naming issue -> propose a small follow-up docs or guard plan
underdefined next behavior -> propose another contract-boundary ADR
no material issues -> recommend trusted local artifact graph creation design as the next ADR
```

- [ ] **Step 3: Report audit result**

Return a concise audit report:

```text
Summary:
- One sentence describing whether ADR-065 through ADR-070 remain aligned.

Findings:
- [severity] [category] path/to/file:123 Finding sentence. Recommendation sentence.

No-issue areas:
- Reviewed boundary name and files.

Verification:
- Command name and pass/fail result.

Recommended next step:
- No code change, cleanup ADR, cleanup implementation plan, another contract boundary, or trusted local artifact graph creation design.
```

Do not edit files.

## Plan Self-Review

- Spec coverage: ADR chain, companion specs, implementation plans, manifest
  data, guard tests, generic substrate, behavior leak scan, and synthesis are
  all covered.
- Placeholder scan: no placeholders remain.
- Scope check: the plan is read-only and does not include implementation
  tasks, behavior, new contracts, migrations, HTTP, Web Shell, object writes,
  embeddings, semantic search, providers, memory, chat, agents, or generated
  apps.
- Type consistency: command and file names match the current repository paths.
