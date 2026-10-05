# ADR-004: Plugin Communication Is Kernel-Mediated

Date: 2026-06-08

## Status

Accepted

Amended by ADR-170 on 2026-09-25 for a locally paired remote channel route and
host-owned, route-bound single-use approval presenter. Existing grants remain
conjunctive; remote access and outbound disclosure require separate local
authorization. Local CLI and Web authority are not inherited or impersonated.

Amended by ADR-169 on 2026-09-25 for the local notification inbox and bounded,
host-attributed app-lifecycle notification publisher. No model, Memory,
construction, generic invocation, or ambient background publishing is admitted.

Amended by ADR-168 on 2026-09-21 for optional Core-native statistics through
a revocable, host-attributed invocation context. Providers receive no ledger,
metric-definition registry writer, database or additional effect authority.

Amended by ADR-167 on 2026-09-17 for the kernel-owned operational-failure
lifecycle and inert capability-mediated recovery references. Existing operation
owners retain repair and settlement; no new public facade or generic invoker
is admitted.

Amended by ADR-166 on 2026-09-10 for shared contextual feedback facts and
provider-owned interpretation through the feedback contract leaf.

Amended by ADR-165 on 2026-09-09 for plugin-declared skill resources and the
optional Run-bound skill-reading context. It adds no effect authority or generic
provider invoker; existing public execution packages retain their bytes.

Amended in place on 2026-07-28: the initial four exact versioned
`branespace.plugin_api` leaves established the only approved Core import
surface for external production plugin artifacts.

Amended by ADR-124 on 2026-08-14 to admit one kernel-mediated,
operation-scoped construction flow over immutable candidate generations before
an exact sink. The host seals source support, participants, order, authority,
failure, the mandatory gate, and the sink; this creates no ambient
interception, direct plugin coupling, shared mutation, or durable truth.

Amended by ADR-139 on 2026-08-24 to add one fifth exact versioned plugin-author
leaf for the closed immutable `capability.provider_failure.v1` alternate
provider outcome. It exposes neither a generic result channel nor arbitrary
exception, diagnostic, registry, service, or authority access.

Amended by ADR-136 on 2026-08-23, with facade alignment recorded on
2026-08-25, to add one sixth exact versioned plugin-author leaf for the
contextual model-inference contract. It exposes only exact contract objects
and bounds, with no artifact access or materialization, egress authority,
routing, registry, generic invocation, or broader SDK surface.

Amended by ADR-148 on 2026-08-29 to add exactly two versioned plugin-author
leaves for the closed `image.generate.v1` and `web.search.v1` contracts. They
expose exact contract objects, bounds, and scope values only; no generic tool,
provider protocol, registry, invoker, service locator, or ambient authority is
admitted.

ADR-148's 2026-08-29 in-place correction preserves the image v1 leaf and adds
one exact `image_generate_v2` leaf for the additive chunked image contract.
The Web-search leaf remains v1; no existing facade identity is mutated.

Amended by ADR-150 on 2026-08-29 to make the abstract durable-facts rule
concrete for one closed plugin-authored domain-record family. The host alone
validates the activated inert schema, creates stable and version branes,
relates exact content objects, appends declaration-selected lifecycle facts,
and maintains the rebuildable current projection. Plugin code receives no raw
writer, store, database, service locator, route, or mutation handler.

Amended by ADR-154 on 2026-08-31 to add exactly two versioned plugin-author
leaves for the closed remote-authoritative domain-record contract and its
narrow operation-scoped provider context. They expose exact typed values and
one exact bound-connection resolver only; no generic database, SQL, event,
brane, projection, secret, capability-invocation, or synchronization surface is
admitted.

Amended by ADR-155 on 2026-08-31 to add exactly two versioned plugin-author
leaves for the query-scoped message and generic domain-record semantic-ranking
v2 contracts. They expose closed contract values, bounds, digests, and
validators only; no storage reader, provider registry, cursor store, snapshot
custodian, capability invoker, or authority surface is admitted.

Amended by ADR-156 on 2026-09-04 to add one exact versioned plugin-author leaf
for the provider-neutral relevance-query contract. It exposes only closed
contract identities, values, bounds, and validators; no index, canonical-data
reader, provider selector, connection, secret, or ambient authority is admitted.

Amended by ADR-157 on 2026-09-04 to add one exact versioned plugin-author leaf
for the additive multimodal embedding contract. It exposes only closed
contract identities, values, bounds, and validators; no materializer, content
reader, model selector, index, or ambient authority is admitted.

Amended by ADR-158 on 2026-09-04 to add one exact versioned plugin-author leaf
for the plugin-local domain-record contract. It exposes only closed identities,
values, bounds, and validators; runtime database contexts remain unavailable
and no storage, connection, network, or authority surface is admitted.

Amended by ADR-159 on 2026-09-06: the absolute generic-invoker exclusion gains only the finite saved-Profile broker and eight closed versioned plugin API leaves; plugins still communicate through exact kernel contracts, never private services.

Amended by ADR-160 on 2026-09-06: only two closed OAuth plugin API leaves expose exact metadata-only effect packages and operation-affine private context/transport/result-sink protocols; activated fixed first-party handlers own wire behavior, with no private coordinator imports.

Amended by ADR-172 on 2026-10-04 for plugin-owned calendar calculation,
canonical scheduled occurrence admission and its explicit, finite deferred
local presentation authority. Only ADR-172's named scheduling boundary changes;
ordinary execution, browser authority and per-effect permissions remain exact.

## Context

branespace must allow plugins to complement, substitute, and compose with one
another without turning the product into a graph of private integrations.
Direct plugin coupling would create hidden authority, dependency cycles,
load-order behavior, fragile feature owners, and shared state that the kernel
cannot validate or audit.

## Decision

All inter-plugin composition crosses the **Interaction Membrane**:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

The membrane consists of versioned and inspectable events, branes, relations,
capabilities, projections, policies, and streams. Settings schemas, contract
packages, compatibility references, and runtime contract sidecars may describe
these contracts, but such data is inert by itself: it creates no activation,
binding, routing, authority, invocation, or runtime-conformance proof.

Plugins must not communicate through:

- direct imports or calls into another plugin's runtime;
- hidden globals, shared mutable implementation state, or private service
  locators;
- direct reads or writes of another plugin's tables or private storage;
- provider-specific request fields or private routing knowledge when a stable
  capability contract is sufficient; or
- load-order overrides, monkey-patching, or unscoped supersession.

No user-facing feature has a privileged implementation owner. Plugins own
contract declarations, runtime contributions, projections, and facts. Features
emerge by composing those contributions over branes. A contract owner is a
schema steward responsible for compatibility and provenance, not the exclusive
provider, renderer, or consumer of that contract.

## Composition Rules

The membrane admits these forms of composition:

- **Declarations:** source manifests may declare only contract families that
  the closed manifest vocabulary and parser currently admit. A future
  namespaced family requires an accepted owner, schema or compatibility
  definition, provenance, risk metadata where effects are involved, and an
  explicit parser evolution. There is no generic `extension_contracts` escape
  hatch. Every declaration remains inert until the accepted lifecycle and
  runtime paths admit it.
- **Durable facts:** plugins may append validated events and create or relate
  branes through host services. Contributions are additive and monotonic by
  default. Destructive or irreversible behavior requires explicit policy,
  coordination, and audit.
- **Capabilities:** a caller requests a typed semantic effect. Multiple
  compatible providers may coexist. Explicit routing or binding policy selects
  a provider; caller code does not import or privately select one. Effective
  risk comes from the admitted provider contract, never caller input.
- **Projections:** plugins may publish replaceable views over canonical truth.
  A projection is never canonical merely because a shell renders it.
- **Streams:** transient token, media, or telemetry flow may use a mediated
  stream contract, but a stream must not become hidden durable truth.
- **Scoped selection or supersession:** policy may select or supersede a
  contribution for an explicit subject and scope. The decision must be visible,
  attributable, and auditable, and must not delete the superseded fact.

Runtime reactions must carry enough provenance and causality for audit,
idempotency, replay safety, budget enforcement, and loop prevention. A plugin
that performs meaningful long-running work must represent it through durable
events or jobs, runs, and moves rather than hidden process state.

Composite and agentic plugins follow the same rule. An engine may choose a
dynamic number and order of actions, agents, models, memory operations, tools,
or computer resources within host policy and budget. Each independent role is
bound through a finite, typed, operation-scoped contract; engine-local abstract
classes, registries, and algorithms remain plugin implementation details. A
composite plugin receives neither a generic capability invoker nor ambient
knowledge of concrete downstream providers.

## In-Place Amendment — 2026-07-28: Versioned Plugin-Author Imports

**Old rule:** ADR-004 required contract-mediated composition but did not name a
supported Python import surface through which an external production plugin
artifact could use the exact Core-owned objects that implement an admitted
contract. Private `branespace.kernel.*` paths therefore remained physical
implementation details rather than approved plugin dependencies.

**New rule:** Core's plugin-author import surface is closed to the following
versioned `branespace.plugin_api` leaves. A named but not-yet-implemented leaf
is unavailable; architecture admission never fabricates importability:

| Versioned leaf | Closed exports |
| --- | --- |
| `branespace.plugin_api.contracts.models.infer_v1` | `MODEL_INFER_CAPABILITY_NAME`, `MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_INFER_CONTRACT_ID`, `MODEL_INFER_CONTRACT_DIGEST`, `MODEL_INFER_REQUEST_SCHEMA_ID`, `MODEL_INFER_RESPONSE_SCHEMA_ID`, `ModelInferenceContractValidationError`, `ModelInferenceRequest`, `ModelInferenceResponse`, `selected_model_id` |
| `branespace.plugin_api.contracts.models.infer_contextual_v1` | `MODEL_INFER_CAPABILITY_NAME`, `MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_INFER_CONTEXTUAL_CONTRACT_ID`, `MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST`, `MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID`, `MODEL_INFER_RESPONSE_SCHEMA_ID`, `ContextualModelInferenceContractValidationError`, `ContextualModelInferenceRequest`, `ModelInferenceResponse`, `MAX_CONTEXTUAL_ARTIFACTS`, `MAX_CONTEXTUAL_ARTIFACT_BYTES`, `MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES` |
| `branespace.plugin_api.contracts.models.embed_v1` | `MODEL_EMBED_CAPABILITY_NAME`, `MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_EMBED_CONTRACT_ID`, `MODEL_EMBED_CONTRACT_DIGEST`, `ModelEmbeddingContractValidationError`, `ModelEmbeddingRequest`, `ModelEmbeddingResponse`, `ModelEmbeddingVectorSpace`, `validate_model_embed_response_for_vector_space` |
| `branespace.plugin_api.contracts.models.embed_multimodal_v1` | Canonical `model.embed.multimodal.v1` capability, contract, semantic-profile, request, response, vector-space, binding, and authority-scope identities; closed request, response, vector-space, validation-error, literal-bound, and request/response/vector-space validator objects |
| `branespace.plugin_api.contracts.computer.trusted_host_v1` | `COMPUTER_EXECUTE_CAPABILITY_NAME`, `COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID`, `COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID`, `COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST`, `COMPUTER_EXECUTE_REQUIRED_RISK_CLASS`, `COMPUTER_EXECUTE_MAX_STREAM_BYTES`, `COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION`, `ComputerExecutionRequest`, `ComputerExecutionResponse`, `COMPUTER_EXECUTION_LIMITS_SCHEMA_ID`, `COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID`, `ComputerExecutionLimits`, `ComputerResourceAffordances`, `ComputerResourceDescriptorDeclaration`, `ComputerResourceShellProfile` |
| `branespace.plugin_api.runtime.computer.execution_v1` | `ComputerExecutionProviderContext` |
| `branespace.plugin_api.runtime.provider_failure_v1` | `CapabilityProviderFailure`, `CapabilityProviderFailureCode` |
| `branespace.plugin_api.contracts.tools.image_generate_v1` | `IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID`, `IMAGE_GENERATE_CAPABILITY_NAME`, `IMAGE_GENERATE_CONTRACT_DIGEST`, `IMAGE_GENERATE_CONTRACT_ID`, `IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID`, `IMAGE_GENERATE_MAX_BASE64_CHARACTERS`, `IMAGE_GENERATE_MAX_CONTENT_BYTES`, `IMAGE_GENERATE_MEDIA_TYPES`, `IMAGE_GENERATE_REQUEST_SCHEMA_ID`, `IMAGE_GENERATE_REQUIRED_RISK_CLASS`, `IMAGE_GENERATE_RESPONSE_SCHEMA_ID`, `IMAGE_GENERATE_SEMANTIC_PROFILE_ID`, `ImageGenerationContractValidationError`, `ImageGenerationRequest`, `ImageGenerationResponse`, `validate_image_generate_request_payload`, `validate_image_generate_response_for_request`, `validate_image_generate_response_payload` |
| `branespace.plugin_api.contracts.tools.image_generate_v2` | `IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID`, `IMAGE_GENERATE_CAPABILITY_NAME`, `IMAGE_GENERATE_CONTRACT_DIGEST`, `IMAGE_GENERATE_CONTRACT_ID`, `IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID`, `IMAGE_GENERATE_MAX_BASE64_CHUNK_CHARACTERS`, `IMAGE_GENERATE_MAX_CONTENT_BYTES`, `IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES`, `IMAGE_GENERATE_MAX_CONTENT_CHUNKS`, `IMAGE_GENERATE_MEDIA_TYPES`, `IMAGE_GENERATE_REQUEST_SCHEMA_ID`, `IMAGE_GENERATE_REQUIRED_RISK_CLASS`, `IMAGE_GENERATE_RESPONSE_SCHEMA_ID`, `IMAGE_GENERATE_SEMANTIC_PROFILE_ID`, `ImageGenerationContractValidationError`, `ImageGenerationRequest`, `ImageGenerationResponse`, `validate_image_generate_request_payload`, `validate_image_generate_response_for_request`, `validate_image_generate_response_payload` |
| `branespace.plugin_api.contracts.tools.web_search_v1` | `WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID`, `WEB_SEARCH_CAPABILITY_NAME`, `WEB_SEARCH_CONTRACT_DIGEST`, `WEB_SEARCH_CONTRACT_ID`, `WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID`, `WEB_SEARCH_MAX_ANSWER_CHARACTERS`, `WEB_SEARCH_MAX_ANSWER_UTF8_BYTES`, `WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS`, `WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES`, `WEB_SEARCH_MAX_SOURCE_URL_BYTES`, `WEB_SEARCH_MAX_SOURCES`, `WEB_SEARCH_REQUEST_SCHEMA_ID`, `WEB_SEARCH_REQUIRED_RISK_CLASS`, `WEB_SEARCH_RESPONSE_SCHEMA_ID`, `WEB_SEARCH_SEMANTIC_PROFILE_ID`, `WebSearchContractValidationError`, `WebSearchRequest`, `WebSearchResponse`, `normalize_web_search_source_url`, `validate_web_search_request_payload`, `validate_web_search_response_for_request`, `validate_web_search_response_payload` |
| `branespace.plugin_api.contracts.spatial.semantic_neighborhood_rank_v2` | `MAX_SPATIAL_V2_CANDIDATE_ITEMS`, `MAX_SPATIAL_V2_CANDIDATE_SESSIONS`, `MAX_SPATIAL_V2_CANDIDATE_TEXT_BYTES`, `MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES`, `MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS`, `MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES`, `MAX_SPATIAL_V2_PROVIDER_SNAPSHOT_ID_BYTES`, `MAX_SPATIAL_V2_RESULTS`, `MAX_SPATIAL_V2_SNAPSHOT_GENERATION`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID`, `SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION`, `SpatialSemanticNeighborhoodRankV2ContractValidationError`, `SpatialSemanticNeighborhoodRankV2Request`, `SpatialSemanticNeighborhoodRankV2Response`, `spatial_semantic_neighborhood_focus_batch_digest`, `validate_rank_v2_request_payload`, `validate_rank_v2_response_for_request`, `validate_rank_v2_response_payload` |
| `branespace.plugin_api.contracts.spatial.semantic_record_neighborhood_rank_v2` | `MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS`, `MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES`, `MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS`, `MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES`, `MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES`, `MAX_SPATIAL_RECORD_V2_PROVIDER_SNAPSHOT_ID_BYTES`, `MAX_SPATIAL_RECORD_V2_RESULTS`, `MAX_SPATIAL_RECORD_V2_SNAPSHOT_GENERATION`, `MAX_SPATIAL_RECORD_V2_TEXT_BYTES`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID`, `SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION`, `SpatialSemanticRecordNeighborhoodRankV2ContractValidationError`, `SpatialSemanticRecordNeighborhoodRankV2Request`, `SpatialSemanticRecordNeighborhoodRankV2Response`, `spatial_semantic_record_neighborhood_focus_batch_digest`, `validate_semantic_record_rank_v2_request_payload`, `validate_semantic_record_rank_v2_response_for_request`, `validate_semantic_record_rank_v2_response_payload` |
| `branespace.plugin_api.contracts.relevance.query_v1` | Canonical `relevance.query.v1` capability, contract, request, response, authority-scope, projection, and steward identities; closed request, response, relevance-claim, evidence, route, freshness, coverage, ranking-space, validation-error, literal-bound, and request/response/currentness validator objects |
| `branespace.plugin_api.contracts.domain_records.external_authority_v1` | `DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME`, `DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID`, `DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID`, `DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST`, `DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID`, `DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID`, `DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID`, `DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS`, `DomainRecordExternalAuthorityContractValidationError`, `DomainRecordExternalAuthorityRequest`, `DomainRecordExternalAuthorityResponse`, `validate_domain_record_external_authority_request_payload`, `validate_domain_record_external_authority_response_for_request` |
| `branespace.plugin_api.runtime.domain_records.external_authority_v1` | `DomainRecordExternalAuthorityProviderContext` |
| `branespace.plugin_api.contracts.domain_records.plugin_local_authority_v1` | Canonical plugin-local domain-record capability, contract, request, response, authority-scope, risk, locality, closed bounds and validators; no database path, connection, SQL, event writer, provider selector, or ambient authority |

Every implemented named export is the exact underlying Core object, not a copy,
subclass, wrapper, or independently maintained constant. Each implemented leaf declares a
closed `__all__`; every intermediate `plugin_api` package declares an empty
`__all__` and provides no convenience re-export. Core production code outside
`branespace.plugin_api` must not import the facade or any descendant: the
dependency direction is external plugin artifact to versioned facade leaf to
canonical private Core owner. External production plugin artifacts must not
import any `branespace.kernel.*` path; the sixteen leaves above are the only
approved coordinates, and only implemented modules are usable.

This is a narrow import facade, not a broad plugin SDK. It exposes no generic
`RiskClass`, registry, loader, mounted runtime, app service, store, port,
authority object or sealer, generic invoker, service locator, or parent-package
aggregate. Import success and exact object identity prove only availability of
the approved alias. They grant no source trust, activation, compatibility,
artifact identity, semantic or runtime conformance, provider registration,
binding, routing, policy decision, permission, authority, or invocation.

ADR-139's fifth leaf is the sole closed alternate provider-outcome value. A
handler success still uses its exact capability response contract. The value
contains only one fixed enum member and creates no free-form diagnostic,
exception side channel, provider-health claim, retry right, or generic plugin
SDK. All other non-contract objects and arbitrary exceptions retain their
existing rejection or collapse semantics.

**Reason:** deployed provider artifacts need stable access to exact shared
contract identities while Core's private package topology evolves. A closed
alias-only edge surface removes their dependency on physical kernel layout
without duplicating contract objects, creating a second invocation path, or
weakening the Interaction Membrane.

## Amendment — ADR-136 Contextual Model Contract Facade (2026-08-25)

**Old rule:** the five then-current leaves did not expose ADR-136's additive
`model.infer.contextual.v1` objects. A conforming external contextual provider
would therefore have needed a private Core import or a duplicate contract
object, both of which violate this decision.

**New rule:**
`branespace.plugin_api.contracts.models.infer_contextual_v1` is the sixth and
only additional leaf. Its closed exports are the exact canonical contextual
request, unchanged response, identities, validation error, and material
bounds named in the table above. It provides no artifact reader, object-store
handle, materializer, connection, secret, egress grant, provider route,
registry, invoker, or generic plugin context. Import availability alone proves
neither provider compatibility nor authority, disclosure admission, native
encoding correctness, or successful materialization.

## Amendment — ADR-148 Explicit Native Tool Contract Facades (2026-08-29)

**Old rule:** the six then-current leaves exposed model, contextual-model,
embedding, computer, computer-context, and provider-failure objects only. A
conforming external image-generation or Web-search provider would have needed
a private Core import or duplicate contract identities.

**New rule:** the two tool-contract leaves in the table above are the seventh
and eighth exact versioned leaves. Their closed exports are aliases to the
canonical request/response values, validators, identities, literal bounds,
and authority schema-id constants. They expose no authority-scope value,
descriptor, grant sealer, provider context, connection reader, generic tool,
invoker, service locator, provider protocol, or artifact publisher.

ADR-148's additive image v2 correction makes
`branespace.plugin_api.contracts.tools.image_generate_v2` the ninth exact
leaf. The v1 leaf remains byte-exact for providers pinned to the historical
contract; the v2 leaf exposes only the chunk bounds and exact v2 objects named
in the table.

## Amendment — ADR-154 External Domain-Record Contract Facades (2026-08-31)

**Old rule:** the nine then-current leaves exposed model, embedding, computer,
provider-failure, image, and Web-search objects only. A conforming external
domain-record authority would have needed private Core imports or duplicate
contract and context objects.

**New rule:** the two domain-record leaves in the table above are the tenth and
eleventh exact versioned leaves. The contract leaf exposes only the closed
request and response values, validators, identities, risk, and scope-schema id.
The runtime leaf exposes only one exact operation-scoped context whose host-bound
connection resolution is fixed by ADR-154. Neither leaf exposes a connection
selector or id, secret ref or vault, database or SQL handle, local record store,
event or brane writer, generic provider, capability invoker, service locator,
surface, synchronization mechanism, or durable authority bearer.

## Amendment — ADR-155 Semantic Snapshot Contract Facades (2026-08-31)

**Old rule:** the eleven then-current leaves did not expose the additive v2
message- and record-ranking contracts. A conforming external semantic provider
would have needed private Core imports or duplicate contract identities.

**New rule:** the two spatial contract leaves in the table above are the
twelfth and thirteenth exact versioned leaves. They expose only closed request
and response values, validators, exact identities, batch-digest helpers, and
resource bounds. Neither exposes a focus or candidate reader, page or provider
snapshot store, public cursor, registry, provider selector, generic invocation,
authority value, durable state, or service locator.

## Amendment — ADR-156 Relevance Query Contract Facade (2026-09-04)

**Old rule:** the thirteen then-current leaves did not expose the
authority-affine relevance-query contract. A conforming external relevance
provider would have needed private Core imports or duplicate contract objects.

**New rule:** `branespace.plugin_api.contracts.relevance.query_v1` is the
fourteenth exact versioned leaf. Its closed exports are the canonical
identities, contract values, bounds, evidence and currentness values, and
validators described in the table. It exposes no facet materializer, canonical
source reader, vector store, index, provider selector, connection, secret,
policy broker, generic invoker, route authority, or service locator.

## Amendment — ADR-157 Multimodal Embedding Contract Facade (2026-09-04)

**Old rule:** the fourteen then-current leaves exposed only the text-only
embedding package. A conforming external multimodal embedding provider would
have needed private Core imports or duplicate contract objects.

**New rule:**
`branespace.plugin_api.contracts.models.embed_multimodal_v1` is the fifteenth
exact versioned leaf. Its closed exports are the canonical identities, contract
values, bounds, vector-space value, and validators described in the table. It
exposes no semantic materializer, content or object reader, decoder, provider
selector, model registry, authority sealer, connection, secret, index, database,
generic invoker, or service locator.

## Amendment — ADR-158 Plugin-Local Authority Contract Facade (2026-09-04)

**Old rule:** the fifteen then-current leaves could not expose the additive
plugin-local record contract without private imports or duplicate objects.

**New rule:** the ADR-158 contract leaf shown in the table is the sixteenth
exact leaf. It exposes no runtime context. The future plugin-local record and
relevance contexts remain eligibility gates rather than import leaves until a
later implementation amends this surface. No generic database, SQL, network,
connection, provider, or authority surface is created.

## Consequences

The kernel mediates contracts and authority without absorbing feature behavior.
Plugins remain replaceable, multiple providers and projections can coexist, and
shared history stays inspectable.

The tradeoff is explicit composition machinery: plugins must publish durable
facts or request named capabilities instead of making convenient private calls.
That cost is necessary to keep a large plugin ecosystem policy-gated and to
prevent first-party plugins from acquiring privileges unavailable to third
parties.
