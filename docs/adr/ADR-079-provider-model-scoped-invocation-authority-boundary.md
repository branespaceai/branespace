# ADR-079: Provider Model Scoped Invocation Authority Boundary

Date: 2026-07-03

## Status

Accepted

Amended by ADR-121 on 2026-07-17 to add exact vector-space-scoped
`model.embed` authority and separate metadata-only embedding facts without
widening `model.infer` authority or facts.

## Context

A generic permission keyed only by caller, capability, and risk is too broad
for model inference. One grant must not silently authorize every present or
future provider, model, egress boundary, and connection type.

A generic terminal capability trace is also insufficient. Model inference may
send data outside the local node, incur cost, and leave an external side effect
even if the process fails before recording a terminal result. The ledger needs
a model-specific intent fact before provider execution and a model-specific
terminal fact afterward, without becoming a prompt or output store.

## Decision

Every active runtime `model.infer` provider declares exactly one canonical
authority descriptor for its provider identity. Every invocation derives an
exact `model.infer.authority_scope.v1` scope from that descriptor and the
selected model, then requires the matching durable scoped permission grant.
There is no unscoped runtime-provider exception.

After bounded generic syntax admission, the host resolves the route and admits
exact provider/model authority before capability-specific typed request
validation. A denied caller therefore receives the bounded authority result,
not a model-contract validation oracle. After typed validation succeeds, the
host appends a metadata-only model invocation started event before calling the
provider. It appends one metadata-only terminal event after provider execution
or response validation. Generic capability traces remain a separate event
family.

## Exact Authority

### 1. Provider Authority Descriptors Are Mandatory

Each loaded runtime provider for `model.infer`, including deterministic test,
local, cloud, user-owned remote, and composite providers, must contribute one
`ModelInferenceProviderAuthorityDescriptor` matching its active provider
identity:

~~~text
provider_id
provider_plugin_id
provider_class
data_egress_class
connection_type_id
~~~

Missing, duplicate, mismatched, or unsupported descriptors invalidate the
runtime contribution. Provider metadata facets and ADR-118 sidecars are
inspectable identity or compatibility facts; neither is authority.

### 2. The Scope Is Closed And Exact

The accepted authority scope is:

~~~text
schema id: model.infer.authority_scope.v1

schema_version: 1
provider:
  provider_id
  provider_plugin_id
  provider_class
model:
  model_id
data_egress:
  class
connection:
  connection_type_id | null
~~~

Unknown fields and unsupported enum values are invalid. The accepted provider
classes are:

~~~text
deterministic_test
cloud_api
local_runtime
user_owned_remote_runtime
composite_model
~~~

The accepted data-egress classes are:

~~~text
none
external_provider
local_process
local_network
user_owned_remote
delegated
~~~

`cloud_api` requires `external_provider`.
`composite_model` requires `delegated`, and `delegated` is invalid for
every other provider class. Provider configuration, including a custom base
URL, must not lower the conservative classification.

### 3. Grant Matching Uses The Canonical Digest

The durable scoped grant key is:

~~~text
caller_plugin_id
capability_name: model.infer
risk_class
authority_scope_schema_id: model.infer.authority_scope.v1
authority_scope_digest
~~~

Matching is exact equality. There are no wildcards, model families, provider
families, role aliases, budget predicates, or policy expressions in v1.

The scoped grant is the permission grant. A second generic high-risk grant is
not required. Conversely, an unscoped `model.infer` grant never authorizes an
active runtime provider.

### 4. Model Identity Is Exact

The invocation model id is the non-empty
`payload.model.requested_model_id` from the validated v1 request. It must
equal the selected model id used to derive authority. Omission or mismatch
fails before provider execution.

Provider defaults, model defaults, model catalogs, and private model aliases do
not participate in authority.

### 5. Connections Are Provenance, Not Permission

`connection_type_id` records the provider connection contract relevant to
the invocation. It does not select a concrete connection, grant access to a
secret ref, or prove that a usable default exists. Connection setup and
operation-scoped secret resolution remain governed by ADR-074.

An authority grant may therefore exist before connection onboarding. Runtime
use still fails if the provider cannot resolve its own usable connection.

### 6. Composite Egress Requires Dual-Subject Authority

For a `composite_model` / `delegated` invocation, the original caller needs
the exact primary composite scope and the exact bound downstream
provider/model/egress/connection scope before the primary handler executes.
The delegator plugin independently needs that exact downstream scope before
the child handler executes.

Either missing grant fails before the corresponding provider call. The child
model id must match the host-bound exact selection. Local primary execution
cannot launder downstream external egress. ADR-115 supplies the remaining
single-hop cardinality and provenance rules.

### 7. Trusted Authority Mutation Derives Scope

Trusted local model-authority grant and revoke operations require an explicit
active caller plugin, provider id, and model id. The caller must declare
`model.infer`; the selected provider must be active.

Risk, provider plugin id, provider class, egress class, and connection type are
derived from active runtime contracts. The operation accepts neither raw scope
JSON nor a caller-supplied digest or classification. It persists only the
ordinary scoped-permission lifecycle facts and does not execute a provider,
resolve a secret, or mutate a connection.

## Durable Invocation Facts

### 8. Event Family

Model invocation facts use source:

~~~text
kernel.model.invocation
~~~

The accepted event types are:

~~~text
kernel.model.invocation.started
kernel.model.invocation.completed
kernel.model.invocation.failed
kernel.model.invocation.response_invalid
~~~

The model invocation id is the capability invocation id. No parallel model
identifier is introduced.

### 9. Started Records Durable Intent

The closed started payload records:

~~~text
schema_version
invocation_id
command_name
command_origin
caller_plugin_id
capability_name
selected_provider_id
selected_provider_plugin_id
selected_model_id
request_schema_id
response_schema_id
provider_class
data_egress_class
connection_type_id
authority_scope_schema_id
authority_scope_digest
payload_persisted: false
response_data_persisted: false
~~~

It is appended only after command admission, v1 request validation, provider
routing, exact authority admission, and invocation-id allocation. It is
appended before provider execution, including operation-scoped connection or
secret use inside the handler.

If the started event cannot be appended, the provider is not called and the
operation returns a fixed sanitized record-failure result.

### 10. One Terminal Fact Follows The Attempt

Terminal payloads repeat provider, model, schema, connection, and authority
identity and add:

~~~text
terminal_state
terminal_reason
provider_error_type
provider_error_reason
response_error
usage_summary: {}
provider_trace_summary: {}
payload_persisted: false
response_data_persisted: false
~~~

The terminal mapping is:

~~~text
validated model response       -> completed
provider execution failure     -> failed
generic or model response invalidity -> response_invalid
~~~

Terminal reasons and errors are bounded sanitized codes. The v1 summaries are
empty closed objects; provider-specific usage, request ids, pricing, safety
annotations, and diagnostics are not accepted durable metadata.

### 11. Invocation Facts Never Persist Content Or Secrets

Started, terminal, and generic trace events must not contain prompt text,
input or output blocks, raw provider requests or responses, headers, provider
SDK objects, secret refs, secret values, credential paths, file contents, or
personal contact/payment data.

The durable flags remain exactly:

~~~text
payload_persisted: false
response_data_persisted: false
~~~

Conversation, message, memory, and artifact plugins own any separately
authorized content persistence.

### 12. Generic Trace Remains Separate

`kernel.capability.invocation.traced` remains the generic capability audit
and shares the invocation id. It does not replace model-started or
model-terminal facts, and model events do not replace the generic trace.

### 13. Failure And Strict-Child Semantics Are Honest

A process crash after started and before terminal legitimately leaves an
incomplete invocation. Ordinary standalone model inference does not invent a
terminal state, retry the provider, or claim crash-safe exactly-once
execution. If terminal append fails after a provider side effect, the returned
provider result and generic trace remain best-effort; the missing terminal is
residual local audit risk.

Accepted composite and agent paths may require stronger closure. In
particular, ADR-116 requires a bound agent child to have exactly one canonical
started event, terminal event, and capability trace for the captured child id.
Missing, duplicate, malformed, contradictory, or commit-uncertain child facts
prevent agent success. This strict child rule does not silently change
ordinary standalone semantics.

## ADR-121 Embedding Authority And Facts Amendment

The old rule applied exact model authority and `kernel.model.invocation.*`
facts only to `model.infer`. ADR-121 adds a sibling boundary. Every active
`model.embed` provider contributes one
`ModelEmbeddingProviderAuthorityDescriptor`; every embedding requires an exact
`model.embed.authority_scope.v1` binding the exact provider/plugin/class,
model, `model.embed.vector_space.v1` digest, egress class, and connection-type
provenance.

The canonical vector-space digest covers the exact active provider artifact,
provider/model, strongest honest revision or digest, dimensions,
query/document preprocessing identities, encoding, normalization, and distance
semantics. Trusted grant/revoke operations derive it from the active runtime
and exact target resolution; they accept no raw scope, digest, dimensions,
revision, classification, or caller override.

The scoped grant key uses capability `model.embed`. Neither a `model.infer`
grant nor an unscoped or differently fingerprinted embedding grant matches it.
Existing provider/egress classes and connection provenance retain their
meanings.

Embedding facts use source `kernel.model.embedding` and exact event types:

~~~text
kernel.model.embedding.started
kernel.model.embedding.completed
kernel.model.embedding.failed
kernel.model.embedding.response_invalid
~~~

The exact vector-space identity is part of the authority key, so ADR-121's
typed, provider-owned, content-free model target query may run after exact
provider/runtime/contract selection but before authority matching and the
started fact. It receives at most the bounded model selector plus the validated
immutable non-secret settings of the exact provider-owned connection when the
query requests them. Static target/options queries require no connection. The
query may perform bounded provider metadata inspection, but it is not model
invocation, receives no embedding input, cannot resolve secrets, and grants no
authority.

Started is appended after authority and request validation but before creation
of the secret-capable `ProviderInvocationContext`, secret resolution, semantic
input disclosure, or inference/embedding provider effects. After started, the
host freshly revalidates the exact target, binding, and grant before provider
execution. Started and terminal facts contain only command, caller, provider,
model, contract, connection, classification, scope, and vector-space
identities, with `payload_persisted: false` and
`response_data_persisted: false`. They never contain text, vectors, provider
bodies, headers, secrets, scores, or content hashes. Generic capability traces
remain separate, and a crash may leave an honest incomplete attempt; no
exactly-once provider cost is claimed.

For nested Memory work, the outer operation authorizes the sealed downstream
flow and the Memory plugin independently needs the matching child grant.
Ordinary embedding authority does not authorize corpus-wide external
revectorization. The reason for the separate scope and facts is that inference
authority cannot cover a different disclosure, cost, output type, or
mathematical space.

## Consequences

Authority is understandable and narrow: one caller, one provider, one exact
model, one conservative egress classification, and one connection-type
provenance scope. External model intent is durable before the side effect, but
prompts and outputs remain outside the audit facts. Wildcard authority,
budgets, default routing, retries, streaming, cancellation, recovery, and
normalized usage require separate decisions.
