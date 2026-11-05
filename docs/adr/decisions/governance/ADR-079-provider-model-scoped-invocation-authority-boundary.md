# ADR-079: Provider Model Scoped Invocation Authority Boundary

Date: 2026-07-03

## Status

Accepted

Amended by ADR-168 on 2026-09-21 for optional Core-native statistics.
Provider-reported counters are separate observations; existing model response
contracts, terminal summaries and authority semantics remain unchanged.

Amended by ADR-121 on 2026-09-15 for the independently bound
`model.infer.structured.v1` Memory child. The existing exact
`model.infer.authority_scope.v1` and grants are unchanged. Separate package and
binding admission is mandatory; a valid non-complete structured envelope yields
a failed model-native result with a closed content-free reason, not success.

Amended by ADR-121 on 2026-07-17 to add exact vector-space-scoped
`model.embed` authority and separate metadata-only embedding facts without
widening `model.infer` authority or facts.

Amended in place on 2026-08-21 to admit a dedicated trusted-Shell operation
that derives and manages only the exact leaf-model authority of one prepared
direct-Agent-Run profile, without widening generic HTTP model authority.

Amended by ADR-136 on 2026-08-23 to require exact per-turn recipient and
artifact-version confirmation in addition to the unchanged provider/model
authority before contextual material reaches provider custody.

Amended by ADR-138 on 2026-08-24 to require a second exact
`agent.run.conversation_history_egress_authority_scope.v1` grant for its two
history-bearing profiles without widening or replacing the existing exact
leaf-model grant.

Amended by ADR-139 on 2026-08-24 to carry one closed, provider-independent
failure code through metadata-only failed model facts and a derived
`provider_failure_code` projection. Exact model authority, terminal state,
content exclusion, and no-automatic-retry semantics remain unchanged.

Amended by ADR-148 on 2026-08-29 to require independent exact
`image.generate.authority_scope.v1` and `web.search.authority_scope.v1`
grants. Neither reuses model authority; each binds the exact provider, model,
egress class, and connection type and retains metadata-only Move and capability
provenance with no automatic retry after uncertain dispatch.

ADR-148's 2026-08-29 in-place correction preserves the image v1 scope for
historical bindings and requires exact `image.generate.authority_scope.v2` for
current image v2 bindings. Neither image scope substitutes for the other.

Amended by ADR-157 on 2026-09-04 to require an independent exact
`model.embed.multimodal.authority_scope.v1` grant for text-and-raster embedding.
It does not widen or substitute for text-only `model.embed` authority, relevance
query disclosure authority, inference authority, or a data connection.

Amended by ADR-159 on 2026-09-06: additive model-tools scopes, context-egress v3 and exact Agent-use/leaf scopes commit separate arguments and result disclosure; existing authority_scope.v1 and every old context/model scope remain exact.

Clarified 2026-11-05 with ADR-071/175: bound-child exact grant/runtime admission,
typed validation, prior recovery facts and started belong to one claim writer. Settlement joins the
terminal and Context-use facts. Authority after a reentrant outer callback and
the existing optional generic-trace semantics remain unchanged.

Clarified 2026-11-05 with ADR-071/175: ordinary public model preparation owns one
coherent admission read for generic permission and exact primary/downstream model
grants. Runtime loading and invalid-command rejection precede that acquisition.
Invocation owns one claim writer for fresh admission, prior recovery facts and
the existing started fact; preparation observations never authorize later effects.
Typed validation still follows exact authority. Claim cleanup precedes dispatch;
no provider callback spans the read or writer. Terminal facts retain their writer.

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

## Structured Memory Child Terminal Facts

For ADR-121's 2026-09-15 structured-retention amendment, a current exact
caller/provider/model/egress/connection grant is required independently of the
new package, sidecar and Memory/outer binding admission. The leaf permission
schema and permitted effect do not change. No grant is migrated or rewritten,
and a grant alone cannot prove structured eligibility.

A valid returned structured envelope may produce a successful generic
capability invocation. That fact proves the admitted handler envelope, not
semantic structured-result success. Only `outcome=complete` with the exact
validated JSON value produces the existing model-native `completed` fact.
Non-complete outcomes produce the existing `failed` terminal state and event:

| Structured outcome | Model terminal reason |
| --- | --- |
| max_output_tokens | model_result_max_output_tokens |
| provider_stopped | model_result_provider_stopped |
| refused | model_result_refused |

These host-derived reasons carry no response value; provider error type,
provider error reason and response error remain null. They do not fabricate a
provider exception or extend ADR-139's provider-failure code catalog. The host
returns a private fixed no-result state and never calls a semantic consumer
with incomplete output. Invalid structured envelopes or complete instances
reaching the host remain `response_invalid`. ADR-081 keeps provider-native wire
and translation rejection in the typed `provider_failed` path, including JSON
rejected before a structured envelope is returned. Both paths withhold the
semantic result. Missing or uncertain post-dispatch facts
retain their existing unknown-outcome meaning and never authorize replay.
The terminal payload shape, event identities and all old records remain
unchanged; new fixed reasons apply only to the exact structured package.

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

That rule remains exact for ordinary inference. ADR-138's two history-bearing
profiles additionally require the contract-specific
`agent.run.conversation_history_egress_authority_scope.v1` grant keyed to the
same agent-provider caller and `model.infer` capability. It seals the exact
history execution profile, agent provider, complete unchanged v1 model scope,
Agent Run binding digest, completed-conversation-text disclosure class, and
closed selection-contract digest. The two records are conjunctive: an old v1
grant cannot authorize history, and the history grant cannot authorize model
inference by itself or change v1 meaning.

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

For the ADR-116 direct local-operator profile only, the ADR-040 trusted-Shell
operation accepts the exact prepared Agentic preset selectors and expected
provider owners. Core derives the model-inference caller from the bound agent
provider plugin, prepares the same exact leaf-model scope, and rejects owner or
runtime drift. It accepts no caller, risk, provider class, egress class,
connection type, raw scope, digest, origin, or actor from the client.

For either explicit ADR-138 history profile, that same dedicated operation is
a required-set projection. Core additionally derives the exact history-egress
scope from the prepared binding and closed selection contract. Inspection
reports both records; one history-profile grant action atomically activates
both, with an active leaf as a no-op; history-profile revoke changes only the
history record. The separately reusable leaf grant retains its existing revoke
operation. Omitting the execution profile retains only the legacy model-only
derivation, so an old client cannot silently grant history disclosure.

Inspection is read-only. Grant and revoke require separate explicit user
actions, persist only the ordinary exact scoped-permission fact, and never
invoke a provider or submit an Agent Run. On uncertain mutation outcome the
client may inspect current state once, but must not retry the mutation or the
external model effect automatically. Generic HTTP model-authority mutation
remains unadmitted.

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

For a provider failure recognized under ADR-139, `terminal_state` remains
`failed`, `terminal_reason` remains `model_provider_failed`, and
`provider_error_type` remains the fixed host category. The existing
`provider_error_reason` position contains exactly one
`capability.provider_failure.v1` code. It contains no provider body, raw code,
HTTP status, header, SDK type, exception detail, retry hint, or request id.

When the same invocation also has a generic capability trace, the normalized
codes must agree. Strict Agent Run child-fact inspection rejects an unknown or
contradictory code. The legacy fixed `model_provider_failed` reason remains
readable and normalizes to `provider_failed` in a new
`provider_failure_code` projection; durable history is not rewritten.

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
billing require separate decisions. Normalized local usage follows ADR-168.
