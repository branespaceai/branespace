# Branespace Security Policy

## Supported versions

Report security issues affecting the current default branch or the latest stable
release. Check the [published releases](https://github.com/branespaceai/branespace/releases)
for versioned builds and the platforms covered by each release.

Support covers the Core and plugin revisions and environments identified in
the corresponding release. Older commits, mixed revisions and modified
bundles fall outside that scope. The project has no contractual security
response time.

## Reporting a vulnerability

Please report suspected vulnerabilities privately. On the repository’s
**Security → Advisories** page, select **Report a vulnerability**. If the
button is unavailable, contact the owner through your established private
project channel. Keep the report and its details private.

Maintainers enable and verify the reporting form when the repository becomes
public. [GitHub’s private reporting instructions](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository)

Include a minimal reproduction, the exact Core and plugin revisions involved,
the likely impact, and whether a model request, computer command, or other
external effect may already have occurred. Never include credentials, Bearer
tokens, launch handoffs, presenter-session keys, private Memory content, raw
computer output, or other sensitive user data.

## Current trust boundaries

Architecture authority lives in the Accepted domain decisions indexed by
`docs/adr/README.md`. Security claims are strictly bounded to the implemented
and verified runtime controls below.

### 1. Local-first data, storage engines, and backup custody (`ADR-001`, `ADR-007`)

- **Local-first default:** Personal data, content-addressed artifacts, Memory,
  and relational projections stay on the selected node unless the user
  explicitly authorizes external model egress, remote MCP, OAuth, or registry
  operations.
- **Startup storage admission (`ADR-001`):** `SQLite` is bundled by default;
  `PostgreSQL`, `MySQL`, `Oracle`, and `SQL Server` require explicit startup
  infrastructure admission. Database-backed plugin rows cannot authorize the
  adapter needed to open that database, and failed external storage selection
  never silently falls back to an empty `SQLite` home.
- **Runtime DML vs. operator DDL:** Normal runtime database credentials execute
  DML only; forward schema migrations and native plugin record DDL require
  separate maintenance/operator authority and an exclusive lease. Server database
  transports verify TLS server identity (`TLS >= 1.2` via system trust or an
  imported public CA); unencrypted personal `local-tcp` is restricted to literal
  loopback or pinned `localhost` without DNS resolution and provides no
  isolation against hostile same-host processes.
- **Native setup and backups:** Ephemeral native database setup and memory-only
  renewal credentials stay bound to one process, home, generation, Origin, and
  purpose and expire on transition to normal Core. Backups deliberately omit
  secret vaults and active session tokens; restore invalidates pre-existing
  browser-bound presenter authority and fences pre-restore work.

### 2. Capability policy, principals, and uncertain effects (`ADR-002`, `ADR-003`, `ADR-004`)

- **Mandatory capability broker (`ADR-002`, `ADR-004`):** Every effectful action
  traverses the kernel capability registry and policy pipeline. Risk class
  (`low`, `medium`, `high`, `critical`, `physical.observe`, `physical.simulate`,
  `physical.actuate`, `physical.emergency_stop`) is derived exclusively from the
  registered contract, never from caller labels.
- **Conjunctive authorization and fresh pre-effect re-reads (`ADR-001`, `ADR-004`):**
  Resource ownership (`owns_resource.v1`) and capability grants (`PermissionGrant`,
  `ScopedPermissionGrant`) are conjunctive; neither implies the other. Immediately
  before external egress, tool dispatch, or credential release, Core re-reads
  authoritative grant, consent, and connection state rather than trusting
  preliminary caches. Prior authorization cannot recall bytes or effects already
  transmitted before revocation.
- **Uncertain external effects:** Any interrupted or unconfirmed external call,
  tool invocation, file write, OAuth exchange, or migration settles as
  `outcome_unknown` / `effect_unresolved` and is never automatically retried or
  rewritten as success or clean failure.
- **Content-free observability (`ADR-003`):** Operational failures, native token
  statistics, and notifications exclude raw prompts, secret values, and Memory
  content. Verified email notification contacts confer no identity linking or
  approval authority.

### 3. Secrets, OAuth, model egress, and remote MCP (`ADR-005`, `ADR-009`, `ADR-014`)

- **Secret vault custody and `SecretRef` indirection (`ADR-005`):** The default
  writable backend is the native OS credential store (`os`: macOS Keychain,
  Linux Secret Service, Windows Credential Manager); Core also supports
  read-only environment (`env`) and explicitly host-configured UTF-8 dotenv
  (`dotenv`) references, failing closed when a backend is unavailable.
  Credentials are referenced only via opaque `SecretRef` handles—never stored in
  settings, prompts, events, URLs, logs, or operational status.
- **OAuth and remote MCP transport boundaries (`ADR-005`, `ADR-014`):** The
  OAuth 2.1 authorization-code flow enforces PKCE `S256`, exact RFC 8707
  resource indicators, and issuer-bound loopback callbacks, while remote MCP
  Streamable HTTP supports anonymous, static-bearer, and OAuth-bearer
  authentication. Core's `CatalogNetworkPolicy` requires normalized `https://`
  and dual DNS-pinned public global-unicast IPs (blocking loopback, private,
  link-local, and metadata ranges before dispatch and before result release);
  the registered MCP gateway plugin independently pins its HTTPS connection and
  validates exact TLS hostname; and Core's direct OAuth, DCR, and typed-bearer
  transports (`oauth_public_strict.v1`) additionally enforce `TLS >= 1.2` and
  reject `SSLKEYLOGFILE`.
- **Credential-reflection quarantine (`ADR-005`, `ADR-014`):** Untrusted
  OAuth/MCP responses and tool outputs are scanned against active normalized
  credential material before persistence or model injection; matches abort
  persistence, invalidate static-bearer recipient acceptance or quarantine OAuth
  credentials, and surface a redacted operational failure.
- **Explicit recipient egress (`ADR-009`, `ADR-010`, `ADR-011`, `ADR-012`):**
  Sending prompts, attachments, recalled Memory, or indexing material to a model
  or external domain-record/relevance provider (`ADR-008`, `ADR-012`) requires
  explicit recipient-scoped authority. Changing providers or profiles requires
  fresh historical-context disclosure review.

### 4. Trusted-host plugins and supervised computer execution (`ADR-006`, `ADR-013`, `ADR-015`, `ADR-020`)

- **Honest Python plugin trust boundary (`ADR-006`):** Activated Python plugins
  and supervised local agent/computer workers execute as local OS processes
  without OS containerization or kernel syscall sandboxing. Registry acquisition
  enforces pinned HTTPS origins, pinned Ed25519 TUF metadata (`1.root.json`
  through timestamp, snapshot, and targets signed by the isolated Registry
  release signer), and canonical `.bspkg` SHA-256 verification; downloaded
  packages remain staged/inert until explicit operator enablement and activation.
- **Computer execution, Windows UAC onboarding, and `T1`/`T2` resource custody (`ADR-015`, `ADR-018`):**
  Core rejects elevated execution (`root`/`UID 0`, `EUID != UID`, setuid/setgid,
  non-zero Linux capability bits, `TokenElevation != 0`, `TokenElevationTypeFull`,
  or an enabled `Administrators` SID `S-1-5-32-544`). An eligible interactive
  Windows administrator who runs Branespace normally under UAC
  (`TokenElevationTypeLimited` with `S-1-5-32-544` marked
  `SE_GROUP_USE_FOR_DENY_ONLY`) can complete Full setup; `Chat only` is an
  explicit optional choice. Every `computer.execute` command requires
  pre-execution policy authorization against Core-verified contract effects and
  active grants (never model claims). Before dispatch, `T1` records content-free
  intent and reserves the physical resource; a definite `T2` outcome releases
  that reservation, whereas any unresolved post-`T1` outcome (`outcome_unknown`)
  keeps that resource blocked across restarts (`HTTP 423`).
- **Pre-execution routing and schedules (`ADR-020`):** Profile routers classify
  routing metadata without effect authority, calendar schedule providers compute
  pure UTC occurrences without prompts or credentials, and every scheduled Run
  still enforces full profile, model, and tool permissions.

### 5. Inbound surfaces, Web Shell, sandboxed views, and packaging (`ADR-016`, `ADR-017`, `ADR-018`, `ADR-019`)

- **Surface separation (`ADR-016`):** `local.http` binds loopback without CORS
  headers, rejects browser cross-site requests via exact loopback `Origin`,
  exact `Host`, and proxy-attested `Branespace-Shell-Host`, enforces
  `Authorization: Bearer` on mutations and private reads (`GET
  /api/v1/oauth/callback` is the sole unauthenticated OAuth flow route), and
  excludes high-risk generic capability invocation and any HTTP secret-value
  read or retrieval endpoint (`ADR-005`). `managed.http` requires native TLS
  (`>= 1.2`), verified OIDC JWTs, and enrolled-node custody; infrastructure
  operators who control the service host, database, or server plugins remain
  inside the infrastructure trust boundary, while personal user plugin choices
  never load code into a shared managed service. `remote.channel` ingress
  requires four conjunctive dimensions (route admission flags plus capability
  and Profile `ScopedPermissionGrant`s) and single-use out-of-band approval
  challenges.
- **Web Shell and cryptographic browser binding (`ADR-017`):** The Shell is an
  unprivileged presentation layer served via an origin-validating loopback proxy.
  Presenter sessions (`8h` TTL) pair exclusively to non-extractable WebCrypto
  ECDSA P-256 keys (`local_shell_browser_bindings`) via single-use
  `#branespace_handoff=...&branespace_presenter_handoff=...` launch fragments
  stripped synchronously before UI mount, fetches, or iframes run, with
  single-use `30s` Core-monotonic CSPRNG challenges consumed before signature
  verification (`409 challenge_consumed`) and post-restore browser-authority
  invalidation.
- **Sandboxed plugin views (`ADR-019`):** Plugin views render inside opaque-origin
  `<iframe sandbox="allow-scripts">` frames (never `allow-same-origin`) with a
  locked network-denying CSP, strict `MessageChannel` envelopes, per-instance
  release consent, and host-mediated `v5`/`v6` file handles. The sandbox is an
  authority-reduction boundary against accidental Shell-origin access—never a
  confidentiality or availability boundary once data is released to untrusted
  view code (which could attempt script-initiated self-navigation to a
  data-encoding URL before second-`load` teardown or freeze its shared main
  thread).
- **Desktop supervision and package custody (`ADR-018`):** Native supervisors
  verify generation handshakes and pinned SHA-256 package/wheel manifests before
  cutover, maintaining single-writer exclusivity during offline updates.
