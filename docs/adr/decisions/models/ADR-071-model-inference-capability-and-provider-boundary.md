# ADR-071: Model Inference Capability And Provider Boundary

Date: 2026-07-01

## Status

Accepted

Clarified 2026-11-25 for destination permission review. An inference provider
may report image input support for the exact available model in a content-free
options query that requests it. The host can use this evidence to preselect
the input shown for review. Missing evidence defaults the review to text.
The operator still chooses and approves the exact conversation scopes.

Amended 2026-11-23 with ADR-136 for model-specific image rejection. The provider may
commit the digest of one alternative native input during preparation. After a definitive
image-modality rejection, its single release requires the same Core request, current
authority and model revision, and a fresh count or estimate under the original accounting
method within the admitted token count. Ordinary prepared dispatch remains single-use.

Amended 2026-11-22 with ADR-159. An operator can set reasoning effort on a
provider connection and override it on a saved run profile. Inheriting the
connection and explicitly choosing the model default are distinct decisions.
Core carries the optional preference into model preparation. The provider
selects a native field only when its evidence covers the exact model and level.
Counting and inference use the same serialization. The preference grants no
authority, names no recipient and triggers no capability call when saved.

Owner-approved in-place amendment, 2026-11-12, coordinated with ADR-175:
model-fact discovery may be retained across builds for an exact provider release,
connection binding, model and authority scope. Only normalized model constraints
and accounting identity are retained; never counts, requests or an allocation
observed from a running model. Every distinct payload is still measured under
fresh disclosure authority and re-proves the retained facts. A mismatch fails the
current build and evicts discovery for a later build, without replay. Ambiguous
allocation provenance prevents retention. Unchanged selections render once within
a build; changed handles and compaction candidates retain distinct measurements.

Clarified 2026-11-24. The mounted provider may declare release-wide, fixed
constraints and accounting method during registration. Core binds them to the
selected connection, model and authority scope before budgeting. Every actual request receives a
guarded native measurement which must confirm the declaration. Providers with
deployment-specific limits or runtime allocations use per-target discovery.

Clarified 2026-11-04 with ADR-121/175: constructing a bound inference child
retains exact loaded publication and binding metadata without opening storage.
Construction checks local identity and lifetime, grants no authority and advances
no publication frontier. Actual child admission still reads current runtime and
exact grant facts before disclosure; intervening revocation or runtime changes
block that invocation.

Owner-approved in-place amendment, 2026-10-25: shared model-aware compaction;
see the dated amendment below and coordinated ADR-071/095 ownership.

Clarified 2026-11-02 with ADR-095: native measurement owns fresh disclosure and
result checks; an internal prepared request is data, not dispatch authority.
Amended 2026-11-04 with ADR-095 under the approved operation-owned storage plan:
native measurement result validation is local. Fresh authority belongs before
each provider disclosure and credential callback, not after returning inert
measurement facts. Revocation still blocks the next disclosure or publication.
Corrected 2026-11-04 after regression review, with ADR-095: prepared native
request consumption again requires current model/Context authority before Core
releases the request. This restores its guarded callback boundary and replaces
the earlier local-only exemption. Provider entry and credential callbacks remain
guarded. Clarified 2026-11-05 with ADR-095: provider entry owns role-participant
resolution; native request/credential release observes fresh model/Context authority
without repeating Computer resolution. Exact payload/model identity, single use,
lifetime and thread custody remain; revocation cannot recall already released bytes.

Amended by ADR-159 on 2026-10-02 only for additive unified-callable v4 model
presentation and correlation. Existing role ownership, approvals, grants, limits,
byte custody and historical packages retain their meanings.

Amended by ADR-159's owner-approved 2026-09-30 temporary-debugger amendment:
explicit local opt-in may copy prepared portable Agent requests into bounded,
expiring process memory. This separate diagnostic owner changes no model contract,
durable audit, provider protocol, content-persistence owner or effect authority.

Amended by ADR-159's owner-approved 2026-09-30 instruction-separation amendment:
additive `model.infer.contextual_tools.v3` carries bounded explicit instructions
separately from unchanged contextual input and tool exchange. Providers own native
translation; old packages, responses and independent authority remain exact.

Owner-requested in-place amendment on 2026-09-24, coordinated with ADR-081/121:
structured success requires complete validated JSON, not native constrained
generation. Providers may convey the exact result schema as a generation
instruction without a model-name allowlist. Native schema support is optional.
Exact request/response packages, authority, completion and validation remain
unchanged; this changes provider translation, not the consumer's value grammar.

Amended by ADR-121 on 2026-09-15 to admit the separate
`model.infer.structured.v1` contract for a bound Memory retention child,
including Memory inside a native-function-tool Agent profile. Existing text,
contextual and tools contracts remain immutable; the Agent's main model
contract and worker protocol do not change. The exact leaf-model grant remains
independent of the new package and binding admission.

Amended by ADR-159 on 2026-09-15 for function-tool Profile preparation only:
an exact model-option observation may be retained with unchanged mounted
release, settings and selected connection dependencies. This configuration
observation neither guarantees remote availability nor grants authority.
Other dynamic-inspection consumers retain their existing semantics.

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

Clarified 2026-11-05 with ADR-079/095/175 under the approved operation-owned
storage plan: a bound child admits its exact runtime and grant, validates the
typed request and appends started in one claim writer. Prior recovery facts share that writer. Context construction that
can invoke a compactor retains its earlier authority observation; no provider
callback spans a writer. Settlement records terminal and Context use together.
Fresh admission after the outer callback remains required. Optional generic
tracing retains its independent best-effort contract.

Clarified 2026-11-05 with ADR-079/175: public model preparation shares one owned
admission read across generic, primary and downstream authority. Invocation owns
one claim writer for fresh authority, prior recovery facts and started, closing it
before dispatch. Terminal facts retain their settlement writer. Pure helper checks
share the owner's facts; no preparation fact grants later effect authority.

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

## Structured Memory Retention Contract

The 2026-09-15 ADR-121 amendment admits one additive, high-risk `model.infer`
mode. Ordinary text generation can return an incomplete or non-JSON response
despite a JSON instruction. A successful structured result instead requires
explicit complete generation and host-validated schema conformance. This is an
acceptance invariant, not a guarantee of generation success or factual truth.
Memory owns retention meaning and its static schema. Engine action/finalizer
parsing is a second concrete consumer of the same mechanics, but changing the
Engine's own inference is outside this amendment.

~~~text
steward plugin: ai.branespace.core.models
contract id: model.infer.structured.v1
semantic profile: model.infer.semantics.structured.v1
request schema: model.infer.request.structured.v1
response schema: model.infer.response.structured.v1
result schema language: model.result_schema.v1
~~~

The closed request has `schema_version: 1`, the existing ordered nonempty text
`input`, required `model: {requested_model_id}`, optional
`generation: {max_output_tokens?}`, optional empty `metadata`, and required
`result_schema`. The selected model id is exact, nonempty and unpadded; the
output-token limit, when present, is a positive integer. `result_schema` has
exactly `schema_language: model.result_schema.v1`, `schema_canonical_json`, and
`max_result_bytes`. The schema is at most 16,384 UTF-8 bytes; the result limit
is an integer from 1 through 524,288 UTF-8 bytes. Schema strings and value
strings use the existing canonical JSON encoding: sorted keys, compact UTF-8,
and six-byte escapes for control characters. Neither is provider-native data.

`model.result_schema.v1` is closed and inert. Root depth is one; the maximum
schema depth is 8, with at most 256 schema-node objects and 64 properties per
object. A union node counts as one node and its alternatives increase depth.
Property names contain 1 through 255 UTF-8 bytes. These are the only nodes:

| Node | Fields and rules |
| --- | --- |
| object | `type`, `properties`, unique `required` subset of those properties, and `additionalProperties: false`; all four fields required |
| array | `type`, required `items`, optional `minItems`/`maxItems` from 0 through 65,536 |
| string | `type`, optional `minLength`/`maxLength` from 0 through 524,288 Unicode scalars; optional string `const` or 1 through 64 unique string `enum` members |
| integer | `type`, optional signed-64-bit `minimum`/`maximum`; optional integer `const` or 1 through 64 unique integer `enum` members |
| boolean | `type`, optional boolean `const` or 1 through 2 unique boolean `enum` members |
| null | `type` only |
| union | `anyOf` only, with 2 through 8 alternatives and no sibling keywords |

Lower and upper bounds are ordered; constants and enum members satisfy their
node's bounds. `const` and `enum` are mutually exclusive. Unknown keywords,
descriptions, defaults, references, recursive definitions, regexes, URLs and
executable expressions are invalid. Values admit only signed-64-bit integers,
never floats, exponent notation, non-finite values or negative-zero encoding;
all strings contain Unicode scalar values and all object keys are unique.
Value parsing is bounded before recursive JSON decoding, to depth 8 and
65,536 value nodes as well as the request's byte limit. Core checks the exact
schema and returned value without interpreting feature-specific meaning.
Absent bounds use the full range listed for their type; each container and
contained value counts as a value node, while object keys do not add nodes.

The closed response contains `schema_version: 1` and required
`outcome: complete | max_output_tokens | provider_stopped | refused`.
`value_canonical_json` is required only for `complete` and forbidden otherwise.
Optional `usage` remains empty. Optional `provider_trace` has the existing
four provider/schema fields, identifying this new request and response.
Only a complete, bounded, canonical JSON value conforming to the exact request
schema becomes a successful structured result. Missing completion evidence,
malformed JSON, duplicate keys, invalid Unicode, excess limits or schema
mismatch never becomes success. Non-complete outcomes expose only their closed
reason and no partial output or refusal prose. They do not authorize a Memory
semantic result, fallback, automatic regeneration or retry. Existing uncertain
effect classification remains unchanged.

The generic capability invocation may succeed for a valid returned envelope;
this is not semantic structured-result success. The model-native terminal is
`failed` with `model_result_max_output_tokens`, `model_result_provider_stopped`
or `model_result_refused` respectively, with no response value or fabricated
provider exception. ADR-079 fixes the content-free terminal mapping. At the
host boundary, invalid returned structured envelopes, malformed complete JSON
and schema mismatches remain `response_invalid`. Provider-native wire or
translation failures, including generated JSON rejected inside the adapter,
retain ADR-081's typed `provider_failed` classification. Both paths withhold
the semantic result; neither authorizes fallback or retry.

The selected provider must declare the exact structured package and validate
the requested schema before model disclosure. Under the 2026-09-24 amendment,
native schema enforcement is optional: the adapter may convey the exact schema
as a generation instruction in its ordinary text-generation protocol. This is
one implementation of the structured contract, not a fallback invocation of a
different contract. Unsupported contract constraints are rejected rather than
omitted, weakened or accepted without validation. Core independently validates
the returned instance in every case. A finite model-name allowlist is not an
admission requirement; model catalogs cannot guarantee generation success.

The published structured semantic profile's prohibition on replacing unsupported
constraints with text inference remains a prohibition on dropping the structured
contract or its validation. Schema-instructed provider translation still returns
only the same validated structured envelope; it is not ordinary text success.
The package bytes and digests therefore remain unchanged.

Provider-local formatting instructions may accompany the unchanged ordered
consumer text. An adapter may remove bounded outer JSON whitespace and one
whole-output Markdown fence (unlabelled or `json`, case-insensitive, LF or CRLF)
before canonicalization. It must not extract a substring from prose, choose
among several candidate values, repair malformed JSON, or accept partial output.
The exact schema, byte/depth/node limits and completion evidence still apply.
The selected model is sent unchanged; no model substitution or second inference
attempt is authorized. Provider-resolved response aliases are protocol metadata,
not a new routing decision or independent proof of remote model identity.

ADR-079's existing `model.infer.authority_scope.v1` continues to identify the
same exact caller/provider/model/egress/connection effect. Its current grant is
required; it alone does not establish structured package eligibility. Exact
package, sidecar, child binding and outer operation admission are independent
conjuncts. This amendment creates no new grant schema, grant migration, saved
Profile rewrite, source activation, prompt rewrite or context reordering.
The ordinary `model.infer.v1`, contextual and native-tools package bytes,
scopes, semantics and worker protocols remain unchanged.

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

### Model-aware context admission (2026-10-25)

The owner approved replacing fixed conversation windows with an explicitly bound
compaction plugin, shared by Basic Inference and Agent model rounds. Providers
report context/input/output constraints and the effective deployment allocation;
unknown facts remain absent. Exact provider, logical connection, model/route,
configuration and accounting revisions bind budget preparation to dispatch.
Provider-native request measurement includes instructions, tool schemas/exchanges,
structured output and media. A remote counter is content disclosure under model
authority, never a metadata-catalog read. Measured, estimated and unsupported
accounting remain distinct. Core owns generic validation, not model tables,
tokenizers, provider wire formats or summarization policy.

The native measurement owner checks authority immediately before its provider
callback. It validates the returned type, exact request, connection and model
identity locally; accepting these internal facts grants no effect or release.
Compaction orchestration consumes that protected callback without repeating
model admission around it. Retained exact
measurement facts may be reused locally; source access and final model dispatch
retain their own fresh checks. Internal preparation return validates identity,
payload and budget without claiming that a later disclosure is authorized.

The selected compaction module supplies explicit fallback policy: a user-editable
32,000-token initial default and exact provider/connection/model overrides. These
are assumptions, not provider guarantees. Known effective constraints always win;
settings fill missing capacity only. Output reservation and estimate headroom are
explicit settings. A provider's separate input/output constraints must not be
misinterpreted as one shared context window. All consumers use one resolved budget.
An override without a connection applies to that exact provider/model pair;
an explicit matching connection takes precedence. Neither may replace known limits.
An opaque router is budgeted by its public accepted envelope or configured alias;
a hidden destination cannot borrow another model's facts. Prepared route changes
invalidate measurement. Summarizer/classifier calls use their own model budgets.

This is an owner-approved pre-public cutover with no development-home compatibility
requirement. Fixed semantic history/input-block/output-token ceilings are replaced
by resolved model budgets. Physical acquisition, decoding and transport stay
bounded through scoped references, paging and explicit resource policies; bounds
must never silently omit conversation history. Existing effect authority, tool
settlement and uncertain-outcome rules are not relaxed.
