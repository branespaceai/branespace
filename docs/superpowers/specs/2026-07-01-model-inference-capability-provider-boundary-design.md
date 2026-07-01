# Model Inference Capability And Provider Boundary Design

Date: 2026-07-01

## Status

Drafted for review. Companion to ADR-071.

## Target ADR

ADR-071: Model Inference Capability And Provider Boundary

## Goal

Define the next architecture boundary before implementing a real LLM provider.

The design answers one question:

```text
What must be true before branespace can safely add official OpenAI,
Anthropic, and Gemini model inference providers?
```

The answer is:

```text
model inference = capability contract
provider APIs   = plugin implementations
selection       = policy/routing
credentials     = secret refs
responses       = durable invocation facts
conversation    = separate plugin/projection behavior
```

## Current State

The current substrate has:

- source plugin discovery from explicit roots;
- manifest-declared capabilities, brane types, relation types, event types,
  projections, streams, and settings schema data;
- activation separate from runtime loading;
- runtime provider descriptors and handler registration;
- active provider registry with multiple-provider ambiguity;
- capability preflight, invocation, local HTTP invocation, and invocation
  traces;
- durable permission grants and fixed recovery dogfood;
- generic jobs, runs, moves, branes, relations, objects, and events;
- no runtime Python dependencies in the base package.

The current substrate does not have:

- `model.infer` contract declaration;
- model provider manifests;
- real provider API calls;
- provider credential storage;
- plugin runtime secret access;
- provider/model scoped grants;
- provider/model role defaults;
- rich provider metadata;
- durable streaming model invocation;
- model output streams;
- conversation contracts or message behavior;
- model picker UI.

## Design Recommendation

Do not implement OpenAI, Anthropic, or Gemini calls yet.

Use ADR-071 to define the boundary first, then split the next wave into small
contracts:

1. model inference capability contract and provider descriptor metadata;
2. provider settings and secret reference boundary;
3. provider/model scoped permission policy;
4. durable/streaming model invocation boundary;
5. first trusted provider implementation plan.

This keeps provider work from becoming procedural glue.

## Product Mapping

The founder-level product structure maps as follows.

| Product concept | Architecture shape |
| --- | --- |
| Conversation plane | Plugin-owned conversation/message contracts and timeline projections |
| Prompt submission | A conversation or agentic plugin action, not model provider behavior |
| LLM inference caller | `model.infer` capability request through routing and policy |
| Model picker | UI over kernel-mediated provider/model bindings |
| Files upload | Future artifact/object behavior, not model provider settings |
| Reasoning effort | Future model request schema field or role binding, provider-normalized where possible |
| Agentic engine options | Agentic plugin settings/policy, separate from model provider |
| Interactive 3D visualization | Derived semantic/layout projections over branes/artifacts/messages/runs |
| Management plane | Plugin-mounted management projections and controls |
| Settings plane | Plugin settings schema, settings values, secret refs, and policy-gated mutations |

## Boundary Components

### Capability Contract

The preferred first capability name is:

```text
model.infer
```

It should represent provider-agnostic inference, not chat ownership. It may
eventually support text, image, audio, video, file references, and other
modalities through versioned request schemas. The first implementation should
choose only the smallest schema needed for a provider smoke path.

### Provider Descriptor

A serious provider descriptor needs more than current probe metadata.

Minimum future fields to design:

- provider id;
- provider plugin id;
- capability name;
- risk class;
- provider class: cloud, local runtime, local hardware, or user-owned remote;
- supported modalities;
- streaming support;
- model ids or model families;
- model roles if exposed;
- context/input/output limits where known;
- cost/budget classification;
- privacy/data-egress classification;
- settings schema reference;
- secret reference requirements;
- request and response schema identity.

The descriptor should be inspectable before invocation.

### Provider Settings And Secrets

Provider configuration should be normal settings only when the value is not
secret. Secret material must live behind a local secret facility and be
referenced from settings through `SecretRef`.

Example conceptual split:

```text
setting:              provider.openai.default_model = "..."
setting:              provider.openai.api_key_ref   = {"secret_ref": "..."}
local secret facility: credential material for that secret ref
```

This design does not implement the vault or choose exact setting keys.

### Provider/Model Permission Policy

Permission decisions must account for provider/model context. A broad grant
for a capability and risk class is not enough for real LLM calls.

The policy design should decide whether scope is represented as:

- expanded grant fields;
- policy predicates;
- provider/model binding records;
- invocation-time context checked against grants;
- or a smaller explicit first slice.

The minimum user-facing promise is that a user can tell which provider/model
and data-egress scope a grant authorizes.

### Routing And Defaults

Routing currently behaves correctly for probes:

- requested provider id can select a provider;
- one available provider can be selected;
- multiple providers are ambiguous.

For real models, defaults should be explicit policy facts. Avoid hidden private
state in the Web Shell, conversation plugin, or agentic engine.

Future scoped defaults may include:

- fast response model;
- strong reasoning model;
- vision model;
- local-only model;
- low-cost model;
- embedding model.

Those roles are out of scope for this design except as pressure on the routing
boundary.

### Durable Invocation

Serious model calls should not depend on a browser tab or ephemeral HTTP
request.

At minimum, future design should choose how to record:

- invocation requested;
- provider selected;
- call started;
- stream chunks or deltas;
- final response;
- failure/cancellation/timeout;
- usage, latency, and cost metadata where supplied.

The first implementation may be synchronous internally if explicitly accepted,
but it should still leave a durable trace suitable for debugging and future
streaming.

### First Provider Implementation

The first provider behavior should be trusted and first-party.

Implementation choices to decide later:

1. One first-party provider plugin first, then sibling providers.
2. A first-party provider-pack plugin that registers distinct OpenAI,
   Anthropic, and Gemini providers.
3. A source-only `core.models` contract owner plus separate provider plugins.

The design recommendation is option 3 for long-term shape, with option 1 as
the safest first behavior slice. A provider pack is acceptable only if it keeps
provider identities, settings, secrets, model metadata, and provenance separate.

## Explicit Deferrals

Do not design these yet:

- conversation brane/message schema;
- infinite conversation projection;
- inbox projection;
- management plane UI;
- settings plane UI;
- model picker UI;
- file upload;
- memory retrieval;
- artifact generation;
- embedding generation;
- semantic search;
- tool/function calling;
- agentic engine planning;
- provider marketplace;
- untrusted provider sandboxing;
- braneID or cloud register;
- central portal behavior.

These should pressure the boundary but not enter the first model inference
implementation.

## Options

### Option A: Direct Provider Implementation

Implement OpenAI, Anthropic, and Gemini now.

Rejected. Too many unresolved substrate gaps would be solved procedurally.

### Option B: Source-Only Model Contract Only

Add `model.infer` to a manifest and stop.

Too small as the whole next wave. It may be the first implementation step, but
without provider metadata, secrets, scoped policy, and invocation design, the
contract would be a name without enough semantics.

### Option C: Boundary Sequence Before Provider Code

Design the capability/provider boundary, then implement the smallest source or
behavior slice.

Recommended.

## Review Questions

Before implementation planning, answer:

1. Is `model.infer` the right first capability name?
2. Should `core.models` own the model contract vocabulary, or should provider
   plugins declare capabilities directly first?
3. What is the minimum provider descriptor shape that does not require another
   rewrite after the first official provider?
4. What is the smallest safe secret-ref lifecycle for provider credentials?
5. Should provider/model scoped grants be implemented before any network call?
6. Is first implementation one provider, three sibling providers, or a
   provider pack?
7. What durable invocation facts are required before streaming?

## Verification Expectations

This docs-only step should verify:

```text
git status --short --branch
git diff --check
```

If the docs are committed, also verify:

```text
git log --oneline -5
```

No Python, npm, HTTP, provider SDK, or network verification is required because
this design must not change runtime behavior.

## Non-Goals

This design does not add code, tests, manifests, dependencies, settings,
secrets, runtime loading, network calls, provider SDKs, HTTP routes, Web Shell
behavior, conversation behavior, model outputs, artifacts, embeddings, search,
or 3D scene behavior.

## Proposed Next Step

After review, write an implementation plan for the smallest accepted first
slice. The likely first slice is a source-only model contract owner manifest
and guard tests, unless review decides the provider descriptor or secret-ref
boundary must come first.
