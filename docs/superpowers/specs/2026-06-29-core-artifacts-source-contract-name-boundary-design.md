# Core Artifacts Source Contract Name Boundary Design

Date: 2026-06-29

## Status

Approved for implementation. ADR-066 is accepted as the contract-name boundary
before a source-only `core.artifacts` implementation plan.

## Target ADR

ADR-066: Core Artifacts Source Contract Name Boundary

## Goal

Choose the smallest exact artifact contract name that can safely precede a
source-only `core.artifacts` manifest.

The design answers one question:

```text
What artifact contract name is mature enough to declare now without pulling in
artifact persistence, versioning, embeddings, semantic search, providers, UI,
or runtime behavior?
```

The answer is:

```text
core.artifact
```

## Current State

ADR-065 is accepted. It defines artifacts as materialized content-bearing
semantic objects whose truth lives in durable branes, events, relations,
content references, provenance, and version facts. It keeps object storage,
embeddings, vector indexes, and semantic search as substrates or projections,
not truth.

ADR-065 does not add:

- `plugins/core.artifacts`;
- artifact brane contract declarations;
- artifact relation declarations;
- artifact event declarations;
- artifact persistence;
- object store changes;
- embeddings;
- semantic search;
- provider routing;
- HTTP or Web Shell behavior.

The current codebase already uses `core.artifact` as sample brane type data in
generic tests:

- `tests/test_branes_sqlite.py`;
- `tests/test_http_branes.py`;
- `tests/test_http_relations.py`.

Those usages are not contract ownership. They are substrate examples. No
source plugin currently declares or owns `core.artifact`.

The current source-only core plugin pattern is `plugins/core.settings`. It has
one manifest file, no runtime entrypoints, no capability providers, no
migrations, and no active behavior.

## Recommendation

Use ADR-066 to choose only the top-level artifact brane type:

```text
core.artifact
```

Use this owner for the future source-only manifest:

```text
ai.branespace.core.artifacts
```

Use this repository directory for that source plugin:

```text
plugins/core.artifacts
```

Do not choose any other artifact contract names in ADR-066.

`core.artifact` should mean materialized content identity in brane space. It
must not mean raw bytes, object-store rows, previews, embeddings, vector rows,
search results, renderers, providers, jobs, runs, moves, conversations,
memory, or generated apps.

## Design Options

### Option A: No Artifact Names Yet

Keep all artifact contract names deferred.

This preserves maximum optionality but blocks the smallest useful
`core.artifacts` source-catalog step. ADR-065 already settled the material
artifact noun strongly enough to name it.

### Option B: Full Artifact Vocabulary

Choose brane, relation, event, projection, and capability names for artifact
versions, object references, job inputs and outputs, embeddings, and search.

This is too broad. These names imply storage, lifecycle, provider, routing,
and query behavior that has not been designed.

### Option C: One Brane Type

Choose only `core.artifact`.

This is recommended. It is meaningful but bounded. It gives Milestone 1 a
first artifact source contract without creating behavior.

### Option D: Empty `core.artifacts` Manifest

Add an empty source manifest.

This is weaker than Option C. Empty source-only manifests are already proven by
`core.settings`; `core.artifacts` should enter with one accepted semantic
contract.

## Future Implementation Shape

If ADR-066 is accepted, the next implementation plan should add only:

```text
plugins/core.artifacts/plugin.json
```

The intended manifest shape is:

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
  "brane_types": ["core.artifact"],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

The plan should add focused guard coverage proving:

- repository source discovery includes `ai.branespace.core.artifacts`;
- the declared plugin contract catalog lists exactly one artifact brane type
  declaration for that manifest;
- `plugins/core.artifacts` contains only `plugin.json`;
- the manifest has no runtime entrypoints, providers, requirements,
  migrations, relation types, event types, projections, streams, settings
  schema, or active behavior.

## Explicit Deferrals

Do not choose names yet for:

- artifact versions;
- artifact representations;
- object content references;
- artifact derivation or supersession;
- artifact relation to conversations, memories, generated apps, jobs, runs,
  moves, agentic engines, or tools;
- artifact lifecycle events;
- representation extraction events;
- embedding lifecycle events;
- artifact projections;
- semantic index projections;
- artifact creation capabilities;
- representation extraction capabilities;
- embedding generation capabilities;
- semantic search capabilities;
- provider routing;
- settings or secrets.

These deferrals are part of the design, not missing work.

## Boundary Rules

The future `core.artifacts` manifest must remain catalog-only:

- no runtime imports;
- no activation shortcut;
- no object writes;
- no database migrations;
- no setting writes;
- no secret handling;
- no HTTP route;
- no Web Shell control;
- no command handler;
- no job, run, or move creation;
- no model or embedding provider selection;
- no semantic search.

The kernel must remain abstract. `core.artifact` is a plugin-owned contract
name, not a new kernel primitive.

## Verification Expectations

The follow-up implementation plan should run:

```text
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_contract_catalog tests.test_architecture
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_architecture.py
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_architecture.py
git diff --check
```

No frontend, npm, HTTP, object-store, embedding, or provider verification is
needed unless the implementation accidentally touches those areas.

## Review Checklist

Before approving ADR-066, verify:

1. `core.artifact` is broad enough for files, attachments, generated outputs,
   agentic engine job inputs and outputs, app outputs, multimodal captures,
   and physical-world records.
2. `core.artifact` is narrow enough to avoid raw object storage, embeddings,
   vector indexes, providers, and UI.
3. No relation, event, projection, capability, settings, or provider names are
   chosen prematurely.
4. The future implementation can stay source-only and inert.
5. The contract name fits ADR-064 lowercase dotted vocabulary.

## Next Step After Approval

If ADR-066 is approved, write a focused implementation plan for the
source-only `core.artifacts` manifest and guard tests. Do not implement the
manifest before that plan is reviewed.
