# ADR-162: Durable Browser-Profile Shell Binding And Stable Installed Origin Boundary

Date: 2026-09-05

## Status

Accepted

Accepted on 2026-09-05 after the owner approved the stable installed-origin, durable browser-profile
credential, explicit pairing, bearer-free renewal, binding-specific revocation, and transient-composition-lock boundaries.

Normative companion: docs/adr/companions/2026-09-05-local-shell-browser-binding-v2-contract.md

Owner-directed in-place amendment, 2026-09-21: replace the initial concurrent-presenter admission cap
with expiry- and issuance-rate-bounded retention so ordinary browser use cannot exhaust page access.

Amends: ADR-040, ADR-042, ADR-126

Builds on ADR-074, ADR-122, ADR-123, ADR-134, ADR-147, and ADR-153.

Amended by ADR-164 on 2026-09-05 to bind the existing v2 `authority_generation.generation_id` to
the issuing Core host generation. It remains stable across same-Core renewals and changes on
whole-generation replacement, allowing managed reconciliation to reject an early same-Core renewal
without retaining credentials. The 2026-09-06 amendment adds the required non-secret
`authority_generation.supervisor_lifetime_id`: stable across child replacement by one installed supervisor and changed only by a new outer supervisor launch, distinguishing full restart from same-supervisor re-pairing or reload.

Amended by ADR-164 on 2026-09-25: fixed-origin development reuses the private Core
child replacement boundary, preserving pinned Origin and browser custody while
Vite stays externally owned.

## Context

ADR-040 makes the local command bearer process-local. ADR-042 gives one trusted browser launch a short- lived handoff and later added a generation-bound HMAC
reattachment credential. ADR-126 gives the browser one same-origin Shell proxy, but its launch currently chooses a fresh port and a Core restart still requires
another credential-bearing launch.

The Web presenter has an absolute eight-hour lifetime. When it expires, or when Core restarts, the Shell loses both command and presenter authority. The current
composition reacts by replacing its authority object and retiring open views. A user returning after sleep can therefore see a dead-end empty workspace even
though conversations, artifacts, Jobs, Runs, Memory, and settings remain Core-owned and durable.

Branespace is an installed local personal operating space. Core and the Shell runtime must remain available without one particular tab. Chrome, Safari, Firefox,
Edge, and distinct browser profiles must independently regain short-lived authority without becoming data owners or user principals. An ordinary launch must not
mint trusted authority merely because another process can reach loopback.

This choice crosses installation identity, loopback process topology, browser credential custody, durable authority facts, cryptographic verification,
revocation, HTTP contracts, and Shell composition state. A stable origin with a durable asymmetric browser binding, a packaged native wrapper, repeated trusted
launches, and persisted bearer material have materially different security and recovery properties. The architecture admission gate is therefore met.

## Decision

### Installed Runtime And Stable Shell Origin

One Branespace home owns one non-secret `installation_id` and one Shell origin:

```text
http://127.0.0.1:<persisted OS-assigned port>
```
The supervisor acquires one per-home runtime lock. On first launch it binds an actual listener to
`127.0.0.1:0`, retains it, reads the assigned port, and atomically persists installation metadata before
passing the bound listener to the Shell child. Later launches bind exactly the persisted port. A conflict
fails closed; it never silently selects another origin.

The supervisor separately binds and retains the private Core listener and keeps
both listeners across bounded child restart. A duplicate ordinary invocation
attaches to the existing per-home runtime and opens its stable origin.

The operations are deliberately distinct:

```text
shell.open  -> open the stable non-secret origin; mint no authority
shell.pair  -> create one explicit short-lived trusted browser launch
```

An explicit OS-user-authorized origin-rebind recovery may select another
OS-assigned port, preserve Core-owned data, revoke every old-origin binding, and
require fresh pairing. Stable-listener custody is an installed-runtime concern;
daemon launch at machine login remains later packaging work.

### One Durable Credential Per Browser Profile

Each paired browser profile owns an independent canonical opaque `binding_id` and a non-extractable
ECDSA P-256 private `CryptoKey` in the Shell origin's IndexedDB. Core durably stores only the matching
canonical 91-byte SPKI public key and event-backed binding lifecycle. Several bindings may share the
same installation, origin, and `local.node.operator`; none of those tuples is unique.

The private key is neither exported nor routinely rotated. A binding remains active until explicit revocation,
browser key loss, installation identity replacement, deliberate origin rebind, or explicit future credential migration.
A transactionally enforced active-binding quota is tunable; sixteen is the initial default, not an architecture constant.

This binding is installation-scoped browser authority, not a Connection, secret-vault entry, account,
human identity, plugin principal, permission grant, or durable bearer. Every paired browser accesses
the same Core-owned home; tab state, layout, drafts, scroll, iframes, and ADR-134/ADR-153 composition remain disposable.

### Qualified Cryptographic Contract

The feasibility gate passed on macOS 26.6.2 arm64 with CPython 3.14.5 and `cryptography` 46.0.7 in actual Safari 26.6.2, Chrome 152, Firefox 155, and Edge
152, plus supplemental Playwright WebKit 26.5. Every browser preserved a non-extractable P-256 key through a complete browser-process restart, rejected
PKCS8 and private-JWK export, reproduced the same 91-byte SPKI, emitted an exact 64-byte IEEE-P1363 `r || s` ECDSA/SHA-256 signature, and interoperated
with strict Python verification. Exact proof replay was rejected.

The v2 credential and proof are consequently fixed to ECDSA P-256, ECDSA/SHA-256, exact 64-byte IEEE-P1363 signatures, and unpadded base64url. Core
strictly decodes, validates both P-256 scalars, converts P1363 to DER, imports only canonical P-256 SPKI, and verifies with `cryptography`. There is no
HMAC fallback for the durable credential, algorithm negotiation, silent downgrade, or routine binding-key rotation. Playwright WebKit is not branded Safari
evidence.

### Core-Generated One-Use Signing Inputs

Core issues short-lived process-local challenges and stores their exact
authoritative signing bytes. The response exposes those bytes as
`signing_input_base64url`; the browser decodes and signs them without
reconstructing JSON or authoring installation, origin, scope, nonce, expiry, or
operation facts.

Each challenge binds protocol and operation identity, challenge and binding
identities, installation, exact Shell origin, Core-derived current authority
scope, expiry, a 32-byte nonce, and operation-specific request facts. Challenge
lifetime is approximately thirty seconds. Consumption is atomic and precedes
proof verification, so a malformed or invalid proof burns that challenge.
Replay is the stable versioned `challenge_consumed` result; process restart
makes outstanding challenges `challenge_unknown`.

### Initial Registration Uses Dual Proof

Only an explicit trusted launch may register a binding. The browser generates a
pending non-extractable P-256 key and submits its public SPKI for a registration
challenge while holding the current ADR-040 bearer and one launch-presenter
session. Registration proves the exact same Core-generated signing bytes twice:

1. ECDSA under the proposed browser key; and
2. HMAC-SHA-256 under the one-time launch-presenter key.

One launch may commit at most one durable binding. The registration request and
launch grant are durable idempotency identities: an exact duplicate returns the
same committed binding, while any conflicting reuse fails. Before Core commit,
an uncertain browser outcome retains the pending key and its stable binding and
registration identities. A later explicit pairing may bind a fresh one-time
launch grant to that exact unchanged pending intent only after any prior
challenge is consumed or expired; it never generates a replacement key. After
Core commit, the browser recognizes the binding through renewal, including when
the registration response was lost.

### Bearer-Free Renewal And Page Presenters

Renewal challenge issuance and proof completion require no old ADR-040 bearer.
They require exact proxy-validated Host and Origin plus proof by one active binding.
On success Core returns, atomically as one no-store authority generation:

- the current process-local shared ADR-040 bearer; and
- one fresh memory-only presenter session and presenter key carrying immutable
  `binding_id` and page-instance provenance.

The enclosing v2 authority generation's `generation_id` is the issuing Core's canonical host-generation
identity: non-secret, stable across same-Core renewals, and changed on installed whole-generation
replacement. It is currentness evidence, not a credential, durable binding identity, or caller-selected
nonce; ADR-164 uses it only until renewal and runtime inspection prove the same replacement generation.
Its `supervisor_lifetime_id` is a second non-secret currentness value minted by the outer installed supervisor: stable across its complete Core/Shell child-pair replacements, changed on a new outer supervisor launch, and never a credential, durable installation or binding identity, or proof that an earlier lifecycle command succeeded. Under ADR-164's 2026-09-25 amendment, fixed-origin `serve --shell-url` retains its Core listener and this lifetime across controlled Core replacement; Vite remains externally owned. A new complete `serve` invocation creates a new lifetime. Plain unsupervised `serve` has no managed replacement claim.

The current canonical app-home authority scope is signed during each renewal
but is not durable binding identity. Moving a same-installation whole-home
restore therefore does not mutate the binding merely to change a path-derived
scope. A portable import that receives a new installation identity cannot
reactivate an old binding.

In-place amendment, 2026-09-21: the initial sixteen-presenter admission cap is removed because
abandoned pages must not exhaust browser access. Presenters are disposable page authority, not
conversations or a lifetime usage allowance. Every document receives a fresh random page-instance id
and owns one single-flight renewal controller. Eight-hour absolute credential expiry and rate-limited
proof-based issuance bound retained authority; expired records are removed eagerly on issuance.
Renewing one document retires only its superseded presenter. There is no presenter-count admission cap
or eviction of another live page. Durable browser-profile binding quotas remain separate.

### Additional Pairing And Binding-Specific Revocation

An already paired browser may create one additional trusted launch only after
presenting the current bearer, exact Origin and Host, and a fresh ECDSA binding
proof. Bearer possession alone never authorizes pairing. The same proof gate
protects binding inventory and revocation management. A same-user protected
local control socket provides the primary native `shell.pair` path; macOS and
Linux use a permission-restricted Unix-domain socket first, with the Windows
equivalent deferred to its platform slice.

Revocation targets one `binding_id` and serializes against challenge,
presenter, and pairing issuance through one binding-authority coordinator.
Durable revocation purges that binding's challenges, pairing launches,
registration grants, renewal results, and presenters. Every presenter-gated
operation must require a healthy coordinator, an active binding, a live
presenter, and matching immutable binding provenance. Cleanup failure after the
durable revocation disables the coordinator fail closed until restart.

The ADR-040 bearer remains shared and non-identifying. Revocation cannot
retroactively terminate an ordinary request already admitted solely by that
bearer. Immediate per-binding termination of all ordinary bearer commands is a
later contract; binding-derived presenters and trust management nevertheless
fail immediately.

### Authority State Is Separate From Composition State

Trusted Shell authority has the closed states:

```text
UNPAIRED | PAIRING | ACTIVE | RENEWING | RECONNECTING |
SECURITY_FAILURE | DISPOSED
```

Composition independently has `LOADING | OPEN | LOCKED | SUSPENDED`. Transient
expiry, restart, or connectivity loss enters renewal/reconnection, retains open
views, locks command bridges, and never invokes destructive view retirement.
Successful renewal resumes the same stable browser-operation facades.
Opening a bookmark with a retained binding retries transient renewal failures until Core is available;
it does not repeat pairing, replay application effects, or imply machine-login autostart.

Definitive key loss, revocation, origin mismatch, protocol integrity failure,
or coordinator failure destroys ephemeral authority, suspends protected
content, and unmounts privileged ADR-153 iframe contexts while preserving only
safe disposable descriptors. It does not alter Core-owned conversations,
artifacts, Jobs, Runs, Memory, settings, or plugin data.

### Event-Backed Truth And Recovery

Registration and revocation append canonical events:

```text
kernel.local_shell_browser_binding.registered.v1
kernel.local_shell_browser_binding.revoked.v1
```

Each binding also has one brane. The SQLite current-state table is a projection
updated in the same transaction as its brane and event facts. Lifecycle
timestamps come from event envelopes. `last_used_at` is observational,
non-authorizing, and may rebuild as null. Challenges, signatures, private keys,
bearers, presenter keys, HMAC material, and path-derived scope are never
persisted.

Projection rebuild runs under exclusive maintenance and coordinator fencing:
it validates the event stream, clears the derived rows inside one transaction,
replays registered and revoked facts, verifies the rebuilt projection, and
publishes only on commit. The schema therefore has no unconditional trigger
that makes its required controlled delete impossible.

The bootstrap file contains only installation id, loopback host and port,
schema version, and an optional non-authorizing initial-pairing marker. Binding
truth stays in Core SQLite. The existing stopped-node whole-home snapshot copies
configuration and data together and is disaster recovery, not selective
portable export. A same-machine whole-home restore may preserve identity and
bindings; future portable import creates a destination identity and requires
pairing.

### HTTP And Compatibility Boundary

The companion fixes the exact additive v2 endpoints, binary signing frame,
schemas, bounds, errors, idempotency, quotas, event payloads, and projection.
Every mutating or allocating request requires exact expected Origin, exact
proxy-validated external Host, strict method and media type, bounded body, and
closed fields before challenge allocation or mutation. All authority responses
and errors are `no-store`. CORS is not authentication.

Existing ADR-042 v1 launch and generation-bound HMAC reattachment contracts remain byte-exact,
including their timestamp equality rules. The first stable-origin cutover requires one fresh v2
trusted launch because a new origin cannot read a prior random-port IndexedDB record; no cross-origin
storage migration or silent v1 reinterpretation is claimed. A v2 Shell never
falls back to v1 because registration, renewal, or coordinator validation failed.

In-place amendment, 2026-09-13: normal Vite entry uses durable v2 binding instead of expiring v1 reattachment.
Explicit `serve --shell-url` may establish existing home metadata at that exact fixed `127.0.0.1` origin;
an existing different origin is a conflict, never an implicit rebind. Vite validates its listener's exact
external Host, strips caller proxy claims, and supplies the protected Host header. Initial dual proof,
renewal, revocation, and non-extractable key custody are unchanged. An expired v1 credential or an
onboarding-completed state cannot authorize migration: first v2 pairing remains explicit. Byte-exact v1
endpoints remain compatibility contracts. Development has no retained listeners or supervised availability
claim and is not installed-runtime continuity qualification. This closes the observed eight-hour lockout
without extending ephemeral credential lifetime.

The Shell origin uses pinned first-party assets, strict CSP, no third-party
scripts, safe rendering, and ADR-153 opaque sandboxing. Non-extractability
prevents private-key export but cannot prevent same-origin compromised code
from invoking `sign()`. Plain HTTP loopback also does not authenticate Core to
the browser against a malicious same-user native process that can impersonate
the exact absent origin; such same-user native compromise and root or kernel
compromise remain outside the local-personal threat boundary.

## Alternatives Considered

- **Persist the bearer or presenter key.** Rejected because it turns ephemeral
  process authority into a durable reusable secret and prevents binding-specific
  provenance and revocation.
- **Keep the rotating HMAC reattachment key across Core restart.** Rejected
  because Core would need another durable shared secret and recovery still
  depends on a stable origin.
- **Use one binding per origin or installation.** Rejected because independent
  browser profiles need separate key custody, provenance, quotas, and revocation.
- **Mint a launch on every ordinary open.** Rejected because loopback process
  invocation and duplicate starts are not explicit trust decisions.
- **Destroy and rebuild composition whenever authority changes.** Rejected
  because ephemeral credential object identity is not durable view ownership.

## Consequences

An installed Branespace home can keep one stable Shell origin, recover page authority after browser
or Core restart without an old bearer, retain views during transient loss, and pair or revoke browser
profiles independently while all meaningful data remains Core-owned.

The cost is a per-home supervisor/control boundary, one durable public-key projection and event lifecycle,
strict challenge/coordinator machinery, browser IndexedDB/WebCrypto custody, a richer Shell authority state
machine, and explicit origin-conflict recovery. Daemon packaging, Windows control IPC, portable selective export, hostile-native-process defense, and immediate per-binding revocation of already bearer-admitted ordinary commands remain separate later work.
