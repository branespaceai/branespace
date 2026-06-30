# ADR-070: Core Artifacts Source Contract Boundary Audit

Date: 2026-06-30

## Status

Accepted

## Context

ADR-065 through ADR-069 established the first artifact vocabulary in deliberately
small steps:

```text
core.artifact
core.artifact.version
core.artifact.has_version
core.artifact.has_content_object
```

The current `plugins/core.artifacts/plugin.json` manifest declares these names
as source-only contract data. The manifest has no runtime entrypoints,
capability providers, capability requirements, event types, projections,
streams, migrations, settings schema, object writes, HTTP routes, Web Shell
behavior, embedding behavior, semantic search, providers, or artifact creation
commands.

This vocabulary is now coherent enough to describe the smallest artifact graph:

```text
artifact --core.artifact.has_version--------> version
version  --core.artifact.has_content_object-> object
```

It is not yet behavior. The generic kernel substrate already has branes,
relations, object targets, and durable generic events such as
`kernel.brane.created` and `kernel.relation.created`. The artifact contract
names merely describe how a future artifact feature should use that substrate.

Before the project designs artifact creation, it should audit the boundary that
now exists. Artifact identity, version ownership, content references,
embeddings, semantic search, memory, generated apps, and agentic job outputs
will become foundational. A small semantic mistake here would become long-lived
architecture.

## Problem Statement

The next tempting step is to add artifact creation behavior. That would be too
early if the source contracts contain ambiguity or drift.

The project must verify that:

- `core.artifact` remains stable material semantic identity;
- `core.artifact.version` remains durable content-state identity;
- `core.artifact.has_version` means ownership, not currentness, order, or
  supersession;
- `core.artifact.has_content_object` means content reference, not artifact
  ownership, renderability, embeddability, upload, indexing, or search;
- generic brane and relation events remain sufficient for the next likely
  behavior slice unless a concrete need proves otherwise;
- embeddings and semantic search remain derived provider-agnostic projections;
- future chat, memory, generated app, agentic engine, and artifact-producing
  plugins can relate to artifacts without `core.artifacts` becoming a feature
  silo;
- guard tests constrain the source-only boundary without becoming brittle in
  the wrong places.

An audit is also needed because the current artifact vocabulary was introduced
through multiple ADRs and implementation plans. Each step was narrow, but the
combined graph now has real architectural weight.

## Options Considered

### Option A: Proceed Directly To Artifact Creation

Design a trusted command that creates an artifact brane, a version brane, a
version ownership relation, and a content reference relation.

This is rejected for this step. Artifact creation is a plausible next behavior
slice, but it should not be designed until the source contract boundary is
reviewed as a whole.

### Option B: Add More Artifact Contract Names

Choose names for artifact creation events, current version, supersession,
representations, job inputs and outputs, memory relations, generated app
outputs, embeddings, semantic index projections, and semantic search.

This is rejected. More names would increase the surface under audit. The
current four names are enough for one boundary review.

### Option C: Run A Narrow Source Contract Boundary Audit

Audit ADR-065 through ADR-069, the companion specs and plans, the
`core.artifacts` source manifest, and the guard coverage. Produce findings and
small follow-up recommendations only.

This is the chosen option.

### Option D: Add More Static Guards Without An Audit

Tighten tests around the current manifest and architecture rules immediately.

This is rejected as the primary step. Guards should follow findings. Adding
tests without first identifying the real risks may fossilize incidental shape.

## Decision

Use Option C.

branespace will run a read-only architecture audit of the `core.artifacts`
source contract boundary before adding artifact behavior.

The audit scope is:

- ADR-065 through ADR-069;
- companion specs and implementation plans for the artifact source-contract
  sequence;
- `plugins/core.artifacts/plugin.json`;
- source catalog and architecture guard tests for `core.artifacts`;
- generic brane, relation, object-target, and durable event substrate as
  needed to validate the artifact graph assumptions;
- repository scans for accidental runtime behavior, route exposure, Web Shell
  coupling, embeddings/search behavior, provider coupling, object writes,
  current-version behavior, or artifact-specific persistence.

The audit must produce findings, not behavior.

## Audit Questions

The audit should answer these questions.

1. Do all artifact declarations remain source-only and inert?
2. Are the brane type and relation type meanings internally coherent across
   ADR-065 through ADR-069?
3. Is `core.artifact.has_version` clearly ownership only?
4. Is `core.artifact.has_content_object` clearly content reference only?
5. Does any document or test accidentally imply current-version, ordering,
   supersession, renderability, embeddability, upload, indexing, search, or
   provider behavior?
6. Are generic `kernel.brane.created` and `kernel.relation.created` events
   still enough for the next likely behavior slice?
7. Are artifact-specific event names still deferred for a concrete need rather
   than introduced by habit?
8. Does the guard coverage protect the source-only boundary without making
   future legitimate contract evolution unnecessarily difficult?
9. Is the contract vocabulary suitable for future plugins that complement each
   other, including agentic engines, memory systems, generated apps, chat,
   model providers, embedding providers, local runtimes, cloud providers, and
   unknown ad-hoc contract families?
10. What is the safest next step after the audit: trusted CLI-only artifact
    graph creation, another contract boundary, guard cleanup, or pause?

## Finding Categories

Findings should use these categories:

- **Boundary drift:** a document, test, or manifest implies behavior beyond the
  accepted source contract boundary.
- **Guard gap:** an important source-only invariant lacks test coverage.
- **Over-broad guard:** a test locks down incidental shape that should remain
  evolvable.
- **Naming drift:** a contract name or description carries unclear or
  conflicting semantics.
- **Duplication risk:** future artifact-specific events, projections, or
  fields may duplicate generic brane/relation facts.
- **Underdefined next behavior:** artifact creation cannot be designed safely
  without another boundary decision.
- **No issue:** the reviewed area is coherent and needs no change.

## Non-Goals

ADR-070 does not add:

- manifest declarations;
- brane type names;
- relation type names;
- event type names;
- projections;
- streams;
- capabilities;
- settings or secrets;
- migrations;
- runtime entrypoints;
- artifact creation behavior;
- artifact version creation behavior;
- relation creation behavior;
- object writes;
- object location behavior;
- import or upload behavior;
- MIME, file-name, media-kind, extraction, chunking, preview, or rendering
  behavior;
- current-version semantics;
- version ordering, supersession, or derivation;
- embedding capability names;
- embedding generation;
- vector indexes;
- semantic search;
- provider routing;
- memory behavior;
- chat behavior;
- agent runtime behavior;
- generated app behavior;
- HTTP routes;
- Web Shell behavior;
- background workers;
- cloud sync.

## Consequences

The project pauses feature expansion long enough to inspect the artifact graph
boundary as a whole. This slows the first artifact behavior slice, but reduces
the chance that artifact creation encodes the wrong source semantics.

If the audit finds no material issues, the next ADR can design a very narrow
trusted local artifact graph creation boundary. That future behavior should
still avoid HTTP upload, Web Shell UX, object writes unless explicitly accepted,
embeddings, semantic search, provider routing, current-version semantics, and
artifact-specific lifecycle events unless the audit identifies a concrete need.

If the audit finds issues, the next work should be the smallest possible
cleanup: documentation correction, guard tightening, guard loosening, or one
additional contract-boundary ADR. Runtime behavior remains out of scope until
the source contract boundary is coherent.
