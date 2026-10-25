# ADR-081: Official Model Provider Runtime Boundary

Date: 2026-07-04

## Status

Accepted

Owner-approved in-place amendment, 2026-10-25: shared model-aware compaction;
see the dated amendment below and coordinated ADR-071/095 ownership.

ADR-148's owner-approved 2026-10-03 in-place Web amendments replace the fixed
action-count guard with a finite configurable request budget and admit validated
final answers supported by completed actions when other action records are discarded.
Completed response/answer and native-execution evidence remain required; discarded
statuses are not rewritten. Content-free counts record overruns and discarded actions.
Provider cost enforcement is not guaranteed. Existing result bounds, authority,
public contracts and no-retry rules remain unchanged.

Amended by ADR-159 on 2026-10-02 only for additive unified-callable v4 model
presentation and correlation. Existing role ownership, approvals, grants, limits,
byte custody and historical packages retain their meanings.

Amended by ADR-159's owner-approved 2026-09-30 instruction-separation amendment:
providers claiming exact `model.infer.contextual_tools.v3` map its instructions
to their native instruction channel, preserving context and tool exchange.
Unsupported combinations reject before dispatch without flattening fallback.
Old contracts, continuation restrictions and effect authority remain unchanged.

Owner-approved in-place amendment on 2026-09-24: long embedding inputs retain
all text through provider-owned, metadata-sized chunk preprocessing. The public
one-vector-per-input contract and exact authority remain unchanged.

Owner-requested in-place amendment on 2026-09-24, coordinated with ADR-071/121:
the old native-schema-only rule is replaced by provider-owned schema instruction
and strict result validation. Native enforcement is optional, and finite model
lists do not gate structured inference. The exact selected model, authority,
package, terminal outcomes and prohibition on automatic retries are unchanged.

Amended by ADR-168 on 2026-09-21 to admit provider-local input/output token
normalization through its optional operation-scoped usage callback. Provider
wire formats stay plugin-local, missing counts remain unknown, and existing
model response packages and their empty usage fields remain immutable.

Amended by ADR-121 on 2026-09-15 to admit explicit provider support for
`model.infer.structured.v1` only for the independently bound Memory retention
child. Schema translation and closed completion/refusal mapping remain
provider-local. Ordinary and native-tools request/response behavior is unchanged.

Amended by ADR-121 on 2026-07-17 to admit separate OpenAI and Ollama
`model.embed` providers and bounded `model.provider_options.v1` contributions
while preserving both accepted inference providers.

Amended by ADR-131 on 2026-08-21 to admit an optional, separate
provider-account model catalog facet and OpenAI account model enumeration,
without treating provider listing as endpoint compatibility or changing model
invocation admission.

Amended by ADR-136 on 2026-08-23 to permit official providers to claim and
encode the separate contextual inference contract only for explicitly
supported media/model combinations; silent attachment omission is forbidden.

Amended by ADR-139 on 2026-08-24 to admit the single closed
provider-independent `CapabilityProviderFailure` alternate outcome while
keeping all provider-protocol classification and raw diagnostics plugin-local.

Amended by ADR-148 on 2026-08-29 to permit the official OpenAI plugin to
register distinct `image.generate.v1` and `web.search.v1` providers with their
own handlers, sidecars, authority descriptors, and exact compatibility. Any
provider-native multi-output protocol remains plugin-local and never widens
the text-inference handler.

ADR-148's 2026-08-29 in-place correction preserves the immutable image v1
provider release and requires a new provider release to register current
`image.generate.v2`. Its provider-local request fixes image dimensions at 1024
by 1024 pixels; Core's provider-neutral request gains no dimension field.

## Context

The public `model.infer` contract, connection/vault boundary, exact model
authority, and durable invocation facts are provider-agnostic. A real provider
still needs protocol translation, dependency choices, endpoint validation,
credential application, timeout behavior, and error normalization.

Putting those concerns in the kernel or in one generic app-service model
client would make provider behavior host policy. Returning raw provider JSON
would instead make callers depend on a concrete adapter. Both outcomes violate
the plugin boundary.

## Decision

Every model provider protocol is implemented by a plugin-local runtime
adapter. The host supplies only the generic capability membrane, typed
`model.infer.v1` contract, exact authority admission, operation-scoped
connection context, durable invocation facts, and trace boundary.

The adapter owns provider protocol translation and returns only a validated
`model.infer.response.v1` shape. Provider endpoints, request formats,
authentication details, model conventions, and provider-specific settings do
not become kernel or generic app-service behavior.

The repo-local OpenAI cloud adapter and Ollama local adapter are accepted
dogfood implementations of this boundary. Their provider-specific choices are
not standards for unrelated providers.

## Structured Memory Child Provider Support

For ADR-121's 2026-09-15 focused amendment, a provider may additionally declare
the exact `model.infer.structured.v1` package. Its existing provider identity
and ADR-079 authority descriptor may be reused; the structured sidecar and
schema validation are separately required. A model listing,
ordinary text claim or current leaf-model grant alone is insufficient.

The 2026-09-24 amendment removes the requirement to request native schema
constraints. An adapter may send the exact schema as an instruction through its
ordinary text-generation endpoint, with the selected model unchanged. It must
validate the result against that schema. Native enforcement may additionally
be used when supported, but is not the source of structured-result validity.
An adapter must not enumerate model names to admit this portable path, drop
schema keywords, rewrite or reorder consumer input, change the Agent's main
tool protocol, or retry an incomplete or uncertain inference. Unsupported
endpoints/models and invalid generation remain ordinary typed failures.

Provider-specific protocol wrappers and the bounded whole-output Markdown
framing admitted by ADR-071 may be removed before canonicalization. No prose
search, best-effort JSON repair or automatic regeneration is permitted. Provider
response aliases may be observed as metadata; they do not replace the exact
model in the authorized request or establish independent remote identity proof.
These translation rules do not become Memory semantics or kernel provider code.

Only confirmed complete generation may carry `value_canonical_json`. The
adapter maps incomplete output, provider stops and refusals to the closed
outcomes in ADR-071, withholding partial text and refusal prose. Core still
checks canonical JSON, bounds and the exact requested schema before accepting
structured success. Connection, credential, cancellation, deadline, egress and
durable unknown-outcome rules remain unchanged. No provider/model is selected,
activated, qualified or guaranteed available merely by accepting this boundary.

## Runtime Contribution

### 1. Registration Uses Ordinary Runtime Contracts

A model provider plugin contributes one coherent runtime identity:

~~~text
active capability provider descriptor
model.infer handler
exact model authority descriptor
model.infer.v1 provider contract sidecar
~~~

The provider id, provider plugin id, capability, risk, activated manifest,
runtime artifact revision, and contract identity must agree. Invalid,
mismatched, partial, or ambiguous contributions fail activation/runtime
publication atomically.

Contract package references and sidecars follow ADR-117 and ADR-118. They
prove declared compatibility and runtime identity, not invocation authority;
ADR-079 remains the authority boundary.

### 2. Provider Code Is Plugin-Local

Provider-specific imports, protocol payloads, URL rules, authentication
headers, connection setting semantics, response parsing, and provider error
mapping stay in the provider runtime.

They must not be added to:

- `branespace.kernel`;
- `branespace.data_layer`;
- inbound surfaces;
- generic capability invocation;
- generic connection or vault services; or
- a shared host-owned model HTTP client.

The kernel may define generic closed enums and contracts required by authority
or validation. It must not know provider endpoint paths, model lists, pricing,
credential formats, or SDK objects.

### 3. Repo-Local Adapters Use Direct HTTP

The accepted repo-local OpenAI and Ollama adapters use Python standard-library
HTTP from plugin-local code. Core has no provider SDK or third-party HTTP
client dependency.

This dependency boundary is not a permanent ban on all plugin-local SDKs.
Adopting an SDK requires a deliberate provider-plugin
dependency and packaging decision; it must not change the public contract or
pull provider abstractions into Core.

## Invocation Rules

### 4. Host Admission Precedes Provider Effects

Before an adapter runs, the host must have:

1. admitted the command;
2. selected the exact provider;
3. admitted the exact provider/model authority scope;
4. validated `model.infer.request.v1`; and
5. appended the model invocation started event.

The adapter cannot lower risk, change provider/model selection, accept routing
overrides, or bypass the host-owned binding. It receives only the selected
operation context and request.

### 5. Connection And Secret Use Is Scoped

An adapter resolves only its own activated connection type through
`ProviderInvocationContext`. It reads declared credentials by requirement
name and does not read arbitrary refs, environment variables, dotenv files,
private settings, or vault handles directly.

The adapter must not retain the context, runtime connection, callbacks, or
secret wrapper beyond the call. ADR-074 revokes the shared scope after
provider execution.

A provider with no secret requirement still uses the same connection and
authority boundary when it has provider-owned runtime settings.

### 6. Translation Is Explicit In Both Directions

The adapter translates the typed request into its private provider protocol
and translates the provider result into `model.infer.response.v1`.

It must not return raw provider JSON, SDK objects, headers, transport
responses, or private error bodies through the capability envelope.
Provider-specific data may be represented only after the public contract
accepts a bounded field for it.

The v1 adapter surface is text-only and non-streaming. Multiple v1 text blocks
remain valid contract input/output; each adapter owns the
provider-specific mapping without changing their public meaning.

### 7. Failures Are Bounded And Sanitized

Adapters use explicit bounded timeouts and do not perform automatic retries in
the accepted v1 path. Transport failure, timeout, malformed provider data, and
response-contract failure become coarse sanitized outcomes.

For `model.infer.structured.v1`, provider-native wire and translation failures,
including generated JSON or schema violations rejected inside the adapter,
remain typed `provider_failed` outcomes. Invalid structured envelopes or
complete instances returned across the plugin boundary are `response_invalid`
at the host. Neither path returns a semantic result, fabricates an invalid
envelope to signal failure, or permits fallback or retry.

Errors must not contain prompts, model output, raw request or response bodies,
headers, API keys, refs, connection values, file paths, backend stderr, or raw
provider diagnostics. ADR-139's `capability.provider_failure.v1` is the sole
shared failure taxonomy: an adapter may translate private protocol state into
one closed code and return the exact immutable `CapabilityProviderFailure`
value. It may not pass through an HTTP status, provider code, message, body,
header, SDK object, retry delay, or free-form detail.

Provider-specific error taxonomies remain plugin-private. Arbitrary exceptions
still collapse under ADR-118. Retryability, rate-limit policy, cancellation,
recovery, automatic retry, provider fallback, and health semantics require
separate contracts.

### 8. Durable Facts Stay Metadata-Only

The adapter may return validated response content transiently to its caller,
but it does not persist prompt/output content, raw provider data, headers,
secrets, or SDK objects. Model invocation events and generic traces retain:

~~~text
payload_persisted: false
response_data_persisted: false
~~~

Terminal event selection and residual audit semantics remain host-owned under
ADR-079.

## Accepted First-Party Profiles

### OpenAI Cloud

~~~text
plugin id: ai.branespace.provider.openai
provider id: ai.branespace.provider.openai.default
provider class: cloud_api
data egress: external_provider
connection type: ai.branespace.provider.openai.connection.account
required secret: api_key
~~~

The adapter uses its own default account connection and requirement-name
secret resolution. Provider-specific account settings remain plugin-owned.
Custom endpoints do not lower `external_provider` classification or imply
local execution; a materially different locality/ownership boundary requires
a distinct provider identity and authority scope.

### Ollama Local Runtime

~~~text
plugin id: ai.branespace.provider.ollama
provider id: ai.branespace.provider.ollama.local
provider class: local_runtime
data egress: local_process
connection type: ai.branespace.provider.ollama.connection.runtime
required secrets: none
~~~

The accepted adapter calls only explicitly validated loopback HTTP roots.
Non-loopback, LAN, cloud, userinfo-bearing, or otherwise ambiguous targets are
not accepted under the `local_process` identity. Remote Ollama, Ollama Cloud,
and OpenAI-compatible endpoints require distinct provider classification and
authority rather than a permissive connection setting.

Ollama model availability and daemon management remain external to
branespace. The adapter does not pull, list, or start models.

## ADR-121 Embedding Providers And Options Amendment

The old rule registered only inference providers and prohibited the Ollama
adapter from listing models. ADR-121 permits each first-party plugin to
register a separate coherent `model.embed` provider; inference and embedding
retain independent providers, handlers, sidecars, descriptors, and grants.

~~~text
OpenAI plugin:          ai.branespace.provider.openai
embedding provider:    ai.branespace.provider.openai.embedding
class / egress:        cloud_api / external_provider
connection:            ai.branespace.provider.openai.connection.account
required secret:       api_key

Ollama plugin:          ai.branespace.provider.ollama
embedding provider:    ai.branespace.provider.ollama.embedding
class / egress:        local_runtime / local_process
connection:            ai.branespace.provider.ollama.connection.runtime
required secrets:      none
~~~

OpenAI uses its native embedding protocol, restores indexed results to input
order, and reports `provider_managed` revision identity when no immutable
model-weight revision is exposed. Ollama retains the loopback/proxy-bypass
boundary, uses its native embedding protocol, preserves original input order,
must not silently truncate input, applies no generation sampling settings, and
reports the resolved local digest and dimensions.

The 2026-09-24 long-input amendment replaces the single native batch assumption.
An embedding provider may partition every input using the selected model's
advertised context metadata and combine all chunk vectors into one normalized,
weighted representation per original input. No chunk text may be omitted.
Tokenizer access is provider-owned; conservative sizing without an exact tokenizer
must be documented and server-side truncation stays disabled. Missing or invalid
capacity metadata fails closed instead of guessing from model names. The provider
must commit the chunk recipe and capacity to its preprocessing identity so that
existing vector spaces cannot silently acquire changed semantics. Pooling preserves
coverage of input text, not passage-level retrieval or unchanged ranking quality.

Each native batch rechecks operation-scoped authority and connection identity.
One bounded invocation deadline covers all batches. Partial failure returns no
partial vector success and never retries a dispatched batch. Existing uncertain
outcomes and explicit rebuild authority remain unchanged. Chunking, normalization,
and provider-native capacity interpretation stay outside Core; the public embedding
packages and one-vector-per-input cardinality are unchanged.

Each plugin may publish `model.provider_options.v1` only for providers it owns.
OpenAI uses a bounded plugin-maintained compatible list. Ollama may use bounded
provider-native loopback inspection to classify local availability and resolve
embedding digest/dimensions. This narrowly replaces the no-list rule: Ollama
still never pulls, installs, starts, deletes, or silently substitutes a model.

Options are sanitized, non-secret, and inert. They do not invoke inference or
embedding, activate or select providers, resolve secrets, or grant authority.
The existing OpenAI `ai.branespace.provider.openai.default` and Ollama
`ai.branespace.provider.ollama.local` inference identities remain unchanged.
The amendment is required to provide real cloud/local embeddings and honest
configuration choices without creating a kernel model router or catalog.

## ADR-131 Provider-Account Catalog Amendment

The old rule deferred model catalogs and limited OpenAI discovery to a bounded
plugin-maintained list. ADR-131 admits a different optional runtime facet for
one exact active provider. The OpenAI plugin may use its configured account
connection and declared `api_key` requirement to call its provider-native
model-list operation through a dedicated operation-scoped catalog context.

OpenAI protocol translation, authentication, response limits, and sanitization
remain plugin-local. The host receives only the closed provider-independent
catalog result. An id returned by the provider is classified as
`account_available`; it is not automatically declared compatible with
`model.infer.v1`. The plugin-maintained `model.provider_options.v1` list remains
the compatibility and exact target-resolution facet used by binding.

The catalog request is content-free, transient, command-admitted, non-mutating,
non-retried, and cannot invoke a model or upload user data. Ollama and other
providers need not register the facet; their existing static or local options
behavior is unchanged.

## Consequences

Cloud and local model execution use one kernel contract without making either
provider protocol kernel policy. Adding providers means adding independent
plugins with exact identity, authority, connection, and translation behavior.
Streaming, tools, multimodal blocks, provider defaults,
automatic retries, normalized usage/cost, and remote-runtime classifications
remain separate decisions; ADR-121's bounded provider-options facet is not a
persistent/global catalog. ADR-131's account catalog is likewise transient and
does not assert compatibility from provider availability alone.

### Context budget evidence (2026-10-25)

ADR-071's owner-approved model-aware admission requires provider-owned effective
context facts and complete-request accounting, including native framing and media.
Architectural capacity does not prove an Ollama runtime allocation. Catalogs retain
available limit evidence; unknown values remain unknown. Remote token counting is
content disclosure under the exact model operation, not secretless discovery.
Provider implementations distinguish context-capacity rejection from exhausted
output and do not turn uncertain dispatch into a retry or route substitution.
