# ADR-099: Context Assembly Source Contract Boundary

Date: 2026-07-06

## Status

Accepted

Amended in place on 2026-07-12: the role names remain accepted capability
contract vocabulary, but an inert manifest must not claim that it provides
them. The `ai.branespace.core.context_assembly` stewardship manifest therefore
keeps `capabilities.provides` empty until concrete runtime implementations
exist. No runtime provider, resolver, profile brane, `ContextPacket`,
`ContextTrace`, route, migration, or model invocation behavior is accepted by
this ADR.

## Context

ADR-097 accepted plugin multiplicity and binding as a general architectural
boundary:

```text
activation/enablement = availability
binding = operation-specific participation
```

ADR-098 then accepted conversation context assembly as the context-specific
vocabulary. It defined role names such as `context.contributor` and
`context.composer`, but explicitly did not define how those names are declared
by source plugins.

ADR-064 remains active: source plugin manifests are intentionally strict, and
there is no accepted `extension_contracts`, `claims`, context role metadata,
or general contract resolver schema. Current source manifests can honestly
declare known contract families only:

- capabilities;
- brane types;
- relation types;
- event types;
- projections;
- streams;
- settings schemas;
- metadata facet schemas;
- connection types.

The next safe step is therefore small: define the context assembly role names
as source contract vocabulary, while deferring structured multiplicity and
binding metadata until a later ADR designs it.

## Problem Statement

The unsafe shortcut is:

```text
ADR-098 names context roles
-> add a custom manifest field for context roles
-> activation starts treating those roles as runtime participation
```

That would bypass ADR-064 and prematurely create a role declaration system.

Another unsafe shortcut is:

```text
declare context role names as capabilities
-> treat source declarations as invokable providers
```

That would confuse source contract declarations with runtime provider
descriptors and violate the activation/runtime split.

The required boundary is:

```text
context assembly role names
-> inert source contract vocabulary
-> no binding or runtime participation without later ADRs
```

## Options Considered

### Option A: Add `claims` Or `context_roles` Manifest Fields Now

Create structured manifest fields for role, multiplicity, authority, lanes,
effects, and source metadata.

This is rejected for this step. A structured claim system is plausible later,
but it would require schema design, validation, lifecycle behavior, conflict
inspection, binding interpretation, and tests. That is larger than the source
contract boundary needed now.

### Option B: Use Private Plugin Metadata

Let plugins encode context assembly roles inside `settings_schema`, custom
runtime metadata, or undocumented JSON fields.

This is rejected. It would smuggle architecture through fields that do not
honestly represent context role contracts.

### Option C: Define Role Names As Capability Contract Vocabulary

Treat the ADR-098 context assembly role names as stable capability contract
vocabulary in the governing ADR corpus. A manifest may claim one only when the
plugin has a concrete implementation admitted through the runtime provider
boundary.

This is the chosen option.

### Option D: Defer All Source Contract Names

Keep ADR-098 purely conceptual and avoid naming source-level contracts.

This is rejected. The project needs stable names before designing a first-party
source-only context assembly steward and later runtime roles.

## Decision

Use Option C.

branespace accepts the ADR-098 context assembly roles as stable capability
contract names:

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

These names are contract vocabulary. They do not create behavior, authority,
binding, profile defaults, runtime providers, prompt content, context packets,
or traces. Their presence in an ADR is not a source-catalog provider claim.

## Role Contract Semantics

The source contract names carry the semantic meaning accepted by ADR-098:

| Contract | Expected multiplicity | Expected authority | Meaning |
| --- | --- | --- | --- |
| `context.contributor` | `fan_in` or `sidecar` | contributory | Proposes bounded context candidates. |
| `context.filter` | `pipeline` | advisory or authoritative when policy-bound | Excludes or marks candidates by accepted policy. |
| `context.scorer` | `fan_out`, `pipeline`, or `ensemble` | advisory | Adds scores or relevance signals. |
| `context.ranker` | `pipeline` or `ensemble` | advisory or authoritative when bound | Orders candidates or combines scores. |
| `context.packer` | `singleton`, `routed`, or `pipeline` | authoritative when it decides inclusion | Fits candidates within accepted budgets. |
| `context.compactor` | `pipeline` or `routed` | authoritative when it rewrites content | Summarizes, compresses, or transforms content under provenance rules. |
| `context.composer` | `singleton` or `routed` | authoritative | Assembles the final context packet under binding. |
| `context.auditor` | `observer` | observational | Observes and reports assembly metadata or diagnostics. |

This table is documentation. The current manifest schema does not encode
multiplicity or authority fields.

## Capability Contract Interpretation

Context assembly role names are capability contracts because they describe
effect-bearing participation in future context assembly.

However:

- vocabulary alone is not a source capability declaration;
- a manifest must not list an unimplemented role in `capabilities.provides`;
- a valid source capability declaration does not select a participant;
- activation does not register active providers;
- runtime execution still requires an exact registered provider handler;
- capability risk does not grant permission;
- the future binding layer must still decide operation-specific participation.

Any future runtime provider for these contracts must still pass the accepted
runtime provider descriptor path, permission policy, command admission, and
binding rules.

## Risk Class Guidance

Context assembly may decide what private local data enters a model invocation.
Until a later ADR proves narrower risk classes, runtime providers for context
assembly roles should be treated conservatively.

The initial guidance is:

- `context.contributor`: high risk when it can reveal user data;
- `context.filter`: high risk when it can suppress or permit data;
- `context.scorer`: medium or high risk depending on content visibility;
- `context.ranker`: medium or high risk depending on content visibility;
- `context.packer`: high risk when it decides included content;
- `context.compactor`: high risk when it rewrites or summarizes content;
- `context.composer`: high risk because it assembles final model-bound context;
- `context.auditor`: medium or high risk depending on metadata/content access.

Concrete provider manifests should use conservative `high` declarations until
a later ADR proves narrower metadata-only or advisory variants. A vocabulary
steward with no implementation declares no risk class because it provides no
capability.

## First-Party Stewardship

A first-party source-only stewardship anchor may use the plugin id:

```text
ai.branespace.core.context_assembly
```

That plugin may anchor vocabulary stewardship only:

- role contract names;
- compatibility notes;
- examples;
- deprecation guidance;
- test fixtures when needed.

Its manifest must keep `capabilities.provides` empty while it has no concrete
runtime behavior. The ADR corpus, not a false provider declaration, preserves
the reserved names.

It would not own:

- exclusive runtime behavior;
- default profile selection;
- context candidate production;
- context composition;
- final model-bound context;
- `ContextPacket` or `ContextTrace` persistence;
- memory retrieval;
- semantic search;
- compaction algorithms;
- provider routing;
- Web Shell behavior.

This ADR does not add the plugin manifest. It only reserves the source
contract direction.

## No Default Binding

Declaring a role contract does not imply default binding.

For example, if several future plugins provide `context.composer`, an
operation must still resolve a deterministic composer binding before final
context can be assembled. If no binding exists, the operation must remain
ambiguous and must not execute with hidden defaults.

Similarly, multiple `context.contributor` providers may be valid, but a future
profile or binding plan must still decide which contributors are admitted for a
specific operation.

## Relationship To ADR-098

ADR-098 defines the context assembly roles and authority boundary. This ADR
adds the source contract naming boundary for those roles.

ADR-098 remains responsible for the context assembly concepts:

- `ContextCandidate`;
- `ContextPacket`;
- `ContextTrace`;
- no ambient injection;
- selected composer under profile/binding;
- eventual provenance for every inference.

ADR-099 does not make any of those runtime concepts operational.

## Non-Goals

ADR-099 does not add or accept:

- implementation code;
- plugin manifests;
- `ai.branespace.core.context_assembly` files;
- new manifest fields;
- `claims`;
- `extension_contracts`;
- structured multiplicity metadata;
- structured authority metadata;
- role declaration validation;
- resolver services;
- binding plans;
- profile branes;
- `ContextCandidate` schemas;
- `ContextPacket` persistence;
- `ContextTrace` persistence;
- context runtime invocation;
- model invocation changes;
- context-backed model turns;
- memory retrieval;
- semantic search;
- compaction implementation;
- HTTP routes;
- Web Shell behavior;
- migrations;
- background workers;
- direct imports from top-level `plugins/`.

## Consequences

The project gains stable context assembly role contract names without
accepting runtime behavior, a manifest-schema expansion, or false provider
availability.

The tradeoff is that multiplicity and authority remain documented rather than
machine-readable. That is intentional. A concrete role implementation must
justify the first provider claim; structured plugin claims remain deferred
until real implementation pressure requires them.
