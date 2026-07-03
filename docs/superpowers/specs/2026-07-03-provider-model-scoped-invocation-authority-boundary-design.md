# Provider Model Scoped Invocation Authority Boundary Design

Date: 2026-07-03

## Status

Draft for review. Companion to proposed ADR-079.

## Target ADR

ADR-079: Provider Model Scoped Invocation Authority Boundary

## Goal

Define the authority boundary needed before branespace adds official
OpenAI, Anthropic, Gemini, Ollama, or other real model provider calls.

The design answers one question:

```text
What must a user grant before a plugin can invoke a real model provider?
```

The answer is:

```text
caller plugin
-> capability: model.infer
-> selected provider
-> exact selected model id
-> conservative data-egress class
-> exact scoped authority grant
-> approved invocation
-> provider-owned runtime connection context
```

The current unscoped permission grant:

```text
caller_plugin_id + capability_name + risk_class
```

is intentionally too broad for real cloud model inference.

## Current State

The repository currently has:

- `model.infer` accepted as the first model inference capability boundary;
- text-first `model.infer.request.v1` and `model.infer.response.v1`
  validation;
- deterministic local model inference proof behavior;
- minimal active provider descriptors with provider id, provider plugin id,
  capability name, and risk class;
- provider metadata facet schema declarations, but no accepted
  provider-specific facet value fields;
- source-only first-party provider connection type declarations for OpenAI,
  Anthropic, Gemini, Ollama, Brave Search, and Slack;
- durable connection lifecycle, global defaults, vault backends, and trusted
  CLI/local HTTP connection onboarding;
- operation-scoped provider context for runtime connection and secret access;
- secret-free capability invocation traces;
- permission grants keyed by caller plugin, capability name, and risk class.

The repository does not have:

- provider/model scoped grants;
- provider/model/data-egress scoped promptability;
- official provider SDK calls;
- network model inference behavior;
- accepted model catalogs;
- provider/model routing defaults;
- per-user, per-project, per-conversation, per-model, or per-connection
  defaults;
- durable model invocation events;
- streaming, cancellation, retries, usage/cost ledgers, or model output
  persistence.

## Problem

The current permission grant shape is enough for probes:

```text
caller plugin X may use capability model.infer at high risk
```

It is not enough for real model providers. A single high-risk grant must not
silently authorize:

- every future `model.infer` provider;
- a switch from local Ollama to OpenAI cloud egress;
- a switch from one provider account to another authority surface without
  visible setup policy;
- a switch from a low-cost model to a much more expensive model;
- future multimodal, file, tool-call, retrieval, or streaming behavior.

The first real model provider call needs a narrower fact:

```text
caller plugin X may call model.infer through provider P using model M under
data-egress class E
```

This is a permission fact. It must not be hidden in UI state, provider
settings, connection settings, or private provider runtime code.

## Design Recommendation

Add scoped capability authority as a small, exact-match extension to the
permission model, and implement only the `model.infer` authority scope first.

The generic shape is:

```text
caller_plugin_id
capability_name
risk_class
authority_scope_schema_id
authority_scope
authority_scope_digest
```

For ADR-079, the only accepted authority scope schema is:

```text
model.infer.authority_scope.v1
```

The first matching rule is exact:

```text
same caller_plugin_id
same capability_name
same risk_class
same authority_scope_schema_id
same authority_scope_digest
```

There are no wildcards, provider families, model families, model roles,
budget ranges, predicates, inheritance, or policy expressions in the first
slice. Exact matching keeps the authority substrate inspectable and hard to
misread.

## Scope

In scope:

- proposed `model.infer.authority_scope.v1`;
- provider/model/data-egress scoped permission grants;
- exact authority scope digesting;
- scoped grant and revoke lifecycle as durable events;
- scoped grant projections as derived state;
- admission rule that real `model.infer` providers require a matching scoped
  grant;
- preflight/promptability diagnostics for missing scoped grants;
- conservative data-egress classification;
- exact model id authority for the first official provider slice;
- architecture guards preventing official provider SDK calls without scoped
  model authority.

Out of scope:

- official provider SDK calls;
- adding OpenAI, Anthropic, Gemini, or Ollama runtime behavior;
- broad generic policy expressions;
- wildcard model grants;
- model family grants;
- role-based model routing;
- provider/model defaults;
- cross-plugin connection-use grants;
- per-connection grants;
- model catalogs;
- price catalogs;
- usage/cost ledgers;
- durable model invocation events;
- streaming, cancellation, retries, or background workers;
- Web Shell model picker behavior;
- conversation, message, memory, artifact, or agentic engine behavior.

## Authority Scope Shape

`model.infer.authority_scope.v1` is a closed JSON object.

Conceptual shape:

```text
schema_version: 1
provider:
  provider_id: string
  provider_plugin_id: string
  provider_class: string
model:
  model_id: string
data_egress:
  class: string
connection:
  connection_type_id: string | null
```

Proposed first-slice `provider_class` values:

```text
deterministic_test
cloud_api
local_runtime
user_owned_remote_runtime
```

Proposed first-slice `data_egress.class` values:

```text
none
external_provider
local_process
local_network
user_owned_remote
```

The first official cloud provider should use:

```text
provider_class: cloud_api
data_egress.class: external_provider
```

The deterministic local proof should use:

```text
provider_class: deterministic_test
data_egress.class: none
```

Ollama should not be treated as cloud egress. Its future provider class should
be `local_runtime`, with `local_process` or `local_network` egress depending
on the accepted runtime boundary.

`connection_type_id` is included for provenance and user comprehension. The
first slice does not bind grants to a concrete connection instance. A global
default connection remains separate local policy state. Future per-caller,
per-project, per-conversation, per-model, or per-connection routing requires
another ADR.

## Model Selection Rules

The first official provider slice should require an exact model id in the
model inference request:

```text
payload.model.requested_model_id
```

For the first official slice:

- the selected model id is exactly the requested model id;
- no provider default model is used;
- no model role is resolved;
- no model family is matched;
- no provider-private routing changes the authority scope.

If the request omits a model id, official provider admission should fail with
a sanitized reason such as:

```text
model authority scope unavailable
```

The deterministic local proof may keep its existing behavior if it remains
explicitly classified as non-official, non-network, and non-egress.

## Grant Lifecycle

Scoped model authority should be durable and event-first.

Candidate event types:

```text
kernel.permission.scoped_granted
kernel.permission.scoped_revoked
```

Candidate payload fields:

```text
caller_plugin_id
capability_name
risk_class
authority_scope_schema_id
authority_scope
authority_scope_digest
granted_by / revoked_by
origin
```

The projection may expose current scoped grants for inspection and admission.
The event payload is canonical. Projection rows are derived state.

The existing unscoped permission events remain valid for their existing
purpose. They should not silently authorize scoped `model.infer` provider
calls once official providers are introduced.

## Admission Flow

The future official model provider invocation flow should be:

```text
trusted command admission
-> model.infer request validation
-> provider route selection
-> base capability eligibility checks
-> model authority scope derivation
-> exact scoped grant lookup
-> provider handler invocation
-> operation-scoped connection context
-> response validation
-> secret-free trace
```

The base eligibility checks remain useful:

- caller plugin must be active;
- caller plugin must declare `model.infer` as required;
- selected provider must provide `model.infer`;
- provider descriptor risk still participates in the scope.

For official real provider calls, the scoped grant is the permission grant. A
separate generic high-risk grant should not be required unless a later ADR
explicitly introduces layered grants.

## Promptability And Recovery

Promptability remains diagnostic, not authority.

Preflight may report:

```text
scoped model authority grant required
```

with non-secret subject facts:

- caller plugin id;
- capability name;
- selected provider id;
- selected provider plugin id;
- selected risk class;
- selected model id;
- provider class;
- data-egress class;
- connection type id, if applicable.

ADR-079 does not add a generic prompt approval system. Fixed recovery commands
for earlier permission dogfood remain separate and do not imply authority to
grant arbitrary model/provider scopes.

## Provider Metadata

Provider metadata facets remain descriptive and non-secret. They are useful
for display and inspection, but they are not standalone authority.

For ADR-079, the authority scope used for matching is the canonical closed
scope object produced by host-side admission logic. Provider metadata may help
derive display labels and conservative classifications, but the grant matches
the canonical authority scope digest.

If a provider cannot supply a trustworthy classification, the host should use
the conservative external class or deny admission until the provider contract
is clearer.

## Connection Interaction

ADR-078 allows a provider plugin to resolve a usable default connection for a
connection type it owns during an approved invocation.

ADR-079 does not change that rule. It adds a preceding authority check:

```text
model scoped grant must match before runtime secret resolution
```

Cross-plugin use of another plugin's connection type remains deferred.
Connection type declarations must not hard-code allowed consumer plugin lists.

Explicit/shared connection instances remain valid setup state. They are not
permission grants.

## Error Handling

Errors must stay sanitized.

Good reasons:

```text
model authority scope unavailable
scoped model authority grant required
scoped model authority grant revoked
selected model id is required
provider classification unavailable
```

Bad reasons:

```text
raw provider request body
raw provider response body
secret ref
API key
dotenv path
environment value
stack trace
SDK exception object
```

No authority error should include secret material, raw headers, provider SDK
objects, local source roots, or full prompt payloads.

## Testing Strategy

The implementation plan should test:

- authority scope validation rejects unknown fields and unsupported enum
  values;
- scope digesting is deterministic;
- exact matching admits only the same provider/model/egress scope;
- unscoped grants do not authorize scoped official provider calls;
- revoked scoped grants do not authorize calls;
- missing model id fails before provider runtime invocation;
- missing provider classification fails conservatively;
- deterministic local proof behavior remains available where intended;
- scoped grant events replay into projection state;
- traces and errors remain secret-free and prompt-payload-free;
- architecture guards block official provider SDK imports before ADR-079
  implementation accepts the scoped authority boundary.

## Options

### Option A: Exact Scoped Permission Grants

Add a schema-bound scoped permission grant shape and implement only
`model.infer.authority_scope.v1` first.

This is recommended. It is small, durable, inspectable, and future-compatible
without accepting a broad policy language.

### Option B: Expand Existing Permission Grants With Provider Fields

Add nullable provider/model fields to the current grant table and event
payload.

This is rejected. It would couple the base permission system to model
inference and make future scoped capabilities awkward.

### Option C: Provider-Specific Capability Names

Use capability names such as:

```text
model.infer.openai
model.infer.anthropic
model.infer.ollama
```

This is rejected. It turns provider identity into capability identity and
breaks provider-agnostic callers.

### Option D: Current High-Risk Grant Is Enough

Allow a high-risk `model.infer` grant to authorize all selected providers and
models.

This is rejected. It is too broad for real provider calls and contradicts
ADR-071's provider/model scoped permission requirement.

## Recommendation

Proceed with ADR-079 as an authority boundary before official provider SDK
work.

After ADR-079 is accepted, the next implementation plan should add exact
scoped model authority grants and prove them with the existing deterministic
model inference path or a narrow non-network provider proof. Only then should
branespace add the first official provider runtime slice.
