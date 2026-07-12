# ADR-079: Provider Model Scoped Invocation Authority Boundary

Date: 2026-07-03

## Status

Accepted

Amended by ADR-115: `composite_model` / `delegated` is an exact provider/egress
pair, and delegated inference requires exact downstream authority for both the
original caller and the delegator.

Extended by ADR-118: runtime artifact revisions and provider contract sidecars
are inspectable identity facts, not model authority. ADR-118 does not alter
grant matching, provider/model scope, or reauthorization semantics.

Amended in place on 2026-07-12: every active runtime `model.infer` provider,
including deterministic test providers and probes, must declare one exact
provider authority descriptor, and every invocation requires the derived exact
scoped grant. The former generic unscoped probe path is retired.

## Context

ADR-071 accepted `model.infer` as a provider-agnostic, policy-gated model
inference capability. ADR-072 accepted provider metadata facets so provider
descriptors remain small. ADR-073 accepted a text-first `model.infer`
request/response contract. ADR-074 through ADR-078 then added the connection,
vault, onboarding, and operation-scoped runtime secret-resolution boundaries
needed before a real provider can safely use configured credentials.

The project can now:

- validate a `model.infer` request and response shape;
- route an approved generic capability invocation to a selected provider;
- preserve secret-free capability invocation traces;
- create configured local connection instances;
- store required secrets outside ordinary settings;
- let a selected provider resolve a usable provider-owned default connection
  during an approved operation.

The project still has no official OpenAI, Anthropic, Gemini, Ollama, or other
provider SDK behavior. That absence remains correct. The next unsafe shortcut
would be to add a real cloud model provider while relying on the current
permission grant shape:

```text
caller_plugin_id + capability_name + risk_class
```

That shape was enough for probes and deterministic local proofs. It is too
broad for real model inference.

ADR-071 already established that real model permission scope must account for
provider and model context. A user should not grant one vague high-risk
`model.infer` permission and thereby authorize every future model provider,
model id, data-egress class, and cost profile.

## Problem Statement

The dangerous shortcut is:

```text
caller plugin
-> generic high-risk model.infer grant
-> selected provider OpenAI
-> selected model gpt-X
-> external network request
```

The user-visible grant would say only:

```text
plugin may use model.infer at high risk
```

It would not say:

- which provider is being used;
- which provider plugin owns the runtime behavior;
- which model id is being requested;
- whether input leaves the local node;
- which connection type is being used;
- whether the invocation is local, LAN, cloud, or user-owned remote runtime.

The system needs an authority fact narrow enough for the first official
provider call, but not a broad policy engine. It also should not encode
provider identity into capability names or expand the minimal active provider
descriptor.

## Options Considered

### Option A: Exact Scoped Permission Grants

Add a schema-bound scoped permission grant shape and implement only
`model.infer.authority_scope.v1` first.

This is the chosen option. It keeps the base permission model small while
allowing capability-specific authority scopes where the capability contract
requires them.

### Option B: Expand Existing Permission Grants With Provider Fields

Add nullable provider, model, and egress fields directly to the existing
permission grant contract.

This is rejected. It would make the base permission grant model carry
model-specific fields and would age poorly when web search, channels,
filesystems, devices, or physical-world capabilities need their own scopes.

### Option C: Provider-Specific Capability Names

Use separate capability names such as:

```text
model.infer.openai
model.infer.anthropic
model.infer.ollama
```

This is rejected. Provider identity is not capability identity. Callers should
request `model.infer` by contract and let policy, routing, and explicit
selection decide the provider.

### Option D: Current High-Risk Grant Is Enough

Let existing high-risk `model.infer` grants authorize all real model
providers.

This is rejected. It is too broad and would contradict the provider/model
scoped permission requirement accepted by ADR-071.

### Option E: Full Policy Expression Engine

Add wildcard grants, model families, provider families, budget predicates,
expiration, workspace scopes, and policy expressions now.

This is rejected. The project needs exact durable authority facts before it
needs a general policy language.

## Decision

Use Option A.

branespace adopts this boundary:

> Real `model.infer` provider calls require an exact, schema-bound scoped
> authority grant. The first accepted scope schema is
> `model.infer.authority_scope.v1`, covering the caller, capability, risk,
> selected provider, selected provider plugin, exact selected model id,
> conservative provider class, conservative data-egress class, and connection
> type provenance. Existing unscoped grants do not silently authorize real
> provider/model invocations.

This ADR does not add official provider SDK calls, model catalogs, model
defaults, routing roles, durable model invocation events, streaming, Web Shell
model picker behavior, or cross-plugin connection-use grants.

## Boundary Rules

### 1. Scoped Authority Is A Permission Fact

Provider/model authority must be represented as durable local permission
state, not UI state, provider settings, connection settings, environment
variables, or private runtime code.

The conceptual scoped grant key is:

```text
caller_plugin_id
capability_name
risk_class
authority_scope_schema_id
authority_scope_digest
```

The first matching rule is exact equality over that key.

There are no wildcards, model families, provider families, role defaults,
budget predicates, or policy expressions in this ADR.

### 2. The First Scope Schema Is `model.infer.authority_scope.v1`

The first accepted authority scope is a closed JSON object:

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

The first accepted provider classes are:

```text
deterministic_test
cloud_api
local_runtime
user_owned_remote_runtime
composite_model
```

The first accepted data-egress classes are:

```text
none
external_provider
local_process
local_network
user_owned_remote
delegated
```

Unknown fields and unsupported enum values must be rejected.

### 3. Model Authority Is Exact For The First Official Slice

The first official provider slice must use an exact selected model id.

For now:

```text
selected_model_id == payload.model.requested_model_id
```

If the request omits `payload.model.requested_model_id`, official provider
admission must fail before provider runtime invocation.

This ADR does not add provider defaults, role-based model routing, model
families, or model catalogs.

### 4. Data Egress Must Be Conservative

Cloud API providers must be classified as external data egress:

```text
provider_class: cloud_api
data_egress.class: external_provider
```

The first official OpenAI, Anthropic, and Gemini provider slices should use
that classification. Custom base URLs in connection settings must not lower
the classification without a separate accepted boundary.

Ollama and similar local runtimes require a later local-runtime provider
boundary. They should not be modeled as cloud egress, but they also should not
be smuggled into cloud provider logic.

The composite classification is an exact pair:

```text
provider_class: composite_model
data_egress.class: delegated
```

`composite_model` must not be paired with `local_process`, and `delegated` must
not be paired with another provider class. The pair means that the primary
provider's local process is not the final egress boundary; exact downstream
authority determines the effective provider, model, egress, and connection
scope.

### 5. Delegated Inference Requires Dual-Subject Downstream Authority

For a composite invocation, the original caller's primary scoped grant remains
required, but it cannot authorize downstream egress by itself. Before the
primary handler executes, the host must prove that the original caller holds
an exact `model.infer.authority_scope.v1` grant for the bound downstream
provider and selected model. The ordinary child invocation path must
independently prove the same exact downstream authority for the delegator
plugin.

Both checks use the conservative downstream provider class, data-egress class,
selected model, and connection type represented by the closed v1 scope. If
either subject lacks the exact grant, delegation fails closed before the
corresponding provider call. A local-primary grant must never launder external
egress.

### 6. Connection Instances Are Not Grants

Connection setup remains separate local state. A scoped model authority grant
may include `connection_type_id` for provenance and user comprehension, but it
does not grant access to arbitrary secret refs and does not bind to a concrete
connection instance in the first slice.

ADR-078 still controls runtime secret access:

```text
approved invocation
-> operation-scoped provider context
-> provider-owned default connection
-> secret by requirement name
```

Cross-plugin use of another plugin's connection type still requires a later
explicit grant or policy boundary.

### 7. Unscoped Grants Do Not Authorize Runtime Model Inference

Existing permission grants keyed by:

```text
caller_plugin_id + capability_name + risk_class
```

remain valid where the governing capability contract accepts unscoped
authority. They do not authorize an active runtime `model.infer` provider.

Every active runtime `model.infer` provider must declare exactly one canonical
authority descriptor for its provider identity. Missing or ambiguous authority
declarations invalidate that plugin's runtime contribution. Every
`model.infer` invocation must derive and match the exact scoped model authority
grant before invoking the selected handler. This rule applies equally to
deterministic tests, local runtimes, cloud providers, and composite providers.

The scoped grant is the permission grant. A separate generic high-risk grant is
not required unless a later ADR explicitly introduces layered grants. There is
no legacy probe exception.

### 8. Active Provider Descriptors Stay Small

Do not add provider class, model ids, connection types, model families, or
secret details to `ActiveCapabilityProviderDescriptor`.

The active descriptor remains routing identity:

```text
provider_id
provider_plugin_id
capability_name
risk_class
```

Scoped authority is derived during admission for a specific operation.

### 9. Provider Metadata Is Descriptive, Not Standalone Authority

Provider metadata facets may help inspection and display. They do not by
themselves authorize a call.

The authority grant matches the canonical closed authority scope digest. If a
provider cannot be classified conservatively, official admission should fail
until the provider contract is clearer.

### 10. Promptability Remains Diagnostic

Preflight and promptability may report a missing scoped grant and the
non-secret subject facts needed to explain it.

Promptability does not create authority. ADR-079 does not add a generic
prompt approval system.

### 11. Provider SDK Calls Remain Deferred

ADR-079 is a permission and authority boundary. It does not admit network
model inference.

The next implementation after this ADR should prove scoped model authority
without calling official provider SDKs. Official provider SDK work should be a
later ADR or implementation plan after the scoped authority substrate exists.

## Conceptual Flow

```text
caller plugin
-> model.infer request with exact requested_model_id
-> command admission
-> typed request validation
-> capability route selection
-> base caller/capability/provider eligibility checks
-> derive model.infer.authority_scope.v1
-> exact scoped grant lookup
-> provider handler selected
-> provider invocation context created
-> provider resolves usable own default connection
-> provider reads declared secret requirement
-> provider returns model.infer.response.v1
-> response validated
-> secret-free trace recorded
```

## Consequences

Positive:

- real model provider calls get a user-comprehensible authority boundary;
- one high-risk grant cannot silently authorize every provider and model;
- the active provider descriptor stays small;
- provider identity does not leak into capability names;
- the design remains compatible with future scoped permissions for other
  capability families;
- official provider SDK work has a safer landing surface.

Costs:

- official provider implementation waits one more slice;
- permission persistence needs a scoped grant contract and projection;
- promptability/preflight must learn one more denial reason;
- model defaults and model catalogs remain deferred;
- exact grants may feel repetitive until later role/default policy exists.

## Non-Goals

ADR-079 does not add:

- Python implementation code;
- migrations;
- CLI commands;
- HTTP routes;
- Web Shell behavior;
- official provider SDK dependencies;
- OpenAI, Anthropic, Gemini, Ollama, or local runtime calls;
- model catalogs;
- model picker UI;
- model family grants;
- role-based routing;
- provider/model defaults;
- per-connection grants;
- cross-plugin connection-use grants;
- durable model invocation events;
- usage or cost ledgers;
- streaming, cancellation, retries, or background workers;
- chat, conversation, memory, artifact, or agentic engine behavior.

## Companion Spec

Companion design:

```text
docs/superpowers/specs/2026-07-03-provider-model-scoped-invocation-authority-boundary-design.md
```
