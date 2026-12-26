# ADR-014: Unified Agent Tool Broker: Typed Tools, Remote MCP, Scoped Approvals, Native Media/Search, and Files

Date: 2026-12-15

## Status

Accepted

Consolidates the host-owned `CRITICAL` `agent.run.tool_use` coordinator, unified `v4` 37-callable
model/agent tool catalogs, typed plugin capability tools (`v1` read projections and `v2`
`execution_context` / `DomainRecordServiceV1`), `remote_mcp_strict` public-HTTPS Streamable HTTP MCP
discovery and invocation, native `image.generate.v2` and `web.search.v1` roles and compatibility
checks, two-stage `O_NOFOLLOW` local file read versus model disclosure, presenter-pinned approvals,
and three-way monotonic settlement polarity. Cross-references refer to the consolidated `ADR-001`
through `ADR-020` decision corpus.

## Context

Agents need bounded access to plugin tools, remote Model Context Protocol (MCP) servers, image
generation, live web search, and operator-selected local files (`ADR-013`, `ADR-015`, `ADR-019`).
Introducing a generic dynamic `tool.invoke` capability or trusting remote MCP tool annotations would
let an agent launder privileges, trigger SSRF or DNS-rebinding attacks, leak bearer tokens via
reflection, disclose local files to cloud models without consent, or replay half-completed external
writes after uncertain network faults.

## Decision

### 1. Host-Owned `agent.run.tool_use` Coordinator and Unified 37-Callable Catalog

- **No generic `tool.invoke`; conjunctive `CRITICAL` coordinator:** Branespace defines **zero**
  generic `tool.invoke` capability. Host-owned providerless coordinator `agent.run.tool_use`
  (`agent.run.tool_use.authority_scope.v1`, fixed `RiskClass.CRITICAL`) synthesizes per-Run leaf
  requirements (`agent.run.tool_leaf_consumer_requirement.v1`) and enforces a **conjunctive**
  `ScopedPermissionGrant` check requiring both `CRITICAL` `agent.run.tool_use` and each bound leaf
  capability's active scoped grant (`ADR-002`, `ADR-004`).
- **Finite Profile bindings and unified `.v4` catalog:** Function-tool Agent Saved Profiles
  (`agent.run.composition_preset.sequential_function_tools_trusted_host.v1`, projected in 5-engine
  `agent_run_function_tool_preset_bindings`; `ADR-013`) bind `0..32` tools (`SavedToolBindingSet`,
  assigning `tool_0001..tool_0032` when non-empty; `<= 524,288` bytes [`512 KiB`] definition set,
  `<= 32` proposals and `<= 32` calls per Run, `<= 60s` per tool call, enforcing `min(captured,
  current)` `maximum_model_rounds` [default `33`] on every model admission under
  `agent.run.policy.execution.v1`). Five active `HIGH`-risk `model.infer` packages
  (`model.infer.tools.v1`, `model.infer.contextual_tools.v1..v4` under `ai.branespace.core.models`;
  `ADR-009`) pair with five `CRITICAL` `agent.run` profiles
  (`conversation_function_tools_trusted_host.v1`,
  `conversation_contextual_function_tools_trusted_host.v1..v4` under
  `ai.branespace.core.agent_runtime`, worker facet `agent.run.worker_handler.sequential.v2`).
  Unified `.v4` (`model.infer.contextual_tools.v4`, `model.infer.response.tools.v2`) exposes up to
  **`37` definitions** (`<= 1 MiB`: `0..32` `tool_0001..tool_0032`—sharing the `32`-alias ceiling
  with ephemeral `v6` Workspace App `LiveDocumentGrant` / `AppDocumentRun` tools `app.describe` and
  `app.propose` [`len(saved_tools) + 2 <= 32`, `source = "core.agent.app_document"`; `ADR-019`]—plus
  `5` native operations `operation_0001..operation_0005` for `computer.execute`, `image.generate`,
  `web.search`, `computer.acquire_artifact`, and `skill.read`; `<= 512 KiB` operation arguments,
  `<= 3 MiB` operation results). Providers may opt into pure lexical argument normalization
  (`<= 2 MiB`, `depth <= 64`, `<= 65,536` nodes; rejecting truncated or duplicate-key JSON).
- **Closed schema and value bounds (`agent.tool.arguments_schema.v1`):** Per-tool schemas enforce
  `<= 16,384` bytes (`depth <= 8`, `<= 256` nodes, `<= 64` properties, `<= 32` enum members);
  per-call arguments and results enforce `<= 65,536` bytes (`64 KiB`, `depth <= 16`, `<= 4,096`
  nodes), `<= 2 MiB` aggregate arguments and `<= 262,144` bytes (`256 KiB`) aggregate results per
  Run, and `<= 393,216` bytes (`384 KiB`) trusted human-review rendering.

### 2. Typed Plugin Capability Tools vs. `remote_mcp_strict` Public-HTTPS MCP

1. **`typed_capability` (`static_bearer` rejected):** Admits `v1` read-only projections
   (`agent.tool.projection.v1`, `effect_floor = "read_only"`, `agent.tool.read.authority_scope.v1`,
   `authentication_class` in `{"none", "oauth_bearer"}` where `oauth_bearer` sets `data_egress_floor
   = "external_provider"`) and `v2` execution-context tools (`agent.tool.binding.v2`, strictly
   requiring `authentication_class = "none"`, `agent.tool.execution_context.v1` `<= 32 KiB`, `0..8`
   `host_services` [`<= 64` calls, `<= 65,536` B each] with monotone effect dominance `unknown >
   confirmed > no_effect`, `agent.tool.execution.authority_scope.v1`, and `risk_floor =
   max(base_risk, active_provider_risk, provider.risk_floor, host_risk_floor)`; physical-world
   actuation and regulated financial effects are ineligible). Same-plugin `DomainRecordServiceV1`
   (`domain.records.service.v1`; `ADR-008`) and secretless zero-egress `v4` view result captures
   (`<= 32 KiB`, `<= 3` views; `ADR-019`) execute through this lane, whereas `v6` `app.describe` /
   `app.propose` run on their separate `AppDocumentRun` lane (`ADR-019`, leaving document commit/save
   human-only and keeping `app_history` recipient consent sticky across close, Profile change, and
   restart).
2. **`remote_mcp` (`streamable_http` over `remote_mcp_strict` public HTTPS):** Inert steward
   `ai.branespace.core.tools` owns `HIGH`-risk `mcp.catalog.read` (`mcp.catalog.read.v1`, invoked
   under synthetic caller `ai.branespace.core.remote_tool_catalog_caller`, `<= 128` tools, `<= 16`
   pages, `<= 1 MiB`; OAuth discovery probes `MCP-Protocol-Version: "2026-07-28"`) and `CRITICAL`
   `mcp.tool.invoke` (`mcp.tool.invoke.v1`, `effect_floor = "unclassified_external"`,
   `operation_approval_class = "per_operation"`, ignoring remote risk/no-effect annotations). Custom
   sources (`agent_tool_remote_sources`, brane `agent.tool.remote_source.custom.v1`) pass Core's
   `CatalogNetworkPolicy`—normalized `https://` (`<= 2,048` ASCII chars, no
   userinfo/query/fragment/dot-segments), blocking **20 non-public IPv4/IPv6 CIDRs** (requiring
   global unicast / `2000::/3`), and **dual DNS pinning** (`BoundedSemaphore(4)`, `1..64` addresses,
   `5.0s`) before dispatch and before result release—while the registered MCP gateway plugin
   independently pins its HTTPS connection and validates exact TLS hostname (and Core's direct
   `oauth_public_strict.v1` OAuth/DCR/typed-bearer transports additionally enforce `TLS >= 1.2` and
   `no SSLKEYLOGFILE`; `ADR-005`). Core scans raw (`<= 1,048,576` B) plus normalized responses
   (`<= 6,295,552`
   B on `mcp.catalog.read`; `<= 397,312` B on `mcp.tool.invoke` and typed OAuth) for credential
   reflection: matches transition `static_bearer` `agent.tool.recipient_acceptance.static_mcp.v1` to
   `state = "invalidated"` (`rev + 1`, invalidating bound grants until fresh presenter-reviewed
   `accepted` re-acceptance with a fresh catalog grant) or quarantine `oauth_bearer` (`ADR-005`;
   `custody_closed` recovery [`ADR-003`] requires proven owner quiescence/exclusion, never timeout or
   restart, and never rewrites unknown `Job`/`Run`/`Move` history). Catalog observations expire after
   `300s` for new Run admission (`<= 60s` preflight margin; admitted Runs keep pinned definitions).
   `catalog.observed` `v2` enforces **selected-tool equivalence**
   (`agent.tool.remote_catalog_inventory.v1`, permanently quarantining that observation on any
   selected `(remote_tool_id, definition_digest)` drift, even across `A -> B -> A` revert).

### 3. Native `image.generate.v2`, `web.search.v1`, Compatibility Checks, and Two-Stage Files

- **Native media and web search (`ai.branespace.core.tools`, fixed `HIGH` risk):** Active in unified
  `.v4` and `.v5`-preset native-tool conversation profiles (`conversation_tools_trusted_host.v4` /
  `conversation_contextual_tools_trusted_host.v5`; historical `.v1..v3` and contextual `.v4` remain
  read-only):
  - **`image.generate.v2`** (`image.generate.authority_scope.v2`; historical `.v1` `768 KiB`
    read-only): `prompt` `1..32,768` chars, magic-byte-verified `PNG/JPEG/WebP` across `1..11`
    `data_base64_chunks` (`<= 768 KiB` each, joined **`1..8,388,608` bytes [`8 MiB`]**,
    `sha256:<64hex>`). Raw prompts/bytes never enter `events` or worker frames
    (`SequentialImageDraftCustody` returns metadata only), publishing atomically on turn completion
    within `<= 4` artifacts and `<= 16 MiB` shared with `ADR-013` workspace `outputs/` (`ADR-007`).
  - **`web.search.v1`** (`web.search.authority_scope.v1`): `query` `1..32,768` chars, `max_sources`
    `1..8`, returning untrusted `answer` (`<= 65,536` chars / `256 KiB`) and `1..8` normalized
    `http`/`https` `{url <= 2,048B, title <= 512 chars}` sources (zero citation branes or relations;
    provider adapters preserve completed answers with `>= 1` completed Web action across
    action-budget overruns with numeric diagnostics).
  - **Explicit compatibility checks (`native_tool.compatibility.check`):** One-use operator-consented
    checks (`native_tool.compatibility_scope.v1`, `allow_billable_check = true`, `<= 256` models per
    route, returning HTTP `200` with `state = "outcome_unknown"` on transport/settlement loss) record
    metadata receipts without inferring support from listings (`ADR-009`), replaying
    `outcome_unknown`, or creating grants.
- **Two-stage local file read vs. model disclosure (`computer.artifact.acquire.v1`, `CRITICAL`;
  `ADR-015`):** Stage 1 (`read`) requires a `300s` `agent.run.computer_artifact_approval.v1` (`stage
  = "read"`) or explicit `confined_posix_folder_reads = true` Run-scoped folder-read consent
  (`agent.run.computer_artifact_folder_read_approval.v1`, which **never** authorizes model
  disclosure), acquires single-link (`st_nlink == 1`) regular files (`1..4,096` UTF-8 path bytes,
  `<= 16 MiB`, `<= 120s`, `O_RDONLY | O_CLOEXEC | O_NOFOLLOW`, pre/post `fstat`; zero heuristic
  secret scan), and rejects `0`-byte files in `RunArtifactCustody` for **both** `preview` and
  `inspect`. In unified `.v4`, `purpose = "preview"` stops after Stage 1 (`attached_to_conversation`)
  for `ADR-019` `v7` previews with **zero model disclosure**. Stage 2 (`stage = "disclose"` /
  `purpose = "inspect"`, `300s`, `repeat = true` across live Run rounds) shares a combined **`<= 64`
  Stage-1 + Stage-2 approvals** cap (`max 1` pending) and the `MAX_CONTEXTUAL_ARTIFACTS = 8` /
  `<= 16 MiB` Run budget (consumed on Stage-1 admission even if Stage-2 disclosure is denied;
  `ADR-007`).

### 4. Presenter Approvals, Three-Way Monotonic Settlement, and 5-Engine Custody

- **Operation approvals (`agent_tool_operation_approvals`):** Transition `prepared (rev 1) ->
  approved (rev 2) -> consumed (rev 3)` or terminal `denied | expired | invalidated` with
  **`1` pending per Run** at most across all 5 engines. Only an undecided interactive Web Shell
  tool review may wait up to `12h`, bounded by the original Run and presenter deadlines. Waiting
  grants no access and never renews a Run or presenter. The click signs a fresh proof (`<= 120s`).
  After revalidation, approval of a longer review starts a separate `<= 120s` consumption interval
  capped at the original deadline. Shorter records retain their original bounds for replay.
  CLI, remote-channel, remembered and delegated operation records retain the `120s` ceiling.
  Web Shell derives Job-pinned
  `agent.run.web_shell_tool_operation_session.v1` child sessions via HKDF-Expand (`<= 32` active,
  compatible with `ADR-020` `claim_presentation`; `ADR-017`), alongside CLI TTY and `per_operation`
  `remote.channel` presenters (`ADR-016`). Implicit outer Web Shell Send initiation applies **only**
  to `per_operation`-only turns without `function_tool_delegations` or `ADR-020`
  `response_construction`. Repeat consents cover initial read-only
  `agent.run.tool_delegation_allowance.v1`, Run-scoped `request` (`request_connection` on
  `remote_mcp` only), and revalidated single-tool approvals (`conversation` or `profile` on
  `remote_mcp`, `conversation` only on `v2` `authentication_class = "none"` typed tools).
  In a private conversation the Web Shell may also sign `conversation_connection` for the
  exact selected MCP tools shown with their effects on one connection. One revocable consent
  binds that set to the conversation and Profile across Runs. Each use revalidates the
  selection, member identity and authority, connection and model destination. A change to
  those commitments requires new consent. No tool added later inherits approval.
- **Three-way monotonic settlement polarity:**
  1. **Pre-Move `approval_denied` / refusal:** Appends `kernel.agent_tool.proposal.rejected`
     (`no_effect`), creates **no** `Move`, and disables **only** that `binding.digest` for the Run
     (`invalid_arguments_json` / schema errors return `recovery = "repair"` without disabling).
  2. **Post-reservation known tool failure:** Appends `kernel.agent_tool.invocation.settled`
     (`settlement = "failed"`—a consumed dispatch marker defeats `proven_no_bytes_sent`, and remote
     MCP `isError = true` or correlated remote errors never claim `no_effect`) and transitions the
     `agent.run.tool_invocation.v1` `Move` (6-participant `agent.run.tool_invocation.causal.v1`) to
     **`MoveState.COMPLETED`** with an error `ModelToolObservationFrame` (`no_effect` permits
     replanning; `confirmed` external effect stops further tools while allowing final synthesis).
     **Any** `settlement = "failed"` receipt (including proposal rejections and `no_effect` failures)
     sets `completed_with_tool_limitations = true`.
  3. **`outcome_unknown`:** Halts the worker immediately without retry, leaves `Job`, `Run`, and
     tail `Move` **nonterminal** (`running`), reports an `ADR-003` operational failure, and
     terminalizes **only** the enclosing conversation turn as `outcome_unknown`
     (`function_tool_run_outcome_unknown`; `ADR-010`).
- **5-engine schema, `owns_resource.v1`, and crash/restore fences:** All five engines implement the
  8 `ADR-014` tables (`agent_run_function_tool_preset_bindings`, `agent_tool_operation_approvals`,
  `agent_tool_remote_sources`, `captured_tool_binding_references`, `personal_tool_commands`,
  `personal_execution_read_{requests,bindings,arguments}`; enforcing 3 `events` invocation
  uniqueness invariants via partial/functional/`INSTEAD OF` guards plus Oracle's `AL32UTF8`
  `131,072`-byte CLOB trigger). **Zero `kernel.agent_tools` tables or branes write
  `owns_resource.v1`**—only generated/acquired `core.artifact` and compacted
  `core.context.tool_source` branes write `owns_resource.v1`. Startup sweeps orphaned turns to
  `outcome_unknown` (`process_generation_lost`), and `kernel.storage.history_transitioned.v1`
  (`ADR-001`) fences pre-restore cohorts.

### 5. Surface Admission, Digests, and `0.1.0` Personal vs. Enterprise Cloud Scope

Preset, remote-source, catalog, compatibility, and consent-revoke commands admit `("local.cli",
"local.http")` (plus internal route-affine `remote.channel` catalog preflight [`ADR-016`]), Web
operation approvals and `oauth.client.setup` admit `("local.http",)` (while OAuth
`client_registration.register` is `("local.cli",)`-only and the 4 remaining OAuth commands admit
`("local.cli", "local.http")`; `ADR-005`), function-tool Run launch admits `{"local.cli",
"local.http", "remote.channel"}`, and **`managed.http` exposes zero function-tool, native-tool, or
MCP routes in `0.1.0`** (`single_move` only; `ADR-010`, `ADR-016`), keeping presets, connections,
remote MCP sources, and 5-field `scoped_permission_grants` instance-global until future multi-tenant
cloud deployments bind `PrincipalScope` onto tool sources and grants. Tool/contract digests use
protocol-enveloped `branespace.canonical_json.v1` (`sha256:`), authority scopes use raw sorted
`scoped_authority_scope_digest` (`sha256:`; `ADR-004`), `image.generate.{v1,v2}` `sha256` and raw
UTF-8 `trusted_rendering_digest` use `sha256:<64hex>`, `content_object_id` (`ObjectId`) uses
unprefixed 64-hex, and presenter proofs use `hmac-sha256:<64hex>`.

## Consequences

Agents invoke typed plugin tools, public-HTTPS remote MCP servers, native media/search providers,
and two-stage local file acquisitions through one presenter-supervised broker with SSRF/reflection
fences, deterministic error observations, and `8,530` fewer lines of companion JSON/DTO dumps.
