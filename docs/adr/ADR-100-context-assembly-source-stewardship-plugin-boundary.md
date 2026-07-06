# ADR-100: Context Assembly Source Stewardship Plugin Boundary

Date: 2026-07-06

## Status

Accepted

Implementation status: documentation-only boundary for the next source-catalog
slice. This ADR accepts adding a source-only first-party stewardship manifest
for context assembly role contracts, plus inertness guards. It does not add the
manifest in this ADR and does not accept any runtime context assembly behavior.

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

The required next slice is:

```text
source-only plugin manifest
-> declares context assembly capability contracts as vocabulary
-> no entrypoints, no active providers, no binding, no prompt content
```

## Options Considered

### Option A: Do Nothing After ADR-099

Keep context assembly roles in ADR text only and delay source-catalog
stewardship.

This is rejected. The project has started using first-party source manifests
as the concrete vocabulary catalog. Leaving context assembly out of that
catalog would make later plugin work less inspectable.

### Option B: Add A Runtime Context Assembly Plugin

Create a first-party context assembly plugin that composes recent messages,
memory, artifacts, and model-specific budgets.

This is rejected for this step. Runtime context assembly requires binding,
profile semantics, candidate schemas, packet/trace semantics, policy, and
provider invocation integration. Those are separate decisions.

### Option C: Add A Source-Only Stewardship Manifest

Add one first-party manifest that declares the ADR-099 context assembly role
contracts in `capabilities.provides`, with no runtime entrypoints or behavior.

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

The manifest may declare exactly the ADR-099 context assembly role contracts
as source capability declarations:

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

Those declarations are vocabulary stewardship only. They do not make
`ai.branespace.core.context_assembly` the default context composer, a required
participant, an active provider, or an implementation of context assembly.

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
    "provides": [
      {"name": "context.contributor", "risk_class": "high"},
      {"name": "context.filter", "risk_class": "high"},
      {"name": "context.scorer", "risk_class": "high"},
      {"name": "context.ranker", "risk_class": "high"},
      {"name": "context.packer", "risk_class": "high"},
      {"name": "context.compactor", "risk_class": "high"},
      {"name": "context.composer", "risk_class": "high"},
      {"name": "context.auditor", "risk_class": "high"}
    ],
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

The conservative `high` risk class is source-contract metadata. It does not
grant permission, imply runtime invocation, or authorize data reveal. It keeps
future runtime providers honest until a later ADR proves narrower risk classes
for metadata-only or advisory variants.

The plugin directory should contain only:

```text
plugin.json
```

No Python package, runtime module, migrations, static assets, prompts, examples,
or shell files should be added in the first slice.

## Source Catalog Semantics

The source manifest may be discovered by source plugin discovery. It may appear
in declared capability catalogs and read-only plugin contract inspection.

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
3. The manifest declares exactly the eight ADR-099 capability contracts.
4. Each declared context assembly contract uses conservative `high` risk.
5. The active capability registry remains empty for those contracts unless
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
- role metadata beyond capability names and risk class;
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

The project gains a concrete source-catalog anchor for context assembly
vocabulary while preserving the ADR-097 rule that activation is not selection.

The tradeoff is intentional: the manifest will look like it provides context
assembly capabilities, but only as source contract declarations. Tests and
documentation must keep that distinction explicit until a later ADR accepts
runtime binding and execution.

The next implementation slice can be small:

1. add `plugins/core.context_assembly/plugin.json`;
2. add source-catalog and architecture guards;
3. verify that no runtime behavior, resolver, profile, or prompt mutation was
   introduced.
