# ADR-066: Core Artifacts Source Contract Name Boundary

Date: 2026-06-29

## Status

Proposed for review

## Context

ADR-063 established that plugins compose through kernel-mediated contracts and
shared durable facts, not through feature ownership. ADR-064 defined current
plugin contract vocabulary and reserved future ad-hoc contract mechanisms.
ADR-065 accepted the artifact materiality boundary:

```text
artifact truth     = durable branes/events/relations/content references
object storage     = byte or payload substrate
embedding records  = derived semantic projections over artifact content
semantic search    = query over derived indexes
embedding models   = model-agnostic capability providers
```

ADR-065 intentionally did not add a `core.artifacts` manifest or choose exact
contract names. It listed `core.artifact` only as an illustrative brane type
candidate.

The current repository already uses `core.artifact` in generic brane and
relation tests as sample brane data. Those tests prove that the substrate can
store branes with that type string. They do not make `core.artifact` an owned
plugin contract, do not define artifact semantics, and do not create
`core.artifacts`.

The project now needs one narrow naming decision before a source-only
`core.artifacts` manifest can be planned.

## Problem Statement

If the next implementation adds a broad artifact vocabulary, it will choose
names for versioning, object references, job inputs and outputs, extracted
representations, embeddings, projections, semantic search, and capabilities
before those boundaries are stable.

If the next implementation adds no artifact contract name at all, Milestone 1
core plugin dogfood stalls even though ADR-065 settled enough semantics to name
the top-level artifact brane type.

The project needs a smallest useful artifact contract name that:

- honestly fits the current manifest vocabulary from ADR-064;
- matches the materiality rule from ADR-065;
- remains source-only and inert;
- does not imply artifact persistence, object storage, embeddings, search, UI,
  or provider routing;
- leaves room for future artifact versions, representations, job/run/move
  input-output relations, memory, chat, generated app outputs, and agentic
  engine outputs.

## Options Considered

### Option A: Add No Artifact Contract Name Yet

Defer every artifact name until versioning, object references, and embeddings
are designed.

This is rejected for the next step. It is safe, but too conservative.
ADR-065 already defines the top-level concept strongly enough to name the
material artifact brane type. Deferring that name prevents a small
source-catalog dogfood step.

### Option B: Add A Broad Artifact Contract Vocabulary Now

Choose names for artifact branes, artifact versions, object content
references, extracted representations, job/run/move inputs and outputs,
embedding events, semantic index projections, artifact creation, and semantic
search.

This is rejected. Those names would carry real architecture. Versioning,
content references, extraction, embeddings, provider routing, and semantic
search each need separate design pressure before they become contract names.

### Option C: Choose Only The Top-Level Artifact Brane Type

Choose `core.artifact` as the first artifact contract name and defer every
other artifact contract family.

This is the recommended option. It is the smallest meaningful artifact source
contract. It lets `core.artifacts` own the broad material-content identity
without implying persistence behavior, version schema, relation names, events,
projections, capabilities, embeddings, or UI.

### Option D: Add `core.artifacts` As An Empty Manifest

Add the plugin directory and manifest with no contract declarations.

This is rejected. An empty manifest would prove little beyond source discovery.
The project already proved that shape with `core.settings`. `core.artifacts`
should enter only when it declares at least one meaningful contract.

## Decision

Use Option C.

The first artifact contract name should be:

```text
core.artifact
```

The owning source plugin should be:

```text
ai.branespace.core.artifacts
```

The repository directory for that source plugin should be:

```text
plugins/core.artifacts
```

`core.artifact` means:

> A persistent semantic brane type for materialized content in the brane
> space. An artifact brane represents content with identity, provenance,
> relations, lifecycle, and semantic addressability. It is not the bytes,
> payload, preview, embedding, vector row, search result, renderer, provider,
> job, run, move, conversation, memory, or generated app itself.

A future source-only `plugins/core.artifacts/plugin.json` may declare only this
named contract at first:

```json
"brane_types": ["core.artifact"]
```

That manifest must remain inert:

- no runtime entrypoints;
- no active capability providers;
- no capability requirements;
- no relation types;
- no event types;
- no projections;
- no streams;
- no migrations;
- no settings schema beyond an empty object;
- no object store behavior;
- no artifact creation command;
- no artifact persistence;
- no embedding generation;
- no vector index;
- no semantic search;
- no HTTP routes;
- no Web Shell UX;
- no provider routing.

## Naming Rules For This Boundary

`core.artifact` is intentionally singular because it names one brane type. The
plugin id and directory remain plural because they name the owner package:
`ai.branespace.core.artifacts` and `plugins/core.artifacts`.

The `core.` prefix is acceptable because this is a first-party core semantic
contract. It does not make artifacts a kernel concept. The kernel remains
abstract; the source plugin owns the semantic name as inert catalog data.

Artifact kinds such as image, document, attachment, model output, generated
app output, or physical-world capture must not be split into separate brane
type names in this step. They may later be metadata, relations, event facts,
representation contracts, projections, or subtype contracts if a separate ADR
accepts that shape.

## Deferred Contract Names

ADR-066 does not choose names for:

- artifact version branes;
- artifact representation branes;
- object content reference relations;
- derivation relations;
- supersession relations;
- artifact-to-conversation relations;
- artifact-to-memory relations;
- artifact-to-generated-app relations;
- job, run, move, agentic engine, or tool input relations;
- job, run, move, agentic engine, or tool output relations;
- artifact created events;
- artifact version created events;
- representation extracted events;
- embedding scheduled events;
- embedding completed events;
- embedding invalidated events;
- artifact list projections;
- artifact detail projections;
- artifact preview projections;
- semantic index status projections;
- artifact creation capabilities;
- representation extraction capabilities;
- embedding generation capabilities;
- semantic search capabilities;
- provider routing names;
- settings or secret names.

Those names remain future ADR territory.

## Non-Goals

ADR-066 does not add:

- a `core.artifacts` manifest;
- manifest schema fields;
- artifact persistence;
- object store changes;
- artifact version schema;
- artifact metadata schema;
- content references;
- MIME handling;
- file upload;
- extraction;
- chunking;
- embeddings;
- vector storage;
- semantic search;
- model or embedding providers;
- provider routing;
- settings or secrets;
- migrations;
- HTTP routes;
- Web Shell behavior;
- chat attachments;
- memory;
- agent runtime behavior;
- generated app behavior;
- background workers;
- cloud sync.

## Consequences

The next implementation plan can be very small: add a source-only
`core.artifacts` manifest that declares `core.artifact` as a brane type and add
guards proving the declaration is catalog data only.

The tradeoff is deliberate slowness. `core.artifact` gives the project one
stable noun. It does not yet give the project artifact creation, content
storage, semantic indexing, or search. Those capabilities will be stronger if
they are layered onto this single material brane identity instead of being
chosen in one broad procedural slice.
