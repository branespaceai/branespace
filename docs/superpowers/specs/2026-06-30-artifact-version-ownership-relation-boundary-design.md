# Artifact Version Ownership Relation Boundary Design

Date: 2026-06-30

## Status

Approved for implementation planning. ADR-069 is accepted as the artifact
version ownership relation boundary.

## Target ADR

ADR-069: Artifact Version Ownership Relation Boundary

## Goal

Choose the narrow relation contract that connects stable artifact identity to
artifact version identity before any artifact creation behavior exists.

The design answers one question:

```text
How should a core.artifact brane be connected to its core.artifact.version
brane without implying currentness, content writes, upload, embeddings, or
artifact services?
```

The answer is:

```text
artifact --core.artifact.has_version--> version
version  --core.artifact.has_content_object--> object
```

## Current State

The accepted artifact boundary currently has these source-only contracts:

```text
brane type:    core.artifact
brane type:    core.artifact.version
relation type: core.artifact.has_content_object
```

The current codebase has generic brane and relation primitives, generic
creation events for both, and object targets in relation participant
vocabulary. The source-only `core.artifacts` manifest remains inert: no runtime
entrypoints, capabilities, event types, projections, streams, migrations,
settings schema contents, runtime files, object writes, artifact services, HTTP
routes, Web Shell behavior, embeddings, or search.

ADR-067 deferred the artifact-to-version relation. ADR-068 accepted that a
version is a durable content-state brane owned by a stable material artifact,
but it still did not name the ownership relation.

## Recommendation

Use ADR-069 to reserve one relation contract:

```text
core.artifact.has_version
```

Do not add it to the manifest in this docs step. Do not add events, behavior,
commands, HTTP routes, object writes, migrations, projections, or tests yet.

The intended participants are:

```text
role=artifact, target_type=brane, target_id=<core.artifact brane id>
role=version,  target_type=brane, target_id=<core.artifact.version brane id>
```

The relation means only:

```text
this stable material artifact has this durable content-state version
```

## Design Options

### Option A: Parent Artifact Metadata

Put the artifact id into future version metadata.

Rejected. That hides graph truth in private shape and makes cross-plugin
traversal depend on artifact-specific fields.

### Option B: Reuse Content Reference Relation

Use `core.artifact.has_content_object` for both artifact-version and
version-object relationships.

Rejected. Content reference and version ownership are different semantic
edges. One points to exact bytes or payload; the other points to a durable
content-state brane.

### Option C: Dedicated Ownership Relation

Add a relation contract named `core.artifact.has_version`.

Recommended. It gives the graph a precise edge without adding behavior.

### Option D: Artifact-Specific Events First

Define `core.artifact.created` and `core.artifact.version.created` event
contracts first, then infer ownership from events.

Rejected for this step. Events may be useful later, but ownership should be
directly targetable as a relation.

### Option E: Current-Version Relation First

Define a current-version relation.

Rejected. Currentness is scope-sensitive and explicitly deferred by ADR-067 and
ADR-068.

## Boundary Rules

### Ownership Relation

`core.artifact.has_version` is graph truth. It is not metadata, a projection
shortcut, a manifest dependency, or a private table convention.

### Not Currentness

An artifact may have many versions. The relation does not say which version is
current for any user, workspace, conversation, app, run, memory, or shell view.

### Not Content Reference

The graph shape should stay clear:

```text
artifact --has_version--------> version
version  --has_content_object-> object
```

`core.artifact.has_content_object` remains a content reference relation to an
object target.

### Not Supersession

`core.artifact.has_version` does not order versions, mark supersession, or
describe derivation. Those remain later relation contracts if needed.

### Generic Events Are Enough

This boundary does not need artifact-specific event contracts. Generic brane
and relation creation events are enough for a future source-only or initial
behavior slice unless a later ADR proves otherwise.

## Future Manifest Shape

If ADR-069 is accepted, a later source-only implementation plan may expand
`plugins/core.artifacts/plugin.json` to:

```json
"relation_types": [
  "core.artifact.has_version",
  "core.artifact.has_content_object"
]
```

The implementation should preserve:

```json
"entrypoints": {},
"capabilities": {
  "provides": [],
  "requires": []
},
"event_types": [],
"projections": [],
"streams": [],
"migrations": [],
"settings_schema": {}
```

Contract order should be deterministic. The recommended order is
`core.artifact.has_version` before `core.artifact.has_content_object` because
artifact-to-version ownership is the higher-level edge and version-to-object
content reference is the lower-level edge.

## Explicit Deferrals

Do not choose names yet for:

- current version;
- version supersession;
- version derivation;
- representations;
- job/run/move input or output;
- agentic engine input or output;
- generated app output;
- conversation attachment;
- memory relation;
- artifact creation events;
- artifact version creation events;
- artifact content reference events;
- artifact capabilities;
- upload, import, extraction, embedding, or search capabilities;
- projections.

## Verification Expectations For A Later Implementation

A later source-only implementation plan should prove:

- `core.artifacts` remains manifest-only;
- source discovery remains inert;
- contract catalog lists `core.artifact` and `core.artifact.version` as brane
  type declarations;
- contract catalog lists `core.artifact.has_version` and
  `core.artifact.has_content_object` as relation type declarations;
- no event, projection, stream, capability, migration, settings schema, HTTP,
  Web Shell, object-write, provider, embedding, search, or runtime behavior is
  added.

Likely focused verification:

```text
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_contract_catalog tests.test_architecture
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_architecture.py
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_architecture.py
git diff --check
```

## Non-Goals

This design does not add:

- code changes;
- manifest declarations;
- artifact services;
- artifact persistence;
- artifact-specific tables;
- migrations;
- object store changes;
- object writes;
- upload or import behavior;
- MIME handling;
- file names;
- metadata schema;
- extraction;
- chunking;
- previews;
- rendering;
- embedding capability names;
- embedding generation;
- vector index;
- semantic search;
- model or embedding providers;
- provider routing;
- settings;
- secrets;
- HTTP;
- Web Shell behavior;
- chat behavior;
- memory behavior;
- agent runtime behavior;
- generated app behavior;
- background workers;
- cloud sync.

## Review Checklist

Before accepting ADR-069, verify:

1. The relation name honestly describes artifact-to-version ownership.
2. It does not imply currentness.
3. It does not duplicate or overload `core.artifact.has_content_object`.
4. It does not require artifact-specific events yet.
5. A later implementation can remain source-only and inert.
6. The boundary keeps artifact creation, object writes, upload, embeddings,
   semantic search, HTTP, Web Shell, and provider routing out of scope.

## Next Step After Approval

If ADR-069 is accepted, write a focused implementation plan to add only
`core.artifact.has_version` to the source-only `core.artifacts` manifest and
guard tests. Do not implement artifact creation, relation creation behavior,
content writes, current-version behavior, or artifact events.
