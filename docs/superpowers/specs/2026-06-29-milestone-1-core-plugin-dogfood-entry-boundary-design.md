# Milestone 1 Core Plugin Dogfood Entry Boundary Design

Date: 2026-06-29

## Status

Drafted for review. ADR-062 is accepted.

## Target ADR

ADR-062: Milestone 1 Core Plugin Dogfood Entry Boundary

## Goal

Define the first Milestone 1 step without starting chat, models, artifacts,
scene, runtime providers, or Web Shell UX.

The design answers one question:

```text
How can branespace begin Milestone 1 core plugin dogfood while preserving the
source-catalog, lifecycle, runtime, permission, and shell boundaries already
established?
```

The answer is to start with inert core plugin contract declarations and guard
coverage, using `core.settings` as the existing source-only anchor.

## Current State

The repo is clean on `main` after the ADR-061 audit cleanup. The current core
plugin catalog contains:

```text
plugins/core.settings/plugin.json
```

Its canonical id is:

```text
ai.branespace.core.settings
```

The manifest currently has:

- no runtime entrypoints;
- no capability providers;
- no capability requirements;
- no brane types;
- no relation types;
- no event types;
- no projections;
- no streams;
- no migrations;
- empty `settings_schema`.

That source-only shape is intentional. ADR-022 kept `core.settings` out of the
runtime probe role so it could later own settings semantics without inheriting
diagnostic runtime behavior.

## Recommendation

Use `core.settings` as the first Milestone 1 core plugin dogfood anchor, but
keep it inert.

The first implementation plan should be limited to source catalog declarations
and tests. The likely smallest useful slice is:

1. Define the minimum source-only `core.settings` contract declarations that
   prove a core plugin can own settings-related contract data.
2. Prove those declarations are discovered as manifest data only.
3. Prove they do not activate runtime behavior, providers, migrations, setting
   writes, secrets, HTTP routes, or Web Shell controls.

If the existing manifest schema cannot express the minimum settings contract
clearly enough, the plan should stop and propose the smallest schema change
needed. It should not invent a broad contract subsystem.

## Options Considered

### Option A: First Conversation Slice

Start Milestone 1 by adding `core.chat` and a first conversation path.

Rejected. That would combine too many unowned boundaries: conversation branes,
message events, model inference, artifacts, permissions, shell presentation,
and provider routing.

### Option B: First Model Provider Slice

Start with `core.models.openai` or `core.models.ollama`.

Rejected. Real providers bring network, secrets, model routing, invocation,
settings, and permission risk before the core plugin contract boundary is
ready.

### Option C: First Artifact Contract Slice

Start with `core.artifacts` and a first artifact brane contract.

Deferred. This is a strong next candidate after the core plugin contract entry
boundary, but it still touches object persistence, projection, type ownership,
and eventual rendering.

### Option D: Core Plugin Contract Boundary

Start with `core.settings` as inert catalog data and define how core plugin
contracts enter Milestone 1.

Recommended. It creates a stable entry point without product behavior.

## Design Boundary

The next implementation must keep these boundaries:

- `plugins/` remains a source catalog.
- No `plugins/__init__.py`.
- No direct imports from top-level `plugins/`.
- Source plugin discovery reads `plugin.json` as data only.
- Runtime imports remain confined to the accepted app-service runtime loading
  path.
- A core plugin manifest may declare contracts only as inert data.
- Contract data must not create active providers, permissions, setting values,
  secrets, migrations, HTTP routes, shell controls, jobs, runs, moves, model
  calls, chat actions, artifact writes, or scene objects.
- Any runtime entrypoint for `core.settings` requires a separate ADR.

## Candidate Implementation Scope

The implementation plan should inspect existing manifest parsing and tests
before changing files. It may include only these work types:

- update `plugins/core.settings/plugin.json` with minimal settings-oriented
  source declarations if the current schema supports them;
- add or adjust tests that verify source discovery reports those declarations;
- add architecture tests that keep `core.settings` source-only and inert;
- update project docs only if current wording conflicts with Milestone 1 being
  active.

The plan should avoid adding new files under `plugins/` unless the design is
revised and approved.

## Explicit Non-Goals

This design does not add:

- `core.chat`;
- `core.artifacts`;
- `core.scene`;
- `core.models.openai`;
- `core.models.ollama`;
- runtime entrypoints;
- provider handlers;
- model calls;
- settings validators;
- settings writes;
- secrets;
- migrations;
- HTTP endpoints;
- Web Shell UI;
- artifact storage;
- brane creation behavior;
- scene objects;
- background workers;
- sandboxing;
- marketplace or cloud sync.

## Review Questions For The Plan

Before implementation, the plan should answer:

1. Can the current manifest schema express a useful inert settings contract?
2. Which existing tests already prove source discovery stays inert?
3. What additional guard is needed, if any, to keep `core.settings` source-only?
4. Does any proposed declaration imply behavior that belongs in a later ADR?
5. Is the slice small enough to complete without touching runtime, HTTP, or Web
   Shell code?

## Verification Expectations

For the eventual implementation, targeted verification should include:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_manifests tests.test_architecture
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_plugin_manifests.py tests/test_architecture.py
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_plugin_manifests.py tests/test_architecture.py
git diff --check
```

Full repository verification is only needed before committing an implementation
change, not before reviewing this design.
