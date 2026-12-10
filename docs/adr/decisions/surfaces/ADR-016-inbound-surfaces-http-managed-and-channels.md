# ADR-016: Inbound Network and Messaging Surfaces: Local HTTP, Managed Service, and Channels

Date: 2026-12-09

## Status

Accepted

Consolidates the `branespace/surfaces/http` package boundary, command-origin admission, loopback
`local.http` bearer authority and `command_idempotency`, the native-TLS `managed.http` OIDC and
enrolled-node service with drained operator maintenance, and locally paired `remote.channel`
messaging and single-use per-operation approvals. Cross-references refer to the consolidated
`ADR-001` through `ADR-020` decision corpus.

## Context

Branespace accepts work across local CLI commands, the desktop Web Shell (`ADR-017`), shared
enterprise managed deployments, and external messaging channels. Allowing HTTP routers to import
composition or persistence internals, permitting plugins to mount custom HTTP routes, using CORS or
ambient bearer tokens as human identity or approval consent, auto-retrying uncertain external
mutations, exposing raw SQL credentials to teammates, or admitting abbreviated remote chat approvals
would collapse layer isolation, leak private workspace data, and trigger duplicate or unreviewed
high-risk effects.

## Decision

### 1. `surfaces/http` Package Isolation, Closed Route Inventory, and Command Origins

- **AST-enforced surface isolation:** `branespace/surfaces/http` is an inbound transport boundary
  forbidden from importing `plugins`, `branespace.app`, `branespace.bootstrap`,
  `branespace.data_layer`, or `branespace.plugins` (every `contracts.py` under `surfaces/http` also
  forbids `fastapi`, `starlette`, `uvicorn`, and `pydantic`, and route modules do not import
  command-policy internals). `fastapi` and `starlette` are confined to `branespace/surfaces/http`
  and `branespace/app/server`; `uvicorn` is confined exclusively to `branespace/app/server`.
- **Closed static routes, zero plugin HTTP routes, and pre-parse authentication:** Plugins **cannot**
  register HTTP endpoints. All `388` `(path, method)` route pairs are statically declared in Core as
  thin **Query**, **Command**, or **Stream** handlers delegating domain policy to injected
  transport-neutral protocol contracts (with the exact per-route inventory and guard matrix enforced
  in executable HTTP hygiene tests). Every workspace mutation, private conversation/artifact/event
  or storage read (`/api/v1/events`, `/api/v1/core-storage`, `/api/v1/agent-sessions/*`,
  `/api/v1/artifacts/*`), and capability/agent/computer/channel operation requires `local.http`
  bearer authority (plus presenter proofs for interactive consent; `ADR-017`), whereas bounded
  read-only local diagnostic/inspection `GET` projections (`/api/v1/about`, `/api/v1/status`,
  `/api/v1/plugins/runtime`, substrate/grant readers), bootstrap/binding challenge endpoints
  (`ADR-017`), and the **sole unauthenticated OAuth flow route** `GET /api/v1/oauth/callback`
  (returning static browser completion HTML without bearer authority or state disclosure; `ADR-005`)
  omit the process bearer. Protected routes validate bounded raw headers (`Authorization`,
  `Idempotency-Key`, `Origin`, `Branespace-Presenter-Session-Id`, or
  `Branespace-{Contract,Store,History,Node-Authorization,Evidence-Authorization,Job}`) **before**
  reading or parsing request bodies.
- **Command origins and generic HTTP exclusions:** User-facing traffic enters under `local.cli`,
  `local.http`, `managed.http`, or `remote.channel` (`RECORDED_COMMAND_ORIGINS`; `ADR-004`),
  supplemented only by `internal.relevance.query` and `internal.relevance.projection_maintenance`
  (`ADR-012`), while bound internal model calls inherit the outer Run's `command_origin`. Generic
  `POST /api/v1/capability-invocations` pre-blocks `model.infer` on `local.http` and excludes all
  dedicated high-risk/coordinator capabilities (`agent.run*`, `computer.*`, `model.embed`,
  `memory.*`, `relevance.query`, `image.generate`, `web.search`, `mcp.*`, `channel.*`,
  `construction.transform`, `domain_record` authorities, `profile.route`, `context.compact`,
  `schedule.next`, `ollama.runtime.*`, `connection.authorization.oauth.*`) **before** reserving
  idempotency or reading grants.

### 2. Loopback `local.http`, Process Bearer, No-CORS Hygiene, and `command_idempotency`

- **Loopback bind, process bearer, and lifecycle serialization:** Standalone personal servers bind
  `127.0.0.1:8765` by default (`1s` graceful drain; installed/supervised Shell & Core listeners and
  Windows update handoffs additionally set `SO_EXCLUSIVEADDRUSE` on Windows; `ADR-017`, `ADR-018`)
  and mint a memory-only per-process `32`-byte (`43`-char base64url) `Authorization: Bearer <token>`
  (`authority_scope = "app_home:<app_home>"`) verified via `hmac.compare_digest` (`401`). The
  process bearer proves local transport handoff (`local.http`) only—never human identity (`ADR-004`)
  or interactive approval consent, which requires `ADR-017` `Branespace-Presenter-Session-Id`,
  loopback `Origin`, and presenter decision proofs. `PluginLifecycleAdmission` rejects lifecycle and
  onboarding mutations with HTTP `422` (`plugin.agent_activity`) while agent operations, nonterminal
  turns, or routing attempts exist; `POST /api/v1/permission-recovery/system-gate` binds a fixed
  synthetic probe without caller payloads; and `POST /api/v1/shell/runtime/restart` requires
  `expected_generation_id` (`ADR-018`).
- **Bounded bodies, security headers, and zero CORS:** `parse_bounded_json_body` enforces per-route
  byte ceilings (`1,024` B spatial/catalog queries up to `24 MiB` managed contextual exchanges;
  overflow -> `413`), returning HTTP **`400`** on empty, non-UTF-8, malformed, or recursive JSON (or
  duplicate keys when `reject_duplicate_keys = true`, defaulting to `false`; `parse_constant` is
  omitted by default so only the `4` strict custom route readers reject `NaN`/`Infinity` at parse
  time, while `16 MiB` artifact imports use the `16,781,316`-byte binary
  `application/vnd.branespace.artifact-import.v1` envelope and `4` legacy capability/memory/plugin
  routes call `parse_json_body`) and zero-wiping its buffer in `65,536`-byte blocks in `finally`.
  Sensitive prefixes and `503` uncertain/unhandled writes stamp `Cache-Control: no-store` (plus
  `X-Content-Type-Options: nosniff` on binary/HTML responses and `Referrer-Policy: no-referrer` on
  OAuth and local-managed proxy routes). Core mounts **zero** `CORSMiddleware` and emits **no**
  `Access-Control-Allow-*` headers (`ADR-017`).
- **`24h` metadata-only `command_idempotency`:** Idempotent command routes require a `1..128`-char
  unpadded `Idempotency-Key` (secret-shaped scalars, bearer collisions, or keys supplied on
  CAS/preset/policy/OAuth/local-managed-proxy routes fail with `422`) scoped to
  `CommandIdempotencyScope(command_name, command_origin, authority_scope, caller_plugin_id,
  capability_name, requested_provider_id, profile_namespace)` (`POST /api/v1/agent-runs/memory-aware`
  hashes structural scope without private message content). Rows carry a `24h` (`86,400s`) TTL with
  **no fixed row cap**, pruned opportunistically inline inside `reserve()` (`expires_at <= now`),
  and store **metadata only** (zero response bodies) across `in_progress | completed | failed`
  (`409` on `request_digest` mismatch, `202` on `duplicate_in_progress`, `200` on
  `duplicate_completed`, and `200` on `duplicate_failed` for capability/run/memory routes versus
  **`409` on `duplicate_failed`** for artifact-import and domain-record routes; `ADR-007`,
  `ADR-008`). Initial `outcome_unknown` leaves rows `in_progress` across restarts without startup
  sweeps or provider retries (`200` then `202` on direct `/api/v1/agent-runs`; `503` on
  `/api/v1/agent-sessions/*` and cancelled writes).

### 3. Managed Core Service (`managed.http`), Two-Layer OIDC, and Enrolled-Node Custody

- **Single active native-TLS service and `/api/managed/v1` app:** Exactly **one** active
  `managed-service` (`branespace.managed_service.v1`, profile `managed-core.model-only.v1`, `0o600`
  config; zero master election, desktop failover, or writable local mirrors) owns a namespace,
  terminates TLS `>= 1.2` natively (`proxy_headers = false`, `0o400`/`0o600` key `<= 65,536` B),
  admits the four bundled server SQL engines (`PostgreSQL`, `MySQL`, `Oracle`, `SQL Server`) plus
  explicitly admitted external `coordinates` startup storage packages declaring
  `managed-core.model-only.v1` (**never** file-backed `SQLite`; `ADR-001`), and mounts a separate
  FastAPI app exposing only `/api/managed/v1/*` (`https` scheme + single exact `Host` [`400`],
  `no-store` + `nosniff`, closed 9-code `ManagedEndpointError` map `401/403/404/409/422/426/503`
  where `outcome_unknown` -> `409`). All routes except `GET /deployment` require `Authorization`,
  `Branespace-Contract` (`426`), `Branespace-Store` (`409`), and `Branespace-History` (`409`).
- **Three authority combinations and fresh per-release linearization:**
  1. *Two-layer human OIDC + live Core membership* (`managed-conversations.v1`,
     `managed-artifacts.v1` [`Range` rejected with `422`], and non-dispatching queue edits/pause):
     verifies RFC 9068 `at+jwt` (`RS256 | ES256 | PS256`, `branespace:connect`,
     `proof_max_age_seconds <= 300`, `leeway = 0` [`401`]) **and**, freshly inside a
     namespace-admitted transaction on **every** content, artifact, or history release, checks
     `(store_id, history_id)`, `issued_at > cutover_iat` [`401`], active captain-provisioned
     `ManagedMembership` (never self-provisioned on first login) reconfirmed after any restore
     `transition_sequence` [`403 membership_required`], and per-`PrincipalScope`
     `kernel.identity.owns_resource.v1` ownership (`ADR-004`).
  2. *Mutual human OIDC + enrolled-node `new_work`* (queue `enqueue`, `control(paused=False)`
     `Resume`, `hold`, and `promote`): requires both the two-layer human OIDC proof and an active
     `91`-char `Branespace-Node-Authorization` header (`Bearer ` + `84`-char
     `bn1.<uuid>.<43-char-secret>`).
  3. *Enrolled-node execution custody* (`/api/managed/v1/execution/*`, rejecting OIDC JWTs;
     attempts are non-stealable across nodes): `node/proof` and `turns` require `new_work` and
     retain `PriorAttemptAuthority` (`prior_attempt_evidence`,
     `managed.agent.execution.evidence.v1`, with **no timeout expiry**); `model/start` requires
     **both** `new_work` and `Branespace-Evidence-Authorization`, while `model/evidence` and
     `complete` require **only** `prior_attempt_evidence` (**both** `model/start` and
     `model/evidence` also require `Branespace-Job` matching `payload["job_id"]` pre-body when
     contextual), allowing already-dispatched origin attempts to settle after sign-out, membership
     revocation, `Resume` clearance, or node compromise rotation (`completed`/`failed` -> `settled`;
     `outcome_unknown` -> `unresolved`, mirrored by origin `OriginAttemptCustody`).
- **Closed `0.1.0` scope and drained captain maintenance:** `0.1.0` `managed.http` admits only those
  six contracts (`queue`-only pending inputs start `paused = True` at `revision = 0`, auto-pause on
  `failed`/`cancelled`/`outcome_unknown` or `hold`, and require explicit `Resume` after sign-out or
  restart; `single_move` `model_only.v1` and `contextual.v1` execute Engine/model calls on the
  enrolled origin Core using the origin vault while committing canonical truth centrally; sequential,
  tool, MCP, computer, Memory, domain-record, relevance, schedule, and channel routes are excluded).
  Captain CLI `branespace managed-service {drain,maintain,resume}` (`ready | draining | migrating |
  recovery`, where drain barriers intersect ordinary reads/writes, expired DB leases never prove DDL
  stopped, and Core upgrades never migrate an external ID service) and `backup create` / `restore
  {prepare,inspect,apply,reconcile}` enforce separate DDL/runtime DB credentials, mandatory
  pre-restore safety backups, `kernel.storage.history_transitioned.v1` (`cutover_iat`, paused
  queues), and permanent-deletion object exclusions (`ADR-001`, `ADR-010`).

### 4. Remote Messaging Channels (`remote.channel`) and Single-Use Full-Detail Approvals

- **Stewarded contracts and transport-agnostic supervision:** `ai.branespace.core.conversations`
  stewards `channel.inspect.v1` (`high`, `<= 50` direct `incoming | self` destinations, zero message
  bodies), `channel.receive_text.v1` (`high`, `channel.receive.context.v1`, current tail only,
  `"!brane "` self-chat prefix—noting self-chat exposes replies to all linked account devices and
  external channels remain third-party transports), `channel.send_text.v1` (`high`, `1..16,384`
  UTF-8 B prefixed `"[Branespace] "`, pre-committed `ChannelDispatchIntent`, `3,500`-char / `<= 64`
  chunks settling `accepted | outcome_unknown` independently of agent completion and halting on any
  non-`accepted` chunk), and credential-free local setup `channel.setup.inspect.v1` (`low`) /
  `channel.setup.action.v1` (`critical`, `<= 240s`). Transport calls bind only the default
  connection of the provider's single declared connection type. Transport-agnostic
  `ChannelHostSupervisor` (`<= 16` hosts, `128`-item queue revoking on overflow, `1` active
  Run/route) starts **strictly after** `AgentSessionWorker.start()` reconciles orphaned running
  turns to `outcome_unknown`, supervises provider plugins using the four permitted listener modes
  (subprocess/socket with live single-session send, announced refresh, `<= 3` unconfirmed-position
  poll repeats, and credential-free loopback webhook child verifying provider signatures pre-body),
  and transitions unexpected stops durably to `paused` (never auto-restarting).
- **Local presenter pairing and four conjunctive dimensions:** `local.http` Web-presenter ceremonies
  (`60s` tokens, `<= 16` pending, always creating a **fresh** isolated conversation without
  exporting prior local chats, `<= 1` `enabled` route per `(plugin_id, account_id, chat_id)`,
  `ChannelHostPolicy` `1..86,400` bounded by workspace `computer_delegation_policy` with Web
  `derive_policy()` clamping initial defaults to `<= 16` operations and `<= 900s`) require **four
  conjunctive dimensions**: (1) `allow_submit` + `channel.receive_text`, (2) Profile
  `ScopedPermissionGrant`s (`model_tools`, `conversation_context` `.v5`, `critical`
  `agent.run.tool_use`, `leaf_effect`, plus conditional `mcp.catalog.read.v1` `300s`/`60s`-margin
  preflight—triggered **only** by fresh ordinary task messages on **selected-definition equality**
  and failing closed without retry on uncertainty [`ADR-014`]—compaction, native media/search, and
  pre-authorized Memory grants), (3) `allow_review`, and (4) `allow_reply` + `channel.send_text`.
- **Inbound controls and single-use `8`-char approvals:** Inbound messages require `-30s .. +120s`
  freshness (`actor_id = "remote.channel:" + sha256(route_id)`) and parse ordinary messages or
  `/approve <CODE>`, `/deny <CODE>`, `/status`, `/cancel`, and revision-fenced `/new` (remote users
  cannot switch Profiles, grants, credentials, or plugins; malformed `/` commands, stale codes, bare
  `yes`/`no`, reactions, attachments, groups, quoted/forwarded text, and model output never enter
  context or satisfy approvals). Approvals require full-detail text (`<= 12,000` UTF-8 B, zero
  truncation/summary) completely delivered (`state == "accepted"`) before accepting a single-use
  `8`-char `[A-HJ-NP-Z2-9]{8}` token (`300s` TTL, max `5` failed attempts, verified via
  `channel.control_decision.v1` inside the operation owner's SQL CAS transaction), admitting **only**
  `per_operation` `current_user` trusted-host computer commands (`ADR-015`) and `per_operation`
  function/MCP tools (`ADR-014`) without `remember_scopes`, delegations, `ADR-020` response filters,
  or grant creation.

### 5. 5-Engine Schema Realization, Digests, and Enterprise Cloud-VM Trajectory

Remote channels (`source = "kernel.remote_channels"`, `kernel.remote_channel.recorded` /
`control_received`, branes `channel.{route,admission,control,review,delivery}`, relations
`channel.{conversation,profile,route,result,source}`) create **zero dedicated SQL tables** and **zero
`owns_resource.v1` relations**, querying `events` JSON paths natively across all 5 engines. All 5
engines materialize the `16` HTTP/managed/input tables (`command_idempotency`,
`local_shell_browser_bindings`, `managed_memberships`, `managed_identity_bindings`,
`enrolled_nodes`, `enrolled_node_credentials`, `prior_attempt_authorities`, `local_managed_contexts`,
`local_node_bindings`, `origin_attempt_custody`, `conversation_pending_inputs`,
`managed_pending_input_origins`, `conversation_input_controls`, `managed_input_commands`,
`managed_input_text_blocks`, `managed_input_attachments`), with `MySQL`/`Oracle`/`SQL Server` adding
`32`-byte SHA-256 `storage_key`/`binding_key` primary keys and single-column `configuration_json`
(vs `12` columns on `SQLite`/`PostgreSQL`; `Oracle` `DBMS_LOB.COMPARE` CLOB CAS), and the 4 server
engines keying `conversation_input_controls` by `(history_id, session_id)`. `request_digest`,
`authority_scope_digest`, and remote `text_commitment`/`route_commitment`/`presenter_decision_proof_digest`
use `sha256:<64hex>` (UUIDv5 namespace `d1b77a3c-240c-408d-bfa2-e1efcc007acf`), whereas node
`verifier_digest`, `target_digest`, `configuration_digest`, `ObjectId`, and `storage_payload_digest`
use raw 64-hex SHA-256. In `0.1.0`, `managed.http` (`managed-core.model-only.v1`) serves enrolled
desktop nodes rather than a browser-direct hosted Web Shell URL, while its two-layer OIDC +
`ManagedMembership` `PrincipalScope` isolation, `(store_id, history_id)` / `cutover_iat` fencing,
and drained maintenance spine carry forward directly to future zero-install HTTPS Web Shell + cloud
sandbox (**E2B** / **Modal**) worker deployments (`ADR-013`, `ADR-015`, `ADR-017`).

## Consequences

All non-CLI inbound surfaces—loopback `local.http`, native-TLS `managed.http`, and locally paired
`remote.channel`—share one AST-fenced surface boundary, non-retrying `outcome_unknown` discipline,
and explicit conjunctive authority across all five SQL engines while collapsing four overlapping
surface ADRs into one coherent record.
