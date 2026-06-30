# Core Artifacts Source Contract Boundary Audit Design

## Status

Draft for review. Companion to proposed ADR-070.

## Goal

Audit the `core.artifacts` source contract boundary before designing artifact
creation behavior.

The audit covers the current artifact vocabulary:

```text
core.artifact
core.artifact.version
core.artifact.has_version
core.artifact.has_content_object
```

The desired outcome is an explicit finding set and recommendation for the next
step. The audit must not add runtime behavior, new contract names, HTTP routes,
Web Shell behavior, migrations, object writes, embeddings, semantic search, or
provider routing.

## Current State

ADR-065 through ADR-069 established artifact semantics in small source-contract
steps.

The current `plugins/core.artifacts/plugin.json` manifest declares:

```text
brane type:    core.artifact
brane type:    core.artifact.version
relation type: core.artifact.has_version
relation type: core.artifact.has_content_object
```

The manifest remains source-only:

- no runtime entrypoints;
- no provided or required capabilities;
- no event types;
- no projections;
- no streams;
- no migrations;
- no settings schema;
- no files under `plugins/core.artifacts` except `plugin.json`.

The intended graph is:

```text
artifact --core.artifact.has_version--------> version
version  --core.artifact.has_content_object-> object
```

This graph does not include currentness, ordering, supersession, rendering,
embedding, search, provider routing, HTTP behavior, Web Shell behavior, upload,
import, or object writes.

## Recommendation

Run a narrow architecture audit and defer behavior.

The audit should review the combined artifact boundary before the first
artifact creation command is designed. This is warranted because artifact
identity will eventually support files, attachments, generated outputs,
messages when treated as material content, memory sources, generated app
outputs, agentic engine inputs and outputs, embeddings, and semantic search.

The audit should be read-only unless it discovers documentation or guard
cleanup that deserves a separate follow-up plan.

## Options

### Option A: Design Artifact Creation Now

Define a trusted command that creates artifact branes, version branes,
ownership relations, and content references.

Reject this for now. It is likely the next behavior slice, but only after the
source contract vocabulary is audited as a whole.

### Option B: Add More Contract Names

Choose names for current version, supersession, representations, artifact
creation events, job outputs, memory relations, embedding projections, and
semantic search.

Reject this. More contract names would widen the audit surface and risk
premature semantics.

### Option C: Audit The Existing Boundary

Review ADRs, specs, plans, manifest data, guard tests, and generic substrate
assumptions. Produce findings and a next-step recommendation.

Choose this option.

### Option D: Tighten Guards Immediately

Add or change architecture tests without first completing the audit.

Reject this as the primary step. Guards should reflect reviewed risks, not
unverified concern.

## Audit Questions

The audit should answer:

1. Do all artifact declarations remain source-only and inert?
2. Do ADR-065 through ADR-069 describe the same artifact graph vocabulary?
3. Is `core.artifact` clearly stable material semantic identity?
4. Is `core.artifact.version` clearly durable content-state identity?
5. Is `core.artifact.has_version` clearly ownership only?
6. Is `core.artifact.has_content_object` clearly content reference only?
7. Is there any accidental current-version, ordering, supersession, upload,
   renderability, embeddability, indexing, search, object-write, provider, HTTP,
   or Web Shell implication?
8. Are generic brane and relation events enough for the next likely behavior
   slice?
9. Do guard tests constrain the boundary without freezing incidental details?
10. Does the vocabulary leave room for complementary plugins and ad-hoc future
    contract families?

## Audit Targets

Primary targets:

- `docs/adr/ADR-065-artifact-materiality-and-semantic-index-boundary.md`
- `docs/adr/ADR-066-core-artifacts-source-contract-name-boundary.md`
- `docs/adr/ADR-067-artifact-content-reference-and-version-boundary.md`
- `docs/adr/ADR-068-artifact-identity-and-materiality-contract-boundary.md`
- `docs/adr/ADR-069-artifact-version-ownership-relation-boundary.md`
- `docs/superpowers/specs/2026-06-29-artifact-materiality-and-semantic-index-boundary-design.md`
- `docs/superpowers/specs/2026-06-29-core-artifacts-source-contract-name-boundary-design.md`
- `docs/superpowers/specs/2026-06-29-artifact-content-reference-and-version-boundary-design.md`
- `docs/superpowers/specs/2026-06-29-artifact-identity-and-materiality-contract-boundary-design.md`
- `docs/superpowers/specs/2026-06-30-artifact-version-ownership-relation-boundary-design.md`
- `docs/superpowers/plans/2026-06-29-core-artifacts-source-contract-boundary.md`
- `docs/superpowers/plans/2026-06-29-artifact-content-reference-version-source-contracts.md`
- `docs/superpowers/plans/2026-06-30-artifact-version-ownership-source-contract.md`
- `plugins/core.artifacts/plugin.json`
- `tests/test_plugin_source_catalog.py`
- `tests/test_architecture.py`

Substrate references:

- `branespace/kernel/domain/branes.py`
- `branespace/kernel/services/branes/service.py`
- `branespace/data_layer/sqlite/relations/store.py`
- `branespace/data_layer/sqlite/migrations/0001_baseline.sql`
- brane and relation tests that prove generic event and participant behavior.

Repository scans should look for accidental artifact runtime behavior,
artifact-specific persistence, HTTP routes, Web Shell coupling, object writes,
embeddings, semantic search, provider routing, current-version semantics, or
direct plugin runtime imports.

## Finding Format

Each finding should include:

- category;
- severity: blocker, material, minor, or no issue;
- location;
- evidence;
- recommendation;
- whether a follow-up ADR, docs cleanup, guard change, or no change is needed.

Finding categories:

- boundary drift;
- guard gap;
- over-broad guard;
- naming drift;
- duplication risk;
- underdefined next behavior;
- no issue.

## Execution Model

Use the Subagent-Driven workflow for the audit execution because it touches
code, tests, and documentation from several independent angles.

Suggested independent passes:

1. **Contract vocabulary coherence:** ADRs, specs, and plans agree on artifact
   identity, version identity, content reference, ownership, and deferred
   semantics.
2. **Manifest and guard coverage:** `plugin.json` and tests keep
   `core.artifacts` source-only without over-constraining future evolution.
3. **Generic substrate fit:** existing brane, relation, object-target, and
   event primitives are sufficient for the current vocabulary.
4. **Behavior leak scan:** no runtime artifact creation, HTTP route, Web Shell
   behavior, object write, embedding/search, provider, current-version,
   supersession, or artifact-specific persistence behavior has appeared.

The audit should produce a written report or proposed ADR update only after the
passes are complete. It should not implement behavior.

## Non-Goals

This design does not add:

- new manifest fields or declarations;
- artifact creation;
- artifact version creation;
- relation creation commands;
- object writes;
- content import or upload;
- MIME, media-kind, file-name, extraction, chunking, preview, or rendering
  behavior;
- current-version semantics;
- supersession, ordering, or derivation;
- artifact-specific event contracts;
- projections;
- capabilities;
- migrations;
- HTTP routes;
- Web Shell behavior;
- embedding capability names;
- embedding generation;
- vector indexes;
- semantic search;
- provider routing;
- memory, chat, agent runtime, or generated app behavior.

## Success Criteria

The audit design succeeds when reviewers can answer:

1. The audit is narrow enough to run without changing runtime behavior.
2. The audit covers the full artifact source-contract sequence.
3. The audit explicitly protects provider-agnostic embeddings and semantic
   search as future derived projections.
4. The audit leaves room for complementary plugins and future ad-hoc contract
   families without turning `core.artifacts` into a feature silo.
5. The next step after approval is an audit execution plan, not artifact
   implementation.

## Next Step After Approval

If ADR-070 is accepted, write an audit execution plan using the Subagent-Driven
workflow. The plan should assign the independent audit passes, define the
finding report shape, and list verification commands. It should still avoid
artifact behavior.
