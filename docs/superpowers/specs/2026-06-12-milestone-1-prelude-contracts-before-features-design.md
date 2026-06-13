# Milestone 1 Prelude: Contracts Before Features Design

**Status:** Draft for user review

**Goal:** Establish the first Milestone 1 source and contract boundaries before adding core plugin behavior or the Web Shell implementation.

**Architecture:** Milestone 1 Prelude introduces an inert top-level first-party plugin source catalog and documents the future Web Shell boundary. Source-discovered manifests are available contracts only; they are not installed, enabled, activated, runtime-loaded, or registered as active capability providers. The existing kernel stays abstract, and the active capability path remains separate from source catalog discovery.

**Tech Stack:** Python 3.14, unittest, existing manifest validation, existing capability and permission services, Markdown ADR/spec documentation.

---

## Scope

This prelude prepares the repository for Milestone 1 without implementing feature behavior.

The implementation will:

- Add ADRs for the Web Shell source location and inert plugin source catalog.
- Update project docs so top-level `plugins/` and future `shell/` are first-class boundaries.
- Add `plugins/core.settings/plugin.json` as an inert source manifest.
- Add deterministic source catalog discovery that loads manifest contracts from explicitly supplied source roots.
- Add a declared capability catalog separate from the active provider registry.
- Add tests proving source-discovered plugins are inert by default.

The implementation will not add frontend code, runtime plugin code, or new product behavior.

## Non-Goals

This prelude must not add:

- Vite, SolidJS, TypeScript, or `shell/web/` scaffold.
- Core settings runtime code.
- Plugin migrations.
- Chat UI or chat semantics.
- Model provider code or model provider UI.
- Three.js or scene code.
- WebSocket, SSE, stream reconnect, or event bus expansion.
- Plugin runtime execution, workers, activation, or import of plugin entrypoints.
- HTTP mutation endpoints, CORS/auth changes, or repo-root scanning in `/api/v1/status`.

## Repository Boundaries

Top-level `plugins/` is a repo-local source catalog. It is not a Python package and must not contain `plugins/__init__.py`. Modern Python may still treat a directory without `__init__.py` as an importable namespace package when the repository root is on `sys.path`; the project invariant is therefore not "plugins is unimportable." The invariant is that branespace source modules must not import `plugins` or `plugins.*`, and source discovery must read `plugin.json` files as data without importing plugin runtime modules.

The first source plugin path is:

```text
plugins/core.settings/plugin.json
```

The canonical manifest ID is:

```text
ai.branespace.core.settings
```

The directory name `core.settings` is a source alias only. The manifest contract will not add `short_id` yet.

Future Web Shell source will live under:

```text
shell/web/
```

The shell source is not part of the Python package. Later built assets may be packaged under:

```text
branespace/assets/shell/
```

The existing backend HTTP surface remains:

```text
branespace/surfaces/http/
```

That HTTP surface is a protocol boundary into the local node. It is not the Web Shell source.

## Plugin Lifecycle Terms

The docs and code should use these terms consistently:

- `source_discovered`: a manifest was found in an explicitly supplied source catalog path and validated as a source manifest.
- `installed`: a plugin has been copied, linked, or registered into a local branespace home installation area.
- `enabled`: an installed plugin is selected for participation in the local node.
- `activated`: an enabled plugin has passed activation validation and may expose contracts for active use.
- `runtime_loaded`: plugin runtime code has been imported or loaded into a process.
- `disabled`: a plugin is installed but not currently enabled.
- `failed`: a plugin lifecycle step failed with an inspectable error.

For this prelude, `plugins/core.settings/plugin.json` reaches only `source_discovered`.

## Manifest Validation Phases

Manifest validation is split into two phases:

1. Source manifest validation.
2. Activation/runtime validation.

Source manifest validation checks that a manifest is well-formed as a contract. It allows:

```json
"entrypoints": {}
```

An inert source manifest may have no backend or frontend runtime entrypoints.

Activation/runtime validation is a later phase. It may require backend or frontend entrypoints depending on declared behavior. For example, a plugin that declares runtime-provided capabilities may eventually need a backend entrypoint before activation.

This slice must not globally weaken future activation/runtime validation. The change is limited to source manifest validation.

## Plugin Classification Metadata

The current manifest schema requires a singular `type` field. This slice will not remove or rename that field.

`type` is non-authoritative metadata only. It must not:

- grant permissions;
- activate a plugin;
- make capabilities invokable;
- determine trust;
- replace declared capabilities, entrypoints, migrations, surfaces, streams, projections, or activation validation;
- control behavior, permission policy, runtime loading, or architecture.

Actual behavior must be derived from explicit contracts:

- capabilities;
- permissions;
- effect classes when introduced;
- entrypoints;
- migrations;
- brane types;
- relation types;
- event types;
- projections;
- streams;
- activation/runtime validation;
- explicit policy.

A later manifest revision may replace or supplement `type` with plural metadata such as `facets` or `categories`. Facets such as `model.provider`, `ui.surface`, `channel.gateway`, `storage.backend`, or `embodiment.connector` should be catalog, search, and UI hints only. They must not grant permissions, activate a plugin, make capabilities invokable, determine trust, or replace contract validation.

## Core Settings Manifest

`core.settings` is the future settings experience, settings UI, or settings plugin surface. It is not the kernel settings registry.

Settings truth remains kernel-owned:

- scoped setting values;
- secret-reference enforcement;
- setting write events;
- setting persistence.

The first `core.settings` source manifest should be inert:

```json
{
  "id": "ai.branespace.core.settings",
  "name": "Core Settings",
  "version": "0.1.0",
  "type": "feature",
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
  "permissions": [],
  "migrations": [],
  "settings_schema": {}
}
```

## Capability Model

Milestone 1 Prelude separates declared capability knowledge from invokable capability providers.

Conceptually:

```text
CapabilityCatalog
  declared capabilities from known manifests

ActiveCapabilityRegistry
  currently invokable providers
```

In code, the existing `CapabilityRegistry` remains the active provider registry for now. It should not be populated from source discovery by default.

The new source catalog path may expose declared capability information, but declared capabilities are not invokable. Permission decisions must continue to use the active provider registry, not the source catalog.

The source catalog can report:

- known source manifests;
- declared provided capabilities;
- declared required capabilities;
- duplicate canonical IDs;
- manifest validation failures.

It must not:

- call `CapabilityRegistry.from_manifests(...)` as part of source discovery;
- import plugin runtime code;
- install, enable, activate, or runtime-load plugins;
- turn source-declared low-risk capabilities into default-allowed permissions.

Tests should include a fixture manifest with a declared fake capability even though `core.settings` declares none. That fixture proves declared capabilities can be visible in the catalog without becoming active providers.

## Source Catalog Discovery

Source catalog discovery is explicitly supplied and deterministic.

It must:

- accept one or more explicit source root paths;
- avoid magical repo-root scanning;
- discover only `root/*/plugin.json` for now;
- sort roots and manifest paths deterministically;
- read manifest JSON files as data;
- call kernel manifest validation with parsed data;
- collect invalid manifests as clean errors;
- collect duplicate canonical IDs as conflicts;
- return source-discovered catalog records without importing runtime modules.

It must not:

- infer a repository root;
- scan arbitrary nested plugin paths;
- scan installed/enabled local home plugin directories unless those paths are explicitly supplied by composition;
- import module paths from manifest `entrypoints`;
- populate the active capability registry.

Filesystem scanning belongs outside the kernel. The kernel may parse and validate manifest data and define domain/catalog objects. `branespace.app.runtime` may resolve explicit source roots, scan `root/*/plugin.json`, read files, and call kernel validation.

## Status Taxonomy

The status vocabulary should distinguish:

- source-discovered manifests;
- installed plugins;
- enabled plugins;
- activated plugins;
- runtime-loaded plugins;
- declared capabilities;
- active capability providers.

This prelude may document these terms and expose them in source catalog tests, but `/api/v1/status` must not magically scan the repo root.

Any status view of source catalogs must receive catalog paths through explicit composition or configuration. The local node status should not assume that a checked-out repository exists beside an installed package.

## ADR Plan

ADR numbering was checked against the current repository. ADR-001 through ADR-005 already exist, so the next ADRs are ADR-006 and ADR-007.

### ADR-006: Web Shell Lives Under `shell/web`

Decision:

- Browser frontend source will live under top-level `shell/web/`.
- The Web Shell is the human-facing operating shell, not the kernel, not the application core, and not durable truth.
- Backend HTTP remains under `branespace/surfaces/http/`.
- Later built shell assets may be packaged under `branespace/assets/shell/`.

Consequences:

- The shell renders projections and emits user intent.
- The shell must not know SQLite schemas, migration internals, Python service internals, or plugin implementation modules.
- The first Web Shell implementation will be a blank status shell, not the 3D scene.

### ADR-007: Plugin Source Catalog Is Inert

Decision:

- Top-level `plugins/` is a repo-local source catalog, not a Python package.
- Source discovery validates manifests from explicitly supplied source roots.
- Source discovery is not installation, enablement, activation, runtime loading, or active capability provider registration.
- `entrypoints: {}` is valid for inert source manifests.
- Declared capabilities belong to a catalog until activation promotes providers into the active registry.
- The current `type` field is non-authoritative metadata; later manifest revisions may introduce plural facets or categories as catalog/search/UI hints.

Consequences:

- `plugins/core.settings/plugin.json` can exist safely before runtime code.
- Source-discovered manifests cannot grant invokable capabilities.
- Activation/runtime validation remains a later lifecycle phase.
- Source catalog discovery reads manifests as data and does not import plugin runtime modules.

## Proposed Implementation Files

Documentation files to create:

```text
docs/adr/ADR-006-web-shell-lives-under-shell-web.md
docs/adr/ADR-007-plugin-source-catalog-is-inert.md
```

Documentation files to modify:

```text
AGENTS.md
BRANESPACE_PROJECT_BLUEPRINT.md
README.md
```

Source catalog files to create:

```text
plugins/core.settings/plugin.json
```

Kernel or app files likely to modify:

```text
branespace/kernel/domain/plugins.py
branespace/kernel/services/plugins/manifest_loader.py
```

Kernel or app files likely to create:

```text
branespace/app/runtime/plugin_sources.py
branespace/kernel/services/capabilities/catalog.py
branespace/kernel/services/plugins/source_catalog.py
```

Test files likely to modify:

```text
tests/test_architecture.py
tests/test_plugin_manifests.py
```

Test files likely to create:

```text
tests/test_plugin_source_catalog.py
tests/test_capability_catalog.py
```

The implementation plan may reduce this list if an existing file can absorb a small change without weakening boundaries.

## Testing Requirements

Tests must prove:

- Source manifest discovery works from explicitly supplied source roots.
- Source discovery does not scan the repository root implicitly.
- Source discovery uses deterministic sorted order over roots and `root/*/plugin.json` paths.
- Invalid manifests are collected as clean errors.
- Duplicate canonical manifest IDs are collected as conflicts.
- Top-level `plugins/` does not contain `plugins/__init__.py`.
- Branespace source modules do not import `plugins` or `plugins.*`.
- Plugin runtime code is not imported during source discovery.
- A source-discovered plugin is not installed by default.
- A source-discovered plugin is not enabled by default.
- A source-discovered plugin is not activated by default.
- A source-discovered plugin is not runtime-loaded by default.
- Declared capabilities are visible in the catalog but are not active providers by default.
- A fixture manifest with a declared fake capability remains catalog-only and does not affect `CapabilityRegistry`.
- Kernel code does not import concrete layers or top-level plugins.
- HTTP surfaces do not import concrete feature plugins or top-level plugins.

Regression verification should include:

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m pip check
git diff --check
```

## Risks And Guardrails

The main risk is accidentally turning source manifests into runtime behavior. The guardrail is to make source discovery return catalog records, not active registries.

The second risk is widening the manifest contract too early. The guardrail is to allow empty `entrypoints` without adding `short_id`, activation requirements, runtime descriptors, plugin migrations, or frontend package metadata.

The third risk is coupling local status to the checked-out repository. The guardrail is explicit catalog path composition only.

The fourth risk is treating `core.settings` as the settings registry. The guardrail is to document that `core.settings` is future experience/plugin-surface source only; kernel settings remain kernel-owned.

## Review Gate

Implementation should not start until this design and the ADR plan are reviewed and approved.
