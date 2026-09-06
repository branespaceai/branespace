# ADR-071: Model Inference Capability And Provider Boundary

Date: 2026-07-01

## Status

Accepted

Amended by ADR-121 on 2026-07-17 to admit the separate high-risk
`model.embed.v1` contract and inert `model.provider_options.v1` runtime facet
without changing `model.infer.v1`.

Amended by ADR-136 on 2026-08-23 to admit the separate
`model.infer.contextual.v1` request contract for exact host-materialized
artifact versions. The existing `model.infer.v1` contract remains text-only.

Amended by ADR-148 on 2026-08-29 to admit native raster generation and Web
search only as the separate `image.generate.v1` and `web.search.v1`
capabilities. `model.infer.v1` and `model.infer.contextual.v1` gain no tool,
image-output, search, authority, or provider-native payload meaning.

ADR-148's 2026-08-29 in-place correction preserves image v1 and makes the
separate `image.generate.v2` contract current for native raster generation.
Text inference remains unchanged and Web search remains v1.

Amended by ADR-159 on 2026-09-06: two additive model tools contracts carry bounded definition and exchange arrays as ordinary closed fields with inner canonical JSON strings; model.infer.v1 and all prior inference contracts remain immutable.

## Context

Model inference is a shared effect used by conversation, agent, memory,
artifact, and future multimodal plugins. It is not owned by any one of those
features. Allowing callers and providers to exchange private JSON, or allowing
a surface to choose a concrete provider through hidden state, would couple the
product to individual provider implementations.

The kernel therefore needs one typed capability family, a deliberately small
provider identity, a separate place for descriptive provider metadata, and
deterministic provider/model selection when multiple compatible providers are
active.

## Decision

`model.infer` is a high-risk, provider-agnostic capability. Provider plugins
implement it through the ordinary capability runtime. The kernel mediates
routing, contract validation, authority, operation-scoped host access, and
durable metadata; it does not implement provider protocols or model behavior.

The accepted v1 contract package is:

~~~text
steward plugin: ai.branespace.core.models
contract id: model.infer.v1
request schema: model.infer.request.v1
response schema: model.infer.response.v1
~~~

Providers and callers pin the exact package identity as governed by ADR-117.
Runtime artifact and provider-contract sidecars are governed by ADR-118. Those
facts are distinct from provider metadata and from invocation authority.

## V1 Contract

All v1 objects are closed: unknown fields are invalid. All strings must contain
Unicode scalar values; lone UTF-16 surrogate code points are invalid.

The request shape is:

~~~text
schema_version: 1
input:
  - type: text
    text: non-empty string
generation?:
  max_output_tokens?: positive integer
model?:
  requested_model_id?: non-empty, unpadded string
metadata?: {}
~~~

The `input` array is non-empty and may contain more than one text block.
`generation`, `model`, and `metadata` are optional closed objects.
`metadata` is empty in v1. Structural validation permits an omitted model
id, but an active runtime invocation requires an exact model id under ADR-079.

The response shape is:

~~~text
schema_version: 1
output:
  - type: text
    text: string
stop_reason?: complete | max_output_tokens | provider_stopped
usage?: {}
provider_trace?:
  provider_id: non-empty, unpadded string
  provider_plugin_id: non-empty, unpadded string
  request_schema: non-empty, unpadded string
  response_schema: non-empty, unpadded string
~~~

The `output` array is non-empty and may contain more than one text block.
Output text may be empty. `usage` is an empty object in v1, and
`provider_trace`, when present, has exactly the four fields above.

Text is the only accepted v1 block type. Image, audio, video, file, artifact,
object, URL, tool-call, and other blocks require a separately accepted
contract version or extension. The content-block shape preserves that
evolution path without claiming unsupported behavior now.

## Boundary Rules

### 1. Model Inference Is A Primitive

`model.infer` transforms supplied model input into model output under policy.
It does not own conversation state, message creation, memory retrieval,
planning, tools, Jobs, Runs, Moves, retries, artifacts, or UI. Composite model
transformation remains bounded by ADR-115; agent execution remains a distinct
capability.

### 2. Validation Surrounds Provider Execution

The host validates `model.infer.request.v1` before provider execution and
validates `model.infer.response.v1` before returning success. A provider may
translate to and from its private protocol internally, but it must not expose a
provider-specific public request or raw provider response as `model.infer`.

Generic capability envelopes prove transport shape only. They do not replace
the model contract.

### 3. Providers Are Plugins

Cloud APIs, local runtimes, user-owned remote runtimes, composite model
providers, and future providers are plugins. First-party providers use the
same registration, contract, authority, connection, and inspection boundaries
as third-party providers.

The kernel must not contain provider SDK imports, endpoint paths,
provider-specific credential formats, model lists, pricing, or protocol
translation.

### 4. Active Provider Identity Stays Small

`ActiveCapabilityProviderDescriptor` contains exactly:

~~~text
provider_id
provider_plugin_id
capability_name
risk_class
~~~

Model catalogs, modalities, limits, costs, settings, connection requirements,
egress descriptions, UI hints, contract sidecars, and authority scope do not
belong in this routing descriptor.

### 5. Descriptive Metadata Is A Separate Facet

Capability-specific provider metadata belongs in plugin-declared,
schema-described metadata facets whose subject is a provider. Facet data is
non-secret, closed or otherwise schema-constrained, inspectable, and published
only for subjects the contributor is authorized to describe.

Facet data is descriptive. It does not activate a plugin, register a handler,
select a provider, grant authority, mutate settings, or expose secrets.

The accepted `model.infer.provider_metadata.v1` declaration is an
intentionally empty closed schema.
No model-provider metadata fields are accepted merely because an adapter can
produce them. Richer fields require an explicit schema evolution rather than
an arbitrary property bag or growth of the active provider descriptor.

### 6. Selection Is Explicit Or Host-Bound

Multiple `model.infer` providers may coexist. The trusted direct invocation
surface requires an explicit active caller plugin id, provider id, and model
id. The selected model id is carried in the typed request and is subject to
exact authority.

Ambiguity, missing selection, unavailable providers, and provider/model
mismatches fail closed. Provider metadata does not choose a provider. A
provider may not override the selected provider or model through payload
metadata, connection settings, or private state.

Any deterministic default or role choice must be represented by a
kernel-mediated binding/profile decision under ADR-097. It must not be a
private UI default or an uninspectable plugin preference. Immutable
operation-bound selections used by accepted composite or agent contracts are
also host-authored; they are not routing input supplied by provider code.

### 7. Authority, Connections, And Facts Stay Separate

Provider/model authority and durable invocation facts are governed by
ADR-079. Connections and operation-scoped secret access are governed by
ADR-074. Descriptive metadata, a configured connection, or possession of a
contract package reference is never invocation authority.

### 8. Content Persistence Has A Separate Owner

The model response may return validated output to the caller, but
`model.infer` does not persist prompts or outputs as conversations,
messages, memories, or artifacts. A consuming plugin may create those durable
objects through its own accepted contracts and authority.

## ADR-121 Embedding And Model-Options Amendment

The old rule admitted only provider-neutral `model.infer.v1`, kept
`model.infer.provider_metadata.v1` empty, and deferred model catalogs.
ADR-121 adds this separate package:

~~~text
steward plugin: ai.branespace.core.models
capability name: model.embed
contract id: model.embed.v1
semantic profile: model.embed.semantics.v1
request schema: model.embed.request.v1
response schema: model.embed.response.v1
vector-space schema: model.embed.vector_space.v1
~~~

The package maps one bounded ordered text batch and exact model to corresponding
vectors in one resolved vector space. The host validates order, cardinality,
dimensions, finite non-zero values, model identity, and vector-space identity
around provider execution. Exact closed field and encoding shapes belong to
the ADR-117 package. `model.infer.v1`, its grants, provider identities, schemas,
and facts remain unchanged and cannot authorize embedding.

`model.provider_options.v1` is a host-only runtime facet returning bounded
closed options for an exact active provider, owned by the publisher, and for
capability `model.infer` or `model.embed`. Embedding options expose the
strongest honestly resolvable `model.embed.vector_space.v1`; unresolved choices
remain unavailable rather than being substituted.

The facet is dynamic inspection, not provider metadata, a persistent global
catalog, a user-invokable capability, or a router. Listing an option grants no
selection, connection, secret, invocation, or egress authority. Stored
settings remain ordinary exact provider/model objects. This amendment is
needed because embeddings have different output, mathematical identity,
validation, drift, and authority from text inference.

## Consequences

Callers remain portable across providers, multiple providers remain
installable at once, and provider details do not become kernel policy. The v1
surface is intentionally text-only and non-streaming; multimodal blocks,
streaming, tools, normalized usage, pricing, model catalogs, and provider
defaults require later contract work; ADR-121's bounded provider-options facet
is not such a persistent/global catalog.
