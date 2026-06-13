# Milestone 1 Prelude: Activation Preflight Contract

Date: 2026-06-13

## Context

Milestone 1 is moving from inert plugin source manifests toward first-party core
plugins. The repository now has three prelude primitives:

- explicit plugin source catalog discovery;
- status taxonomy for source, lifecycle, declared capabilities, and active providers;
- durable plugin lifecycle state for `installed`, `enabled`, and `disabled`.

ADR-007 establishes that source discovery is inert. ADR-008 establishes that
installation and enablement are durable lifecycle state, not activation or
runtime loading. The next boundary to define is the gap between an enabled
plugin and a plugin that is eligible to activate.

This slice is a contract and diagnostic layer only. It must not activate
plugins.

## Goal

Add a read-only activation preflight report that answers:

> Given explicit source roots and durable lifecycle records, which enabled
> plugins are eligible to activate, and why are others blocked?

The report should make activation prerequisites visible before any runtime
loading, migration execution, capability provider registration, or plugin code
importing exists.

## Non-Goals

- No activation command.
- No plugin runtime imports.
- No Python entrypoint loading.
- No plugin migrations.
- No active capability provider registration.
- No permission grants.
- No state transition to `activated`, `runtime_loaded`, or `failed`.
- No Web Shell or frontend scaffold.
- No chat, model provider, artifact, memory, scene, SSE, WebSocket, worker, or
  event bus expansion.
- No magical repository-root plugin source scanning.

## Design

Activation preflight is a read-only report composed from two inputs:

1. Durable plugin lifecycle records from the local node database.
2. Plugin source manifests discovered from explicitly supplied source roots.

Only lifecycle records in state `enabled` are candidates for activation
eligibility. Records in `installed` or `disabled` remain durable lifecycle state
but are not activation candidates.

For each enabled plugin, preflight attempts to match a source manifest by
canonical plugin ID. The matched manifest is validated under
`ManifestValidationPhase.ACTIVATION`, not source validation. This preserves the
current rule that `entrypoints: {}` is valid for inert source discovery but not
valid for activation.

An enabled plugin is eligible only when:

- exactly one source manifest with the same canonical ID is available from the
  explicitly supplied roots;
- that manifest validates under activation rules;
- the manifest version matches the durable lifecycle version;
- source catalog discovery did not produce a conflict for that plugin ID.

Eligibility does not imply activation. It means only that a future activation
slice may proceed to its next validation step.

## Boundaries

Kernel code may define activation preflight report objects and pure matching
rules. It must not scan paths, read files, import runtime modules, open SQLite,
or know repository layout.

Application/runtime composition may:

- accept explicit source roots;
- scan `root/*/plugin.json` deterministically;
- read manifests as JSON data;
- validate manifests under activation phase;
- read lifecycle records through data-layer helpers;
- call kernel preflight rules.

Data-layer code remains the only place for SQLite imports and direct database
reads. HTTP surfaces must not import data-layer, app/runtime, bootstrap, or
plugins directly.

Top-level `plugins/` remains a source catalog, not a Python package.

## Proposed Report Shape

The implementation should keep the report boring and explicit. The exact names
may change during implementation, but the shape should stay close to:

```text
PluginActivationPreflightReport
  records: tuple[PluginActivationPreflightRecord, ...]
  eligible_count: int
  blocked_count: int
  skipped_count: int

PluginActivationPreflightRecord
  plugin_id: str
  lifecycle_state: PluginLifecycleState
  eligible: bool
  blockers: tuple[PluginActivationBlocker, ...]
  lifecycle_version: str
  manifest_version: str | None
  manifest_path: str | None

PluginActivationBlocker
  code: str
  detail: str
```

Suggested blocker codes:

- `source_manifest_missing`
- `source_manifest_conflict`
- `activation_manifest_invalid`
- `manifest_version_mismatch`

The report may include non-enabled plugins as skipped records if that makes
status output clearer, but status health should be determined only by enabled
plugins.

## Status And Doctor

Add a status check named `activation preflight`.

Expected behavior:

- If there are no enabled plugins, the check passes with `0 eligible, 0 blocked`.
- If all enabled plugins are eligible, the check passes with deterministic
  counts.
- If any enabled plugin is blocked, the check fails and reports the number of
  blocked plugins.
- The check must use only explicitly supplied source roots.
- The check must not import plugin runtime modules or make declared
  capabilities active.

The existing `activated plugins` and `runtime-loaded plugins` checks should
remain inert zero-count checks in this slice.

## Error Handling

Preflight must collect clean blockers instead of raising for expected
configuration problems.

Examples:

- Enabled lifecycle record has no source manifest in supplied roots:
  `source_manifest_missing`.
- Two source roots expose the same canonical ID:
  `source_manifest_conflict`.
- Source manifest is valid for source discovery but invalid for activation
  because `entrypoints: {}`:
  `activation_manifest_invalid`.
- Lifecycle version differs from activation manifest version:
  `manifest_version_mismatch`.

Unexpected data-layer read failures should remain status failures, consistent
with the existing lifecycle registry read behavior.

## Testing Plan

Add focused tests before implementation:

- An enabled plugin with a valid activation manifest is eligible.
- An enabled plugin with `entrypoints: {}` is blocked by activation validation.
- An enabled plugin missing from explicit source roots is blocked.
- Duplicate source manifests for the same canonical ID produce a conflict
  blocker.
- Lifecycle version mismatch produces a version blocker.
- Installed and disabled plugins do not become activation candidates.
- Declared capabilities from eligible plugins do not become active providers.
- Runtime entrypoint modules are not imported during preflight.
- Status reports `activation preflight` as pass/fail from the report.
- Architecture tests still prove SQLite imports stay in `data_layer`, kernel
  imports no concrete layers, HTTP imports no concrete layers, and branespace
  source does not import top-level `plugins`.

Full verification should include:

```sh
.venv/bin/python -m unittest discover -s tests
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pip check
git diff --check
```

## Expected Implementation Files

The implementation slice should be small and may touch:

- `branespace/kernel/domain/plugins.py`
- `branespace/kernel/services/plugins/activation_preflight.py`
- `branespace/app/runtime/plugin_sources.py`
- `branespace/app/runtime/status.py`
- lifecycle/status tests under `tests/`
- a new ADR if implementation reveals a decision not already covered here

It should not touch frontend files, plugin runtime code, model/chat/artifact
behavior, or SQLite schema unless a concrete bug is discovered.

## Completion Criteria

The slice is complete when status can explain activation eligibility for enabled
plugins without activating anything, loading runtime code, registering active
capability providers, running migrations, or scanning implicit source roots.
