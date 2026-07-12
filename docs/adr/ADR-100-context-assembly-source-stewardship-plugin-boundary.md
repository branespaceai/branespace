# ADR-100: Context Assembly Source Stewardship Plugin Boundary

Date: 2026-07-06

## Status

Accepted

Amended in place on 2026-07-12: implemented as the source-only first-party
`ai.branespace.core.context_assembly` stewardship manifest with an empty
`capabilities.provides` list plus inertness and architecture guards. Contract
vocabulary remains in ADR-099; the manifest does not claim unimplemented
providers. No runtime context assembly provider, resolver, binding profile,
prompt injection, or model invocation behavior is accepted by this ADR.

## Context

ADR-097 accepted the general rule:

```text
plugin activation is availability, not selection
```

ADR-098 accepted context assembly as the conversation-context vocabulary. It
defined roles for contribution, filtering, scoring, ranking, packing,
compaction, composition, and audit, while explicitly rejecting ambient prompt
injection.

ADR-099 then accepted those role names as source capability contract names:

```text
context.contributor
context.filter
context.scorer
context.ranker
context.packer
context.compactor
context.composer
context.auditor
```

ADR-099 deliberately did not add a plugin manifest. The next safe step is to
define the exact boundary for a source-only stewardship plugin before adding
that manifest to the repository.

The project already uses this pattern for first-party vocabulary ownership:

- `ai.branespace.core.models` stewards source-only model inference contract
  vocabulary;
- `ai.branespace.core.conversations` stewards source-only conversation and
  message vocabulary;
- `ai.branespace.core.artifacts` stewards source-only artifact vocabulary.

Context assembly needs the same source-catalog anchor, but not runtime
behavior.

## Problem Statement

The unsafe shortcut is:

```text
context roles have stable names
-> add a plugin manifest
-> runtime treats the manifest as a context composer or context pipeline
```

That would violate ADR-097 through ADR-099. Source declaration is not binding,
and binding is not execution.

Another unsafe shortcut is:

```text
add a context assembly plugin
-> add custom role metadata, claims, profiles, or defaults
```

That would bypass ADR-064 and prematurely introduce structured plugin claims.

The required boundary is:

```text
source-only plugin manifest
-> anchors stewardship identity without provider claims
-> no entrypoints, no active providers, no binding, no prompt content
```

## Options Considered

### Option A: Keep Vocabulary Only In ADR-099

Keep context assembly roles in ADR text only and delay source-catalog
stewardship.

This remains viable for contract names. It is not chosen because the existing
first-party stewardship identity is useful as an inert catalog anchor, but the
anchor must not masquerade as a provider.

### Option B: Add A Runtime Context Assembly Plugin

Create a first-party context assembly plugin that composes recent messages,
memory, artifacts, and model-specific budgets.

This is rejected for this step. Runtime context assembly requires binding,
profile semantics, candidate schemas, packet/trace semantics, policy, and
provider invocation integration. Those are separate decisions.

### Option C: Add A Source-Only Stewardship Manifest

Add one first-party manifest with no capability claims, runtime entrypoints, or
behavior. Keep the role contract names in ADR-099 until implementations exist.

This is the chosen option.

### Option D: Add Structured Claims First

Design manifest fields for multiplicity, authority, lanes, source access,
ordering, and binding constraints before adding a source manifest.

This is rejected for this step. Structured claims may become necessary, but
the current manifest schema already supports inert capability declarations.
Adding a new schema now would be larger than the immediate stewardship need.

## Decision

Use Option C.

branespace accepts a future source-only first-party plugin manifest:

```text
plugins/core.context_assembly/plugin.json
```

with canonical plugin id:

```text
ai.branespace.core.context_assembly
```

The manifest preserves the stewardship plugin identity, but it must declare:

```text
capabilities.provides = []
```

ADR-099 remains the vocabulary authority for `context.contributor` through
`context.auditor`. The empty manifest does not make
`ai.branespace.core.context_assembly` a provider, default context composer,
required participant, or implementation of context assembly.

## Manifest Shape

The first manifest should be source-only and manifest-only:

```json
{
  "id": "ai.branespace.core.context_assembly",
  "name": "Core Context Assembly",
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
  "migrations": [],
  "settings_schema": {}
}
```

Risk class belongs to a concrete capability declaration. Because this steward
provides no capability, it declares no risk class. Future runtime providers
must select a conservative risk class under ADR-099 and the registered
capability contract.

The plugin directory should contain only:

```text
plugin.json
```

No Python package, runtime module, migrations, static assets, prompts, examples,
or shell files should be added in the first slice.

## Source Catalog Semantics

The source manifest may be discovered by source plugin discovery and appear in
read-only plugin inspection. It must not appear as a declared provider for any
context role.

However:

- discovery must not import runtime code;
- activation must not register an active context participant;
- runtime loading must not occur because there is no entrypoint;
- capability declaration must not become active provider availability;
- permission grants must not make the source-only manifest executable;
- no operation may bind this manifest as a composer, contributor, or any other
  context assembly participant.

If a later ADR accepts runtime context assembly providers, those providers must
use the accepted runtime provider path and binding machinery. This source
stewardship manifest must not be promoted into runtime behavior by accident.

## Boundary Guards

The implementation slice should add focused guards proving:

1. The repository source catalog discovers
   `ai.branespace.core.context_assembly`.
2. The manifest has no runtime entrypoints, migrations, non-empty settings
   schema, brane types, relation types, event types, projections, or streams.
3. The manifest has empty capability `provides` and `requires` lists.
4. The eight role names remain explicit in ADR-099 and this ADR.
5. Both source and active capability catalogs remain empty for those contracts unless
   later runtime code explicitly registers active providers.
6. The plugin directory contains only `plugin.json`.
7. No top-level `plugins` package import is introduced.

These guards should be narrow. They should protect the source-only boundary
without freezing unrelated future manifest evolution.

## Non-Goals

ADR-100 does not add or accept:

- runtime context assembly;
- context contributors;
- context filters;
- context scorers;
- context rankers;
- context packers;
- context compactors;
- context composers;
- context auditors;
- provider descriptors for context roles;
- binding plans;
- profile branes;
- structured manifest claims;
- new manifest fields;
- context role metadata or provider claims in the stewardship manifest;
- `ContextCandidate` schemas;
- `ContextPacket` persistence;
- `ContextTrace` persistence;
- prompt templates;
- system prompts;
- model invocation changes;
- model-specific budgets;
- memory retrieval;
- semantic search;
- artifact retrieval;
- compaction algorithms;
- HTTP routes;
- Web Shell behavior;
- migrations;
- background workers;
- direct imports from top-level `plugins/`.

## Consequences

The project gains a concrete source-catalog stewardship identity while
preserving the ADR-097 rule that activation is not selection and the stricter
rule that vocabulary is not provider availability.

The tradeoff is intentional: source inspection must consult the governing ADR
for reserved role names rather than infer them from false manifest claims.

The implementation slice is small:

1. add `plugins/core.context_assembly/plugin.json`;
2. keep its capability claims empty and add source-catalog and architecture guards;
3. verify that no runtime behavior, resolver, profile, or prompt mutation was
   introduced.
