# Artifact Identity And Materiality Contract Boundary Design

Date: 2026-06-29

## Status

Approved for follow-up design planning. ADR-068 is accepted as the artifact
identity and materiality contract boundary.

## Target ADR

ADR-068: Artifact Identity And Materiality Contract Boundary

## Goal

Clarify artifact identity before adding artifact creation, version creation,
object writes, embeddings, semantic search, or shell behavior.

The design answers one question:

```text
How can artifacts represent everything material in branespace without making
core.artifacts the owner of messages, jobs, memory, generated apps, embeddings,
or search?
```

The answer is:

```text
artifact identity = stable material brane
artifact version  = durable content-state brane
content object    = exact byte/payload substrate
contextual role   = future relation/projection, not artifact identity
semantic index    = derived projection over versioned content
```

## Current State

The current source-only `core.artifacts` manifest declares:

```text
core.artifact
core.artifact.version
core.artifact.has_content_object
```

The manifest remains inert:

- no runtime entrypoints;
- no capabilities;
- no event types;
- no projections;
- no streams;
- no migrations;
- no settings schema contents;
- no runtime files under `plugins/core.artifacts`.

The current codebase has generic brane, relation, event, and object-store
substrate. It does not have artifact creation behavior, artifact persistence,
artifact-specific tables, object writes through artifacts, artifact version
creation, current-version behavior, extraction, chunking, previews, rendering,
embeddings, vector indexes, semantic search, chat attachments, memory, agents,
or generated app behavior.

## Recommendation

Use ADR-068 as a consolidation and constraint boundary.

Do not add implementation in this step. Do not add new manifest declarations.
Do not choose relation names for artifact-to-version, job outputs, memory,
messages, generated apps, currentness, embeddings, or search.

The recommendation is to lock the identity model:

| Concept | Meaning | Truth Role |
| --- | --- | --- |
| `core.artifact` | stable material object identity | canonical brane |
| `core.artifact.version` | durable content-state identity | canonical brane |
| object target | exact bytes or payload by content address | substrate |
| `core.artifact.has_content_object` | relation to exact content object | canonical relation |
| contextual role | message, job output, memory source, app output, etc. | future relation/projection |
| embedding/search row | semantic representation/query result | derived projection |

## Design Options

### Option A: Artifact Feature Ownership

Make `core.artifacts` the owner of all material feature behavior: messages,
attachments, generated outputs, previews, rendering, memory indexing,
embeddings, and search.

Rejected. This conflicts with the inter-plugin membrane and would make
artifacts a platform silo.

### Option B: Artifact Metadata Container

Put object ids, current version, kind, source feature, MIME type, embedding
status, and search metadata into a future artifact metadata shape.

Rejected for this boundary. It would make cross-plugin meaning depend on
private metadata fields and would bypass relations as the shared semantic
substrate.

### Option C: Stable Material Identity With Contextual Relations

Use `core.artifact` for stable material identity, `core.artifact.version` for
content-state identity, and relations/projections for contextual roles and
derived indexes.

Recommended. It keeps artifacts broad without letting the artifact plugin own
every feature that creates, uses, or searches content.

### Option D: Defer Identity Until Behavior

Wait until artifact creation commands exist and let implementation pressure
define identity semantics.

Rejected. This would let behavior choose long-lived semantics too late.

## Boundary Rules

### Artifact Identity

`core.artifact` answers:

```text
What material thing exists in the brane space?
```

It is intentionally broader than files and attachments. It can represent
documents, images, audio/video, generated outputs, screenshots, app outputs,
message bodies when treated as durable material content, multimodal captures,
agentic engine job inputs, agentic engine generated outputs, tool results, and
future physical-world captures.

It is intentionally narrower than feature ownership. It does not own chat,
memory, agentic runtime, generated app behavior, rendering, embeddings, search,
provider routing, or shell UX.

### Artifact Version Identity

`core.artifact.version` answers:

```text
Which durable content state of the material artifact is this?
```

Versions are branes because other plugins need stable targets for relations,
representations, embeddings, provenance, and search results.

This design does not choose:

- artifact-to-version relation name;
- version supersession relation;
- current-version relation or projection;
- version creation event name.

### Content Object Boundary

An object target is exact byte or payload substrate. Object storage answers:

```text
Do these bytes exist, and what content address names them?
```

The artifact layer answers:

```text
What material thing or version references those bytes?
What provenance and relations make those bytes meaningful?
```

`core.artifact.has_content_object` should remain a content reference relation,
not a current-version marker, renderer, MIME declaration, extraction status,
embedding status, upload status, or sync status.

### Contextual Roles

The same artifact or version can later participate in several contexts:

- a message body;
- a conversation attachment;
- an agentic job input;
- an agentic job generated output;
- a run or move input/output;
- a tool result;
- a memory source;
- a generated app output;
- a physical-world capture.

Those meanings should be expressed through future relation, event, projection,
or capability contracts. They should not be encoded as artifact brane subtypes
in this step.

### Agentic Engine Implication

An agentic engine plugin may produce artifacts, consume artifacts, cite
artifact versions, generate representations, and request future embedding or
search capabilities.

It must not make artifact truth private to the agentic engine. A generated
report, image, file, plan, trace excerpt, app output, or other material result
should become inspectable through artifact contracts when artifact behavior
exists.

The current external agentic engine prototype remains reference context only:

```text
/Users/ivansivak/dev/scratch_pads/multi_agentic_engine
```

This design does not import, vendor, or depend on that prototype.

### Memory And Semantic Index Implication

Memory should not own artifact bytes. A memory plugin may later relate to
artifact versions, cite artifacts, or build projections over artifact-derived
representations.

Embeddings and vector indexes should be derived from versioned content, not
from mutable artifact identity alone. Future embedding provenance should record
at least:

- artifact id;
- version id;
- content object or representation id;
- chunk or extraction method;
- embedding capability/provider;
- model identity and dimensions;
- provider class such as local hardware, local runtime, user-owned remote
  hardware, or cloud provider;
- index identity;
- privacy or scope metadata.

This design does not choose embedding capability names or add semantic search.

## Future Implementation Constraints

The next implementation should still avoid behavior unless a separate ADR and
plan accept it.

If artifact behavior is designed next, the smallest likely open questions are:

1. What event facts record artifact and artifact-version creation?
2. What relation connects an artifact to its versions?
3. What authority path may create those facts?

Those questions should be answered before object writes, upload/import,
rendering, embeddings, semantic search, HTTP, or Web Shell UX.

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

## Verification Expectations

Because this is docs-only, verification should be limited to repository state
and docs hygiene:

```text
git status --short --branch
git diff --check
```

No Python, npm, HTTP, Web Shell, object-store, provider, embedding, or search
verification is needed unless implementation files are accidentally touched.

## Review Checklist

Before accepting ADR-068, verify:

1. Artifact identity remains broad enough for all material branes.
2. `core.artifacts` does not become the owner of chat, memory, jobs, agents,
   generated apps, embeddings, search, providers, or shell behavior.
3. Version identity remains separate from current-version semantics.
4. Content objects remain substrate, not artifact truth.
5. Contextual roles are deferred to future relation/projection/event/capability
   contracts.
6. Embeddings and semantic search remain derived, provider-agnostic
   projections over versioned content.
7. No new implementation scope is implied.

## Next Step After Approval

If ADR-068 is accepted, the next responsible step is not object upload or
search. The next design slice should choose the minimal durable fact contract
for artifact creation and artifact-version ownership, or explicitly decide to
pause for an audit before behavior.
