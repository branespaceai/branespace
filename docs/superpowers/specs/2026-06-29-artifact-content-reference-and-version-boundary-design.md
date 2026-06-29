# Artifact Content Reference And Version Boundary Design

Date: 2026-06-29

## Status

Approved for implementation. ADR-067 is accepted as the artifact
content-reference and version boundary before any source-only manifest
expansion.

## Target ADR

ADR-067: Artifact Content Reference And Version Boundary

## Goal

Define how artifact identity should later connect to content bytes and how
artifact versions should be represented, without adding artifact behavior.

The design answers one question:

```text
How should artifacts point to content and evolve over time while keeping object
storage as substrate and durable brane facts as truth?
```

The answer is:

```text
content reference = relation to object target
artifact version  = artifact-owned brane
```

## Current State

The current codebase has:

- `core.artifact` declared by `plugins/core.artifacts/plugin.json`;
- generic branes with durable creation events;
- generic relations with durable creation events;
- relation participant target type `object`;
- local object store objects addressed by lowercase SHA-256 object ids;
- object-store inspection surfaces;
- no artifact-specific persistence or behavior.

The current codebase does not have:

- `core.artifact.version`;
- artifact-owned relation types;
- artifact creation commands;
- artifact version creation commands;
- artifact content reference commands;
- artifact-specific tables or migrations;
- MIME or upload behavior;
- extraction, chunking, previews, rendering, embeddings, vector search, or
  semantic search.

## Recommendation

Use content-reference relations and version branes.

The preferred future contract names are:

```text
core.artifact.version
core.artifact.has_content_object
```

ADR-067 should not add those declarations yet. It should define the boundary so
a later implementation plan can add them as inert manifest data only.

## Design Options

### Option A: Content Object Ids In Artifact Metadata

Store object ids in a future artifact metadata shape.

Rejected. This would hide content edges in plugin-specific payloads and make
cross-plugin inspection, provenance, embeddings, and verification harder.

### Option B: Object Store Objects Are Artifacts

Treat every object store object as an artifact or version.

Rejected. Object bytes are substrate. The same bytes may appear in several
artifacts, versions, or representations with different meanings.

### Option C: Content Relations And Version Branes

Use relations to connect artifacts or versions to object targets. Use branes
for version identity.

Recommended. It fits existing primitives, keeps source contracts inert, and
gives future embeddings/search stable source identity.

### Option D: Versions As Events Only

Represent versions only as event facts.

Rejected as the main model. Events record facts, but version identity needs to
be targetable by relations, projections, embeddings, search results, and
supersession rules.

### Option E: Artifact Tables Now

Add artifact-specific database tables.

Rejected. This is too concrete before the source contract vocabulary is
settled.

## Boundary Model

### Artifact

`core.artifact` is the stable material object identity. It answers:

```text
What material thing is this in the brane space?
```

It does not answer which bytes are current or how versions evolve.

### Artifact Version

`core.artifact.version` is the future version identity. It answers:

```text
Which durable content state of the artifact is this?
```

A version brane can later be related to source objects, prior versions,
representations, jobs, runs, moves, agentic engines, generated apps,
conversations, memories, embeddings, and semantic indexes.

### Content Object

An object store object is addressed by SHA-256 object id. It answers:

```text
Do these exact bytes exist locally, and how large are they?
```

It does not carry artifact meaning.

### Content Reference

`core.artifact.has_content_object` is the future relation from an artifact or
artifact version brane to an object target.

Expected participant roles:

```text
artifact or version -> target_type=brane
content             -> target_type=object
```

The relation should be durable and inspectable, but declaring the relation type
must not create relations by itself.

### Current Version

Currentness remains deferred. It should not be a hidden mutable field.

Current version may later be a scoped projection, relation, or policy-backed
selection, depending on whether currentness is global, workspace-scoped,
conversation-scoped, run-scoped, user-scoped, or shell-projection-scoped.

## Design Rules

1. Content references are durable relations, not private metadata.
2. Versions are branes, not only events.
3. Events record creation and content-reference facts but do not replace
   version identity.
4. Object storage remains byte/payload substrate.
5. One object may be referenced by multiple artifacts or versions.
6. One version may later reference multiple objects or representations, but
   ADR-067 does not define representation semantics.
7. Current version is deferred.
8. No behavior follows from source declarations.

## Future Manifest Shape

If ADR-067 is accepted, a later implementation plan may expand
`plugins/core.artifacts/plugin.json` to:

```json
"brane_types": [
  "core.artifact",
  "core.artifact.version"
],
"relation_types": [
  "core.artifact.has_content_object"
]
```

The implementation must still keep:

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

## Explicit Deferrals

Do not choose names yet for:

- artifact-to-version relation;
- version supersession;
- derivation;
- representations;
- job/run/move input or output;
- agentic engine input or output;
- generated app output;
- conversation attachment;
- memory relation;
- artifact events;
- artifact capabilities;
- upload, import, extraction, embedding, or search capabilities;
- projections;
- current-version policy.

## Verification Expectations For A Later Implementation

A later source-only implementation plan should prove:

- `core.artifacts` remains manifest-only;
- source discovery remains inert;
- contract catalog lists `core.artifact` and `core.artifact.version` as brane
  type declarations;
- contract catalog lists `core.artifact.has_content_object` as one relation
  type declaration;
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
- object store changes;
- object writes;
- migrations;
- MIME handling;
- file upload;
- metadata schema;
- extraction;
- chunking;
- previews;
- rendering;
- embeddings;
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

Before approving ADR-067, verify:

1. Content references as relations fit existing relation target type `object`.
2. Version branes are justified by relation, embedding, and search provenance
   needs.
3. Object storage remains substrate.
4. Current-version semantics stay deferred.
5. The proposed future contract names fit ADR-064 lowercase dotted vocabulary.
6. The next implementation can remain source-only and inert.

## Next Step After Approval

If ADR-067 is approved, write a focused implementation plan to add only
`core.artifact.version` and `core.artifact.has_content_object` to the
source-only `core.artifacts` manifest, with guard tests. Do not implement
artifact creation, content writes, version creation, or current-version
behavior.
