# ADR-009: Model Capabilities, Provider Adapters, Account Catalogs, and Embedding Targets

Date: 2026-12-09

## Status

Accepted

Consolidates the stewarded `model.infer` and `model.embed` capability families, measured native
context budgets, historical artifact provenance for embedding vector spaces, cloud versus loopback
provider adapter discipline, single-hop dual-subject composite inference delegation, provider
account model catalogs, and non-authorizing embedding target presets. Cross-references refer to the
consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Branespace integrates cloud model APIs, loopback local runtimes, and single-hop composite model
routers across text generation, structured extraction, multimodal tool loops, Memory (`ADR-011`),
and semantic indexing (`ADR-012`). Embedding vendor wire protocols, static model tables, or guessed
tokenizers in the kernel would couple Core to fast-moving third-party APIs, while treating model
selection or composite delegation as ambient authority would silently leak private data across
network or cloud egress boundaries.

## Decision

### 1. Stewarded `model.infer` and `model.embed` Contracts and Vector-Space Provenance

Inert contract steward `ai.branespace.core.models` (`entrypoints: {}`) owns ten closed capability
contract packages (`ADR-002`, `ADR-004`). Contract packages themselves carry no `risk_class`;
`model.embed` enforces `RiskClass.HIGH` across all registrations and invocations, whereas direct
`model.infer` registration and raw CLI invocation admit the provider's manifest-declared
`RiskClass`, and all bound host-authored `model.infer` child roles plus `ModelMeasurementSession`
enforce `RiskClass.HIGH`:

- **`model.infer` (`8` contracts):** `model.infer.v1`, `model.infer.contextual.v1` (`ADR-007`),
  `model.infer.structured.v1` (`ADR-011`, `ADR-020`), `model.infer.tools.v1`, and
  `model.infer.contextual_tools.v1` through `.v4` (`ADR-014`). `model.infer.v1` imposes no fixed
  input-block, character, instruction-byte, or `max_output_tokens` ceiling (`stop_reason` in
  `complete | max_output_tokens | provider_stopped`); capacity is governed per request by
  `ResolvedContextBudget` (§2). `model.infer.structured.v1` bounds `model.result_schema.v1` to
  `16,384` UTF-8 bytes (`depth <= 8`, `<= 256` schema nodes, `<= 64` properties/object, signed
  64-bit integers only) and responses to `<= 524,288` UTF-8 bytes (`outcome` in `complete |
  max_output_tokens | provider_stopped | refused`; non-`complete` outcomes record
  `kernel.model.invocation.failed` with zero JSON substring extraction or heuristic repair).
- **`model.embed` (`2` contracts):** Text-only `model.embed.v1` (`1..64` text blocks, `1..32,768`
  Unicode scalar values per block, `<= 8,388,608` aggregate UTF-8 bytes, `purpose` in
  `retrieval_query | retrieval_document`; response `1..64` vectors, `dimensions` `1..8,192`,
  `base64-f32le` finite float32 values with non-zero norm, `distance_metric = "cosine"`,
  `revision_kind` in `immutable | provider_managed`, `normalization` in `none | unit_l2`) and
  `model.embed.multimodal.v1` (`ADR-012`).

`model.infer` and `model.embed` are pure single-transformation leaf capabilities: neither creates
or controls `Job`, `Run`, or `Move` lifecycles (`ADR-013`), tool loops, conversation state
(`ADR-010`), or automatic retries.

For `model.embed.vector_space.v1`, providers report six semantic target fields (`revision_kind`,
`revision_id`, `dimensions`, `query_preprocessing_id`, `document_preprocessing_id`,
`normalization`; matching dimensions alone never proves semantic compatibility) while Core seals
`provider_id`, `provider_plugin_id`, `provider_artifact_digest`, `model_id`, `encoding`, and
`distance_metric`. Across artifact-only plugin updates whose six semantic fields remain unchanged,
Core may reuse an existing vector space by verifying staged runtime artifact digests against up to
`4,096` canonical `kernel.plugin.activation.succeeded` events without importing historical Python
(and plugin uninstallation preserves stored vector corpora; `ADR-006`, `ADR-011`, `ADR-012`).

### 2. Scoped Model Authority, Content-Free Provenance, and Measured Context Budgets

- **Provider and egress classes:** Model providers declare closed `provider_class`
  (`deterministic_test`, `cloud_api`, `composite_model`, `local_runtime`,
  `user_owned_remote_runtime`) and `data_egress.class` (`none`, `external_provider`, `delegated`,
  `local_process`, `local_network`, `user_owned_remote`). `cloud_api` requires `external_provider`,
  and `composite_model` maps bijectively to `delegated`. Generic `permission_grants` never suffice;
  every invocation requires a live `scoped_permission_grants` row matching
  `model.infer.authority_scope.v1`, `model.embed.authority_scope.v1`, or the governing multimodal
  or tool-enabled scope (`ADR-001`, `ADR-004`).
- **Content-free canonical events:** `kernel.model.invocation.{started,completed,failed,
  response_invalid}` (`source = "kernel.model.invocation"`) and `kernel.model.embedding.{started,
  completed,failed,response_invalid}` (`source = "kernel.model.embedding"`) persist
  `payload_persisted: false`, `response_data_persisted: false`, empty usage/trace summaries, and
  reject secret-shaped scalars or `os:/env:/dotenv:/local:` references (`ADR-005`).
- **Measured native requests and image fallback:** Provider-reported `ModelContextFacts` keep
  `input_token_limit` and `output_token_limit` distinct and take precedence (opaque multi-model
  routers without deterministic target budgets cannot claim fixed model limits);
  `ContextBudgetPolicy` overrides and module fallbacks fill **only unknown capacity** without
  falsifying provider limits. Because native request preparation (`ModelMeasurementSession` ->
  `PreparedNativeModelRequest`, `TokenCountKind` in `measured | estimated | unsupported`) may invoke
  a provider token-counting endpoint, it requires live `HIGH`-risk scoped model authority and bound
  connection validation and is never called during secretless option inspection. Dispatch consumes
  the exact measured `PreparedNativeModelRequest` once (`consume_prepared_model_request`) under
  fresh authority. Static release-wide `declare_static_model_context` declarations and bounded
  64-entry `ModelFactDiscovery` caches never cache dynamic `runtime_context_tokens`, evict on
  mismatch, and never cache permissions or request counts. When a message contains both
  non-whitespace text and images and the model definitively refuses image modality,
  `send_with_image_fallback` permits at most one re-measured text-only retry (`"[Image input
  unavailable for this model.]"`, committed upfront via `image_fallback_digest` with
  `fallback.input_tokens <= primary.input_tokens`) on the exact revalidated connection and
  `model_revision` within the remaining timeout budget.

### 3. Provider Runtime Adapters, Loopback Discipline, and Composition-Root Onboarding Seams

`branespace/kernel/`, `branespace/data_layer/`, and `branespace/bootstrap/` contain zero vendor
model plugin IDs, static model tables, tokenizers, or wire protocols; concrete adapters live in
`branespace_plugins` (`ADR-006`).

- **Cloud vs. loopback custody:** Cloud adapters (`cloud_api` / `external_provider`) bind
  `<plugin_id>.connection.account` with vault-backed `SecretRef`s (`ADR-005`). Local runtime
  adapters (`local_runtime` / `local_process`) bind `<plugin_id>.connection.runtime`, enforce
  loopback-only endpoints (`127.0.0.1`, `localhost`, `::1`) with proxy bypass and redirect/userinfo
  rejection so `local_process` grants never reach LAN/WAN hosts, and never fall back to anonymous
  requests when an optional configured credential fails.
- **Lossless embedding chunking and reasoning effort:** Adapters return structured
  `CapabilityProviderFailure` codes (`ADR-002`) without automatic retry or provider substitution.
  Long-input embedding adapters size chunks strictly from advertised model context metadata with
  server-side truncation disabled, zero omitted text, chunk recipes committed to
  `preprocessing_id`, per-batch live authority rechecks, and zero retry of dispatched batches.
  `ReasoningEffort` uses the closed 8-value enum `default | none | minimal | low | medium | high |
  xhigh | max`, where Profile overrides (`scope_type = "agent.run.profile"`, `key =
  "reasoning_effort"`) supersede connection settings and `default` sends no vendor override.
- **Model provider selection:** The host policy (`ADR-018`) owns onboarding keys, roles, tiers and
  preferences. An official Registry review can change only the exact release identity.
  Each key identifies one `connection_type_id`, and each supported role binds an explicit
  `provider_id`. Core rejects duplicate keys and ambiguous role bindings, verifies
  `connection_type_id` and capability declarations against the verified manifest, and before use
  matches the exact `provider_id`, owning `plugin_id`, and role against the active runtime
  registration (`model.infer` for inference; independently `model.embed` for embedding, allowing an
  inference-only provider to pair with a different embedding provider). Connection aliases, naming
  conventions, and advertised connection roles never establish a model binding. Core and the Web
  Shell consume the same projected choices, using verified inert metadata for connection settings
  and credential requirements while preserving public keys, saved labels, preset identities, and
  explicit defaults across upgrades. First-use preferences apply only to roles with no saved
  selection. Existing choices resolve by role, stable `provider_key`, `provider_id`, and
  `plugin_id`, retaining the saved model on an exact match and showing missing or ambiguous
  selections as unavailable—blocking catalog lookup, connection preparation, setup, and apply for
  that role until the user deliberately chooses a replacement. Refresh rechecks availability and
  reopening discards stale automatic suggestions while preserving deliberate, still-valid
  multi-provider choices within the current visit; suggestions alone never authorize external
  requests, and the current default account remains governed by §5.
- **Local model guidance:** During secretless discovery a local adapter may supply optional,
  bounded sizing and declared capability advice for the current model revision on request.
  Use existing runtime metadata and local resource estimates. Keep raw machine details local. A loopback
  endpoint alone cannot prove where inference runs. Distinguish observed allocations, estimates
  and missing facts. Model size cannot certify tool reliability. Offer advice only within the
  selected connection and role. A suggestion may fill a fresh draft but never changes a saved,
  reviewed or deliberate choice. Do not benchmark, load or download a model during discovery.
  Keep this transient information outside model context limits, binding identity, execution
  authority and eligibility checks. Older callers retain the original option representation.
- **Optional local setup:** The job-backed 15-minute `onboarding.ollama.{inspect,setup}` bridge and
  its status fields (`ollama_cli_available`, `ollama_download_url`) remain a separate host
  integration (`ollama.runtime.inspect.v1` at `LOW` risk; `ollama.runtime.setup.v1` at `HIGH` risk,
  rejecting `:cloud` tags, admitting only the newest unexpired review, committing `RUNNING` before
  provider entry, and requiring `acknowledge_interrupted = true` after an interrupted run). Setup
  confers no provider eligibility, activation, or permission.

### 4. Single-Hop Dual-Subject Composite `model.infer` Delegation

Composite inference supports exclusively `model.infer.composite.single_hop.v1` over roles
`model.infer.primary_provider` and `model.infer.downstream_provider`:

- **Host-selected downstream and dual-subject grants:** Caller-supplied downstream requirement
  declarations are rejected; the host explicitly binds a downstream `provider_id` distinct from the
  primary provider. **Both** the original caller and the composite delegator plugin must
  independently hold active `model.infer.authority_scope.v1` grants for the exact downstream
  provider, `selected_model_id`, and downstream egress class, in addition to the caller's grant for
  the composite provider (`composite_model` / `delegated`). Zero-call completion, second-call
  attempts (`call_count != 1` poisons the handle), `selected_model_id` switching, parent success
  after child failure, and multi-hop chaining all fail closed.
- **Atomic 3-event causal provenance:** Before child dispatch, Core commits content-free
  `kernel.model.inference.delegation.intent_recorded` (`source =
  "kernel.model.inference.delegation"`). Child execution records
  `kernel.capability.invocation.traced`, and parent settlement atomically commits the parent
  terminal event plus 3-participant `EVENT` relation
  `core.model_invocation.delegated_model_inference` (`parent_model_invocation_event`,
  `child_model_inference_trace_event`, `delegation_intent_event` in strict ascending sequence).
  Provenance failure aborts parent success; unconfirmed commit settlement returns `outcome_unknown`
  without retry.

### 5. Secretless Options vs. Account Catalogs and Non-Authorizing Embedding Presets

- **Two discovery contexts:** `ModelProviderOptionsContext` (`model.provider_options.v1`, `<= 256`
  options) is strictly secretless (`require_bound_connection_settings()` only, zero vault access).
  `ProviderAccountCatalogContext` (`model.provider_account_catalog.query.v1`, request `<= 1,024`
  bytes, `max_models` `1..256`, `10s` timeout, `<= 4 MiB` upstream payload, zero retries) accesses
  only the provider's active default connection secrets synchronously, sets `Cache-Control:
  no-store`, persists zero database or event rows, classifies entries deterministically as
  `recommended | adapter_supported | account_available` (account visibility never confers invocation
  authority or unverified adapter bindability), and scans payloads against all revealed
  secrets—collapsing any match to a generic HTTP `503` unavailability error.
- **Embedding target presets:** Event-backed tables `model_embedding_target_presets` and
  `model_embedding_target_preset_default` (`source = "kernel.model.embedding_target_presets"`,
  events `kernel.model.embedding_target_preset.{created,replaced,deleted,default_set,
  default_cleared}`) store CAS-revisioned (`expected_revision`), soft-deleted operator selection
  templates (`^embed_preset_[0-9a-f]{32}$`, storing zero secrets, vectors, or implicit defaults).
  Presets grant zero `model.embed` authority and trigger no revectorization; deleting the active
  default atomically appends `default_cleared`; HTTP preset mutation routes reject `Idempotency-Key`
  (`422`) in favor of CAS refetch on `503`; and tri-state availability (`available | unavailable |
  indeterminate`) uses secretless option inspection only.

### 6. Digest Canonicalizers, Surface Origins, and `0.1.0` Governance Scope

- **Four digest variants:** Contract packages and `model.embed.vector_space.v1` (`sha256:` prefix)
  plus `PreparedNativeModelRequest` / `ModelMeasurementSession` digests (unprefixed 64-hex) use
  `branespace.canonical_json.v1` (`ADR-002`); scoped model authority grants and bindings use
  `scoped_authority_scope_digest` (sorted ASCII `json.dumps` with `sha256:`; `ADR-004`);
  `ResolvedContextBudget.commitment` and `ModelContextFacts.revision` use unprefixed 64-hex SHA-256
  over sorted ASCII `json.dumps`; and invocation-event `operation_scope_digest` hashes
  insertion-ordered ASCII `json.dumps` (`sha256:`).
- **Surface origins and `0.1.0` multi-tenant scope:** Although `kernel.capability_invocations.invoke`
  admits `(local.cli, local.http)` for generic capabilities, `local.http` preflight and invocation
  explicitly block `model.infer`, keeping direct generic `model.infer`, direct
  `kernel.model_embedding.invoke`, and raw model authority grant/revoke commands `local.cli`-only.
  Provider options, account catalogs, and embedding target presets admit both `local.cli` and
  `local.http`, while bound host-authored child invocations propagate their admitted parent origin
  (`local.cli`, `local.http`, `managed.http`, `remote.channel`, or internal relevance origins). In
  `0.1.0`, connections, secrets, scoped model grants, and embedding target presets are
  instance-global without `PrincipalScope` columns; per-tenant model credentials, grants, and quotas
  remain future managed-deployment seams.

## Consequences

Model inference, embeddings, context budgeting, and single-hop composite routing operate behind
vendor-neutral contracts with live egress revalidation, secret-scanned catalogs, and lossless
provenance while keeping `0.1.0` instance-global model governance boundaries explicit.
