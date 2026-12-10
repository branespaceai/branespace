# ADR-005: Settings, Connections, Secret Vault Custody, and OAuth Lifecycle

Date: 2026-12-09

## Status

Accepted

Consolidates scoped settings versus secret references, connection declarations and instances,
secret vault custody, operation-scoped runtime credential contexts, and OAuth 2.1 connection
authorization, token custody, SSRF pinning, and reflection quarantine. Cross-references refer to
the consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Plugins and operators must configure local and remote providers, API credentials, database
transports (`ADR-001`), and OAuth-protected MCP or HTTP services (`ADR-014`) without ever storing
raw credentials in settings tables, events, logs, prompts, or URLs—and without turning token
refresh, redirect handling, or reflected remote responses into credential-exfiltration or blind-
retry hazards across personal nodes and headless enterprise cloud deployments.

## Decision

### 1. Scoped Settings Versus Secrets and `SecretRef` Indirection

Event-backed settings store canonical JSON configuration keyed by `(scope_type, scope_id, key)`,
appending `kernel.setting.set` atomically with projection updates in the selected Core database
(`ADR-001`). Generic settings operations reject coordinates reserved by typed domain services
(such as plugin settings documents, profile reasoning, computer selection, or response-
construction policies) so callers cannot bypass domain validation.

**Secrets are references, never settings.** Raw secret material is forbidden across settings,
connection records, events, projections, traces, logs, errors, prompts, URLs, and idempotency
digests. Recursive secret classification normalizes camelCase, acronyms, and separators across
all keys and scalar values:

- Secret-classified keys accept only an inert `SecretRef` object (`{"secret_ref":
  "<namespace>:<name>"}`), except bounded non-secret capability booleans (`allow_*`, `has_*`,
  `requires_*`, `supports_*`, `uses_*`) and non-negative integer token or count metadata.
- Under *any* key, scalar values matching known credential prefixes (such as `sk-`, `ghp_`,
  `xoxb-`) or credential-bearing URLs (userinfo or auth/token/key/signature query or fragment
  parameters) are rejected before persistence.
- A `SecretRef` is an inert pointer only; possessing or reading a reference confers zero vault
  read permission. Core exposes no HTTP secret-read endpoint, and idempotency digests for secret-
  bearing commands exclude secret hashes, lengths, or derivatives.

### 2. Connection Contracts, Secret Vault Namespaces, and Narrow Runtime Contexts

Plugins declare closed non-secret settings schemas and named secret requirements as inert
`connection_types` (`ADR-002`). Host-managed connection instances (`conn_<32hex>`) require an
activated declaration, bind `connection_type_digest` (in `0.1.0`, connection records are
instance-scoped; per-`PrincipalScope` personal/team connection scoping remains a future
enterprise cloud-VM extension), reject unknown fields or raw secrets, and follow the event-backed
`active | disabled | deleted` lifecycle (`deleted` is an irreversible tombstone;
`kernel.connection.*`). A separate event-derived default pointer per `connection_type_id` fails
closed (`unavailable`, never falling back to another instance) if its target is missing,
disabled, deleted, or digest-drifted.

`NamespaceSecretVaultRegistry` decouples `SecretRef` (`<namespace>:<name>`) from concrete secret
stores without permitting vault enumeration or plaintext fallbacks:

- **`os`:** writable/readable native OS credential store (macOS Keychain, Linux Secret Service,
  Windows Credential Manager; fails closed via `UnavailableSecretVault` when absent, plus claim-
  verified pre-Core startup storage custody under `ADR-001`).
- **`env` and `dotenv`:** read-only process environment variables and a single host-configured
  dotenv file (plugins never choose file paths).
- **Enterprise and cloud-VM extensibility:** `<namespace>:<name>` remains open to host-admitted
  managed secret vaults (such as cloud KMS/secret managers) without changing kernel contracts,
  while raw vault handles or ambient credentials are never exported into untrusted or remote
  compute sandboxes (`ADR-015`).

`kernel.secret.{stored,updated,deleted}` events record metadata only (reads and failed writes
emit no events). Only host-generated `os:<connection_id>.<requirement_name>` items auto-delete
with their owning connection (and roll back best-effort if combined onboarding fails). A closed,
ref-free local default-credential ceremony may report `(connection_type_id, requirement_name) ->
configured: bool` and configure or rotate a connection type's sole required secret (auto-
onboarding an `os` default only when no default pointer exists and `{}` satisfies the activated
schema; `env`/`dotenv` or broken defaults fail closed; uncertain writes never auto-retry, and
optional post-commit profile reconciliation never alters proven credential completion).

Plugins never receive generic vault handles. `ProviderInvocationContext` is created only after
`ADR-004` admission, binds the owner thread and fresh exit-authority checks (`ADR-001` §5.3),
resolves only the active digest-current default connection owned by the selected provider plugin,
lazily yields redacted `SecretValue` wrappers (recording revealed values so `ADR-004`'s output
and activity leak guard rejects exfiltration), and revokes in `finally`. Sibling contexts remain
strictly narrower: secretless `ModelProviderOptionsContext`, one-shot leak-scanned
`ProviderAccountCatalogContext` (`ADR-009`), manifest-bound external-record contexts (`ADR-008`),
and sealed remote/OAuth bearer contexts (`ADR-014`).

### 3. OAuth 2.1 Package Boundary, Authorization State Machine, and Two-Phase Setup

Core enforces a four-layer OAuth boundary: `branespace/kernel/domain/external_authorizations`
owns protocol-neutral external-authorization state machines, leases, and custody graphs;
`branespace/kernel/services/connections/oauth*` owns pure, side-effect-free OAuth v1 contract and
journal validators and context protocols re-exported via `branespace.plugin_api` (`ADR-002`);
`branespace/app/runtime/oauth` and `app/services/governance/authorizations` own network
transports, `os`-vault custody, and database transactions; and `ai.branespace.core.connections`
provides the five fixed OAuth capabilities (`metadata.read` and `browser.launch` at fixed `high`
risk; `code.exchange`, `token.refresh`, and `client.setup` at fixed `critical` risk, with
`token.refresh` callable solely by `ai.branespace.core.connections` under its `critical`
maintenance grant).

`ConnectionAuthorization` (`connection.authorization.oauth.record.v1`) is independent of
`ConnectionStatus`; OAuth readiness never grants Branespace capabilities, tool consent, profile
selection, or model egress (`ADR-004`, `ADR-014`). Its closed lifecycle states are:

```text
absent | authorizing | ready | refreshing | action_required | disconnected | revoked | outcome_unknown
```

Secretless readiness inspection projects `operation_stage`, `outcome`, closed `diagnostic_code`
values (`scope_changed | token_rejected | exchange_outcome_unknown | refresh_outcome_unknown`),
`disconnect_pending`, and `refresh_available`. The sole v1 grant flow is **OAuth 2.1 Authorization
Code + PKCE (`S256`)** bound to **one exact RFC 8707 resource indicator** and **metadata-
conditional RFC 9207 `iss` validation** (mandatory when advertised; any supplied `iss` must match
even on error responses). Bounded public discovery (`<= 6` requests across protected-resource and
authorization-server metadata roles) supports MCP `WWW-Authenticate` (`resource_metadata`), RFC
9728 well-knowns, and RFC 8414/OIDC discovery; multiple advertised issuers require explicit
operator selection without first-wins or cross-issuer client reuse.

Slot-CAS client registrations prefer existing issuer-bound clients, then HTTPS Client ID Metadata
Documents (`https://branespace.ai/oauth/client-metadata.json` with RFC 8252 loopback callbacks,
never a remote callback relay), then native public Dynamic Client Registration (RFC 7591 `none`
auth bound to one explicitly selected or sole metadata-adapter release validating both discovery
documents and registration endpoint before POST, persisting no client secret or management
token), or manual client registrations (`public` only on Web `client.setup`, CIMD, and DCR;
`local.cli` admits both `public` and `confidential` clients). Connect, Reconnect, and client setup
require **two distinct signed presenter or terminal approvals** (phase 1: bounded discovery;
phase 2: reviewed issuer, client, scopes, browser launch, exchange, and maintenance grant; an HTTP
bearer is never consent). RFC 8252 loopback callbacks bind Core's **fixed configured listener
port** (`http://127.0.0.1:{core_port}/api/v1/oauth/callback`—the sole unauthenticated OAuth flow
route, returning a fixed `no-store`/`no-referrer`/CSP history-scrubbing page so pending ceremonies
survive restart; HTTPS origin callbacks and writable cloud KMS OAuth vaults remain future
enterprise cloud-VM extensions) and validate exact operation lease, `state`, and PKCE `S256`
(rejecting implicit tokens and conferring zero Shell authority). Empty requested scopes remain
unnamed so provider-selected scopes pin to the new generation, and `401`/`WWW-Authenticate`
challenges never auto-escalate scopes or replay calls.

### 4. Private OS-Vault Token Custody, Proactive Refresh, SSRF Pinning, and Reflection Quarantine

Pending PKCE/state records and token bundles (`access_token`, optional `refresh_token`, scopes,
resource digest, expiry) reside exclusively in writable `os` vault at host-private coordinates
(`os:_oauth.<connection_id>...`) with zero `env`/`dotenv`/plaintext fallback and zero public
`SecretRef` exposure. Durable custody inventory tracks `reserved -> written -> current ->
superseded_unretired | quarantined -> deletion_pending -> proven_deleted` under one revision-
fenced `ExternalAuthorizationLease` plus local advisory lock (no timeout-stealing; `disconnected`
requires vault-proven deletion of every coordinate across all generations, and `revoked` requires
provider-proven revocation).

Token refresh is **proactive, pre-dispatch, and single-flight** under the connections maintenance
grant, preserving the authorization binding digest only when all bindings and granted scopes stay
unchanged (inheriting omitted refresh tokens solely within the same generation; scope drift
quarantines as `action_required`, and post-dispatch `401`/`403` responses never trigger reactive
refresh or tool replay). Any possibly dispatched code exchange, refresh rotation, or DCR POST
without proven local settlement enters `outcome_unknown` with candidate quarantine;
reconciliation is **strictly local-only** (recognizing committed pointers, CAS-publishing an
already validated candidate under unchanged preconditions, or abandoning a provably undispatched
attempt—never re-calling token endpoints). Reauthorization mints a new generation requiring
Profile rebind/regrant for subsequent Runs.

All OAuth control-plane, DCR, typed bearer, and MCP data-plane transports enforce strict public-
HTTPS SSRF pinning: validating all DNS `A`/`AAAA` answers against public-address rules, pinning
IP and exact TLS hostname (Core's OAuth control-plane, DCR, and typed bearer transports
additionally enforce `TLS >= 1.2` and `no SSLKEYLOGFILE`), enforcing canonical origin plus equal-
or-slash-descendant RFC 8707 path matching, rejecting redirects, proxies, cookies, and header
folding, enforcing single-valued framing headers, combining `WWW-Authenticate` in arrival order,
and discarding unused headers (including `Set-Cookie`) unread (OAuth control-plane/DCR and MCP
host-side transports recheck DNS before connect and before result release; typed bearer contexts
permit at most one Bearer request per invocation, recheck DNS post-connect/pre-send, and scan
outbound non-`Authorization` request bytes). After consuming a one-operation durable dispatch
fence, accepted OAuth and static-bearer MCP recipients (`ADR-014`) enter an explicit credential-
confidentiality TCB (never instruction trust) requiring two-step raw-then-normalized single-pass
`connection.bearer_response_guard.v1` scanning for exact, base64/base64url, hex, `\u00XX`, `%XX`,
and numeric HTML character-reference token encodings: any match records
`credential_reflection_blocked`, withholds material, preserves `outcome_unknown` if dispatched,
and invalidates recipient acceptance until full reauthorization or fresh recipient review. Proved
local host-custody closure (solely for OAuth MCP tool use and terminal catalog rejections after
synchronous unwind and context revocation or proved prior-generation quiescence—never for direct
typed-capability unknown use and never proved by timeouts, flags, or restarts) releases only the
local credential-use fence for subsequent refresh or independent work without clearing external
`outcome_unknown` or reflection blocks, and every vault read, token request, callback, and bearer
release reads direct authorization rows fresh (`ADR-001` §5.3).

## Consequences

Settings, secrets, connection defaults, and OAuth 2.1 tokens follow uniform, non-enumerable,
leak-scanned custody rules across all five SQL engines while eliminating the 5,025-line OAuth
companion in favor of canonical Python protocol modules and JSON test fixtures. Consequently,
uncertain token exchanges, scope drift, and reflected credentials require explicit local
reconciliation or reauthorization rather than silent retries or plaintext fallbacks.
