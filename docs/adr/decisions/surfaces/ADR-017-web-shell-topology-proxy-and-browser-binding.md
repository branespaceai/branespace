# ADR-017: Web Shell Topology, Loopback Proxy, and Browser-Profile Cryptographic Binding

Date: 2026-12-09

## Status

Accepted

Consolidates the `shell/web` non-authoritative projection boundary, separately versioned and
SHA-256-verified Web Shell bundle custody, the zero-CORS same-origin loopback `/api` proxy, stable
installed local origin custody, synchronous pre-render `#fragment` bootstrap scrubbing, durable
WebCrypto ECDSA P-256 browser-profile binding (`v2`), `managed-runtime-hold` single-flight rollover
reconciliation, and per-page presenter session pinning. Cross-references refer to the consolidated
`ADR-001` through `ADR-020` decision corpus.

## Context

Branespace's human-facing Web Shell renders conversations (`ADR-010`), 3D spatial neighborhoods
(`ADR-012`), interactive capability/tool/computer approval ceremonies (`ADR-004`, `ADR-013`,
`ADR-014`, `ADR-015`), and sandboxed plugin views (`ADR-019`) in standard desktop browsers. Coupling
frontend code directly to Core Python internals or allowing cross-origin `CORS` access to loopback
APIs would expose local authority to arbitrary web pages, while relying on ephemeral ports or
extractable bearer tokens in `localStorage` would break durable browser pairing across restarts and
expose session credentials to script exfiltration.

## Decision

### 1. `shell/web` Projection Boundary, Pinned Bundle Custody, and Zero-CORS Loopback Proxy

- **Non-authoritative `shell/web` boundary:** Top-level `shell/web` (`@branespace/shell-web`) lives
  outside the `branespace/` Python package (`SolidJS`, `Three.js`, `@brane-uikit`), imports zero
  `branespace.*` modules, owns zero database or filesystem truth (`ADR-001`), and encapsulates
  authenticated `/api/v1/*` and `/api/v2/shell/browser-bindings/*` calls inside
  `createTrustedShellSession` (never exposing raw bearer tokens, presenter keys, or generic
  authenticated `fetch` outside the authority bridge). First-run onboarding ships as audited
  `bundled-trusted` Shell TCB code, whereas installed plugin UIs mount exclusively inside
  opaque-origin `<iframe sandbox="allow-scripts">` hosts (`ADR-019`).
- **Descriptor-pinned Web Shell bundle (zero user Node.js dependency):** Production archives bundle
  a CPython 3.14 loopback HTTP server (`_web_shell_http.py`, `_web_shell_artifact.py`) inside a
  normalized single-member `shell.tar.gz` verified against
  `branespace.web_shell_artifact_manifest.v1`/`.v2`, `branespace.web_shell_compatibility.v1`/`.v2`
  (`support_profile` features `eventsource`, `indexeddb`, `same-origin-fetch`,
  `webcrypto-ecdsa-p256`), `branespace.web_shell.integration.v2`, and the installed `core.whl`
  `RECORD` (`<= 128 MiB` release input, `<= 384 MiB` uncompressed, `<= 8,192` members, `<= 4,096`
  assets, `<= 256 MiB` asset tree, rejecting symlinks, PAX headers, and editable installs).
  `verify_web_shell_release` captures regular files via `O_RDONLY | O_NOFOLLOW` before and after
  verification to defeat TOCTOU swaps, materializes read-only `0o400` files, and re-verifies
  descriptor-bound SHA-256 on every asset read at serve time.
- **Same-origin loopback proxy and zero-CORS headers:** `WebShellHTTPServer` binds `127.0.0.1` only
  (`<= 64 KiB` headers [`431`], `<= 16,777,216`-byte [`16 MiB`] proxied request body [`413`, slightly
  below Core's `16,781,316`-byte direct artifact-import envelope], `<= 256 MiB` response, `60s`
  timeout or `900s` on `/api/v1/storage-setup/inspect` plus the three onboarding setup POSTs; single
  exact `Host` check [`421`], `502` when Core is unreachable, zero stdio access logs), strips
  inbound `Host`, `Branespace-Shell-Host`, and hop-by-hop headers, proxies `/api` and `/api/*` to
  internal ephemeral Core (`127.0.0.1:0`), and injects
  `Branespace-Shell-Host: 127.0.0.1:<shell_port>` (matched by fixed-origin `branespace serve
  --shell-url` Vite dev proxying). Core emits **zero** `Access-Control-Allow-Origin` headers, and
  the Shell emits `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy:
  same-origin` (admitting cross-origin fetch **solely** on static SHA-256-pinned
  `/plugin-app-bootstrap.js` for opaque-origin `v5`/`v6` app iframes), strict CSP (`default-src
  'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self'
  data: blob:; font-src 'self'; worker-src 'self'; frame-src 'self'; base-uri 'none';
  frame-ancestors 'none'; form-action 'none'`), `Permissions-Policy: camera=(), microphone=(),
  geolocation=()`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`,
  `X-DNS-Prefetch-Control: off`, `X-Frame-Options: DENY` (`SAMEORIGIN` on the three fixed plugin
  host HTML documents only), and `Cache-Control: no-store` on all `/api/*`, HTML/JSON, and errors
  (`public, max-age=31536000, immutable` strictly on content-hashed static assets).

### 2. Stable Installed Origin, `#fragment` Handoff, Pre-Core Storage Setup, and v1 Fence

- **Stable origin custody (`installed-runtime.json`):** Because browser IndexedDB credentials are
  origin-scoped, first installed launch reserves `127.0.0.1:0` (`SO_EXCLUSIVEADDRUSE` on Windows)
  and atomically persists `<app_home>/config/installed-runtime.json` (`0o600`, `<= 1,024` bytes,
  `branespace.installed_runtime.v1`: `{schema, installation_id, shell_host, shell_port,
  initial_pairing_issued}`, storing zero secrets). Subsequent launches bind that **exact**
  `127.0.0.1:<shell_port>` and fail closed on collision or corruption (never silently switching
  ports; explicit `--rebind-origin --confirm-origin-rebind` reserves a new port, resets
  `initial_pairing_issued = false`, and revokes active bindings with `reason_code =
  "origin_rebound"`). Supervisor sockets stay open across bounded child restarts (`3` in `60s`).
- **Pre-render `#fragment` scrub, isolated storage setup, and v1 proof fence:** `branespace shell
  open` opens the bare origin, whereas `branespace shell pair` (via `0o600`
  `installed-runtime.sock` or Windows current-user DACL named pipe verifying mutual peer SIDs
  without impersonation; `300s` TTL, `<= 16` active handoffs, `<= 4` outstanding pair launches and
  `16`/hr) issues
  `#branespace_handoff=<43-char-base64url>&branespace_presenter_handoff=<43-char-base64url>` (`32`
  distinct random bytes each; distinct from `/plugin-update-recovery#branespace_update_recovery` and
  pre-Core `StorageSetupAuthority` `/storage-setup#branespace_storage_setup`
  [`branespace.storage_setup.v1`, `60s` grant, `900s` memory-only bearer, `4h` monotonic renewal
  ceiling, `os.getpid()` fork check], which never becomes ordinary Core/presenter authority and
  retires completely before Core starts [`ADR-001`]). Top-level `main.tsx` runs
  `captureAndScrubLaunchFragment` (`history.replaceState`) **synchronously before** mounting UI,
  fetching, or creating iframes, then redeems memory-only bearer authority (`POST
  /api/v1/shell/authority-handoff`, `<= 4,096` bytes; `410` on expired/consumed) and presenter
  bootstrap (`POST /api/v1/shell/presenter-sessions`, `<= 16,384` bytes). When v2 browser-binding
  custody is configured (all installed and `--shell-url` runs), legacy `POST
  /api/v1/shell/session-reattachments` (`<= 64` active) still resolves the active session (`201`),
  but v1 proof redemption `POST /api/v1/shell/session-reattachments/proofs` fails closed with **HTTP
  `503`** (`WebShellPresenterUnavailableError`), and v2 clients **never** fall back to v1.

### 3. Durable WebCrypto ECDSA P-256 Browser-Profile Binding (`v2`)

- **Non-extractable IndexedDB key custody:** Paired browser profiles generate a WebCrypto `ECDSA`
  `P-256` keypair (`extractable = false`, `usages = ["sign"]`, `91`-byte DER SPKI -> `122`-char
  unpadded base64url, `shell.browser_binding_credential.ecdsa_p256.v2`) stored in IndexedDB
  `branespace-shell-browser-bindings-v2` (`active-binding`, `pending-binding` preserving generated
  pre-commit keys across lost registration responses, and `managed-runtime-hold`; `2s` transaction
  deadline).
- **Nine `POST`-only `/api/v2/shell/browser-bindings/*` routes and binary signing frames:** Routes
  (`registration-challenges`, `registrations`, `{binding_id}/renewal-challenges`,
  `{binding_id}/renewals`, `{binding_id}/pairing-challenges`, `{binding_id}/pairings`,
  `{binding_id}/management-challenges`, `{binding_id}/inventory`, `{binding_id}/revocations`; body
  `<= 16,384` bytes, exact `Origin` [`403`], proxy-attested `Branespace-Shell-Host` [`421`], strict
  `application/json` [`415`], non-`POST` [`405`], closed 21-code `shell.browser_binding.error.v2`)
  use `30s` Core-monotonic single-use challenges (`<= 8` per operation, `<= 256` live, `4`
  registrations/grant/`60s`, `32` challenges/binding/`60s`, `300s` revocation tombstone; marked
  consumed **before** verification so replays return `409 challenge_consumed`, unknown/post-restart
  `404 challenge_unknown`, expired `410`, with zero browser clock-skew sensitivity). Core constructs
  canonical binary signing frames (`b"BRANESPACE-SHELL-BINDING-V2\0"` + `>H` version `2` + `>H`
  field count `1..64` + length-prefixed ASCII field records, `<= 16,384` bytes, schema
  `shell.browser_binding.signing_input.v2`) verified against `64`-byte IEEE P1363 `r || s`
  (`1 <= r, s < P256_ORDER`, `ECDSA(SHA256())`).
- **Dual-proof registration, 5-engine ledger, and bearer-free renewal:** `registrations` requires
  **both** valid ECDSA P-256 signature and constant-time `hmac-sha256` proof under the one-time
  launch presenter key over the identical `signing_input` (`<= 16` active bindings per
  `installation_id`, store cap `1,024`), atomically committing brane
  `kernel.local_shell_browser_binding.v1` (zero `relations`), event
  `kernel.local_shell_browser_binding.registered.v1` (`source =
  "kernel.local_shell_browser_bindings"`, `actor_id = "local.node.operator"`), and 5-engine table
  `local_shell_browser_bindings` (`active | revoked`, trigger-protected immutable identity and
  terminal revocation; exclusive-maintenance rebuild resets `last_used_at = NULL` without a blocking
  `DELETE` trigger) while wiping the launch presenter. `renewal-challenges` and `renewals`
  **forbid** `Authorization` headers (`400`) and mint memory-only
  `shell.browser_authority_generation.v2` (`authority_token`, `generation_id`,
  `supervisor_lifetime_id`; `300s` / `1,024`-entry same-process response-loss readback) plus per-tab
  `page_instance_id`-pinned `agent.run.web_shell_presenter_session.v2` (`8h` TTL, unbounded tab
  count with eager expiry purge). Additional browser pairing (`default | safari | chrome | firefox |
  edge`) writes one-time launch URLs directly to the clipboard without DOM retention.

### 4. Presenter Pinning, `2.0s` Preliminary Cache, `managed-runtime-hold`, and 5-Engine Restore

- **Presenter-pinned ceremonies vs. `2.0s` preliminary cache:** Interactive approvals (`ADR-005`
  OAuth, `ADR-013`/`ADR-015` Run plans and computer executions, `ADR-014` tool operations, static
  MCP reviews, and computer artifact disclosures) require `Branespace-Presenter-Session-Id`,
  one-time `32`-byte HMAC presenter proof (`agent.run.web_shell_presenter_proof.v1`), and a fresh
  storage read confirming an active `local_shell_browser_bindings` row.
  `BrowserBindingAuthorityGate.allows_preliminary` caches **only positive (`true`)** active-binding
  checks (`<= 256` entries) for at most `2.0s` from read start (never caching negative/error reads,
  bracketing same-process mutations, used by `ADR-020`
  `GET /api/v1/scheduled-tasks/presentation/{session_id}/{turn_id}` `claim_presentation` [which
  takes no HMAC proof], and **never** used for proof consumption, session issuance, turn/input
  acceptance, or effect-journal admission).
- **Revocation, `managed-runtime-hold` reconciliation, and 5-engine restore split:** Revocation
  (`revoked.v1`, `reason_code` in `user_requested | key_lost | origin_rebound |
  installation_replaced | credential_migrated`) purges challenges, pairing launches, readbacks, and
  presenter sessions for `binding_id` (disabling the gate fail-closed until restart on
  `TransactionOutcomeUnknownError`). In `browserBindingRecovery.ts`, `403 binding_revoked`, `404
  not_found`, and missing keys enter `"unpaired"`, while `401 proof_invalid`, `403 origin_mismatch`,
  `403 pairing_not_authorized`, and `503 coordinator_unavailable` enter `"security_failure"`
  (**both** `"unpaired"` and `"security_failure"` suspend/dispose `ADR-019` iframes), whereas `404
  challenge_unknown`, `challenge_consumed`, `expired`, `quota_exceeded`, and `transport_failure`
  remain `"reconnecting"` (`"locked"`, preserving unsent drafts). Before rollover-capable plugin
  lifecycle mutations or `POST /api/v1/shell/runtime/restart`, the tab atomically arms IndexedDB
  `managed-runtime-hold` (`75s` `MANAGED_RECOVERY_WINDOW_MS`, excluding sibling tabs with
  `ManagedRuntimeHoldUnavailableError`, retaining `PreparationMonitor` tokens across `exit 78`, and
  never discharging an unknown commit on reload): renewal with unchanged `supervisor_lifetime_id`
  and rotated `generation_id` verifies child rollover (`exit 75` / `78`), whereas rotated
  `supervisor_lifetime_id` retires the hold into a durable `FullRestartRecoveryNotice` (`exit 76` or
  full restart) with **zero automatic replay** (`ADR-018`). After
  `kernel.storage.history_transitioned.v1` (`ADR-001`), **`SQLite`** applies the
  `transition_sequence` cutoff (`0` quota weight, `404` on renewal, `409 registration_conflict` on
  ID replay), whereas **all four server SQL engines (`PostgreSQL`, `MySQL`, `Oracle`, `SQL Server`)**
  unconditionally reject restored browser-binding reads and writes with HTTP `503
  coordinator_unavailable`. Active `local_shell_browser_bindings` (`>= 1` row) is verified before
  `enable_background()` login-service install and `review_legacy_workspace()` migration of
  unregistered prior direct-macOS SQLite workspaces (`ADR-018`).

### 5. Digests and `0.1.0` Loopback Scope vs. Enterprise Cloud-VM HTTPS Web Shell Seam

Release manifests and `tree_sha256` use `branespace.canonical_json.v1` (`sha256:<64hex>`;
`ADR-002`), `core.whl` `RECORD` checks use `sha256=<43-char-base64url>`, and v2 browser proofs sign
binary `BRANESPACE-SHELL-BINDING-V2\0` frames (`ECDSA-P256-SHA256` + registration `hmac-sha256`).
In `0.1.0`, Web Shell serving and `local_shell_browser_bindings` enforce `http://127.0.0.1:<port>`
and `local.node.operator` (`managed.http` serves only the TLS OIDC API; `ADR-016`). Because all
Shell UI, spatial, and `ADR-019` iframe modules consume transport-neutral `TrustedCommandOperations`
over relative same-origin `/api/*` paths without inspecting `127.0.0.1`, `#fragment` tokens, or
IndexedDB keys, future zero-install enterprise cloud-VM deployments can serve the identical pinned
Web Shell bundle behind same-origin HTTPS and swap only session bootstrap to HTTPS + OIDC
`PrincipalScope` authentication.

## Consequences

Personal desktop browsers pair durably with a stable zero-CORS loopback Shell origin using
non-extractable WebCrypto ECDSA P-256 keys, descriptor-verified bundle custody, single-flight
`managed-runtime-hold` rollover reconciliation, and per-tab presenter proofs while retiring
root-placed bootstrap/proxy files and `1,010` lines of companion prose.
