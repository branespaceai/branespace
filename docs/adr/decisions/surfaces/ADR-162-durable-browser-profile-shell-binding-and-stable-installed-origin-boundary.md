# ADR-162: Durable Browser-Profile Shell Binding And Stable Installed Origin Boundary

Date: 2026-09-05

## Status

Accepted

Amended by ADR-175 on 2026-10-05 for separate temporary native pre-Core setup authority.
Ordinary `shell.open`, pairing and renewal cannot grant it. Installation/origin and
listener custody may span both modes, but setup authority retires before fresh normal
authority. No external durable binding registry or restored-history shortcut is added;
the normal v2 proof contract is unchanged.

Accepted on 2026-09-05 after the owner approved the stable installed-origin, durable browser-profile
credential, explicit pairing, bearer-free renewal, binding-specific revocation, and transient-composition-lock boundaries.

Normative companion: docs/adr/companions/2026-09-05-local-shell-browser-binding-v2-contract.md

Owner-directed in-place amendment, 2026-09-21: replace the initial concurrent-presenter admission cap
with expiry- and issuance-rate-bounded retention so ordinary browser use cannot exhaust page access.

Owner-approved in-place amendment, 2026-10-14: personal OS-user login startup wraps
the installed supervisor, superseding the packaging deferral without changing browser authority.

Packaging clarification, 2026-10-14: prepared public TLS roots are explicit at entry and clean-exec launch.
Update amendment, 2026-10-14: explicit local bundle replacement precedes re-registration; startup stays held until storage-checked resume under ADR-175.

Amends: ADR-040, ADR-042, ADR-126

Builds on ADR-074, ADR-122, ADR-123, ADR-134, ADR-147, and ADR-153.

Amended by ADR-164 on 2026-09-05 for Core-generation identity and on 2026-09-06
for non-secret supervisor-lifetime identity. Their currentness and lifetime rules
are recorded under Bearer-Free Renewal And Page Presenters below.

Amended by ADR-164 on 2026-09-25: private Core replacement in fixed-origin development
preserves Origin and browser custody; Vite stays externally owned.

Amended by ADR-164 on 2026-10-04: confirmed operator restart starts a new supervisor
lifetime after child settlement, retaining listeners and binding/hold custody.

Amended by ADR-172 on 2026-10-04 for plugin-owned calendar calculation,
canonical scheduled occurrence admission and its explicit, finite deferred
local presentation authority. Only ADR-172's named scheduling boundary changes;
ordinary execution, browser authority and per-effect permissions remain exact.

## Context

ADR-040's bearer and ADR-042's launch authority expire with their Core process. Disposable pages must recover after sleep or restart without destroying views.
Browser profiles need independent authority to the same local home. Ordinary loopback reachability must not mint trusted access.

A stable origin and durable asymmetric browser binding meet that need. Changing installation identity, credential custody, HTTP authority and process topology satisfies the admission gate.
Native wrappers, repeated trusted launches and persisted bearer material have different tradeoffs.

## Decision

### Installed Runtime And Stable Shell Origin

One Branespace home owns one non-secret `installation_id` and one Shell origin:

```text
http://127.0.0.1:<persisted OS-assigned port>
```
The supervisor acquires one per-home runtime lock. On first launch it binds an actual listener to `127.0.0.1:0` and retains it,
reads the assigned port, and atomically persists installation metadata before passing the bound listener to the Shell child.
Later launches bind exactly the persisted port. A conflict fails closed; it never silently selects another origin.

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
OS-user login startup follows the personal desktop profile below.

### Personal desktop startup (2026-10-14 amendment)

Personal OS-user login startup wraps the supervisor with an exact release and prepared installation identity. The OS manager owns bounded outer recovery, never resets child budgets, and stops known failures for explicit recovery.
Private registration/status is operational, not domain truth. Automatic startup never opens a browser, issues pairing, initializes storage, changes databases or resumes unaccepted effects; setup and initial pairing precede registration.
Open starts or attaches at the stable non-secret origin; pairing stays explicit, changed identity/release requires re-registration, and removal retains the home/bindings. Managed boot-before-login authority stays with ADR-174; no kernel service or companion is added.

Explicit native re-registration at unchanged paths/interpreter/installation identity binds the inspected old and replacement selections. Verify the candidate before old-runtime settlement and again before publication; uncertain shutdown cannot advance.
Exclusive private operational custody serializes atomic registration replacement. Persist an attention hold first: interruption or login cannot start the new selection. Ordinary Open/Start cannot clear this update hold.
Explicit resume requires current release verification, selected-storage admission and foreground settlement before starting the unchanged login job. ADR-175's separate browser confirmation owns any required maintenance; failed or closed review stays held.
Re-registration grants no download trust, migration, pairing, effect replay or rollback; it preserves home, installation and origin. File replacement requires the distinct explicit native operation below.

The owner-directed local replacement amendment admits one registered personal instance at the fixed user app path. Confirmation binds inspected old/candidate bundle bytes and registration; independent registrations sharing the app and unknown active consumers prevent replacement.
The native operator verifies a staged local candidate before settled shutdown, holds runtime exclusion and login startup, then atomically exchanges bundles while retaining the previous one. An interrupted intent is reconciled from exact file positions; an uncertain exchange is never blindly repeated or reversed.
This private operational receipt grants no release selection, database maintenance, download trust or package-manager ownership. The installed app still requires separate re-registration/storage review; retained binaries are not database rollback. Automatic or multi-instance replacement remains outside this profile.

The prepared runtime carries distribution-pinned public CA roots, explicitly selected at application entry and clean-exec launch rather than ambient/host-Python trust. Missing prepared trust fails closed; explicit connection-specific CA configuration retains precedence.
Roots follow distribution updates, not host-dependent Keychain changes. TLS server authentication grants no network effects, plugin admission or browser authority; managed trust remains governed by ADR-173/174/175.

### One Durable Credential Per Browser Profile

Each paired browser profile owns an independent canonical opaque `binding_id` and a non-extractable
ECDSA P-256 private `CryptoKey` in the Shell origin's IndexedDB. Core durably stores only the matching
canonical 91-byte SPKI public key and event-backed binding lifecycle. Several bindings may share the
same installation, origin, and `local.node.operator`; none of those tuples is unique.

The private key is neither exported nor routinely rotated. A binding remains active until explicit revocation, browser key loss, installation identity replacement, deliberate origin rebind, or explicit future credential migration.
A transactionally enforced active-binding quota is tunable; sixteen is the initial default, not an architecture constant.

This binding is installation-scoped browser authority, not a Connection, secret-vault entry, account, human identity, plugin principal, permission grant, or durable bearer.
Every paired browser accesses the same Core-owned home; tab state, layout, drafts, scroll, iframes, and ADR-134/ADR-153 composition remain disposable.

### Cryptographic Contract

The v2 proof uses ECDSA P-256, ECDSA/SHA-256, exact 64-byte IEEE-P1363 signatures and unpadded base64url.
Core validates both P-256 scalars, converts P1363 to DER, imports only canonical 91-byte P-256 SPKI,
and verifies with `cryptography`. There is no durable-credential HMAC fallback, algorithm negotiation,
silent downgrade or routine binding-key rotation. Feasibility observations are supporting evidence,
not authority to change this contract or qualify later releases.

### Core-Generated One-Use Signing Inputs

Core retains exact signing bytes for short-lived process-local challenges and
exposes them as `signing_input_base64url`. The browser decodes and signs those
bytes; it neither reconstructs JSON nor authors the bound facts: protocol,
operation, challenge and binding identities, installation, exact Shell origin,
Core-derived scope, expiry, a 32-byte nonce and operation-specific request facts.
Challenges live approximately thirty seconds. Atomic consumption precedes proof
verification, so malformed or invalid proofs burn their challenge. Replay returns
the stable versioned `challenge_consumed` result; process restart makes outstanding
challenges `challenge_unknown`.

### Initial Registration Uses Dual Proof

Only an explicit trusted launch may register a binding. The browser generates a
pending non-extractable P-256 key and submits its public SPKI for a registration
challenge while holding the current ADR-040 bearer and one launch-presenter
session. Registration proves the exact same Core-generated signing bytes twice:

1. ECDSA under the proposed browser key; and
2. HMAC-SHA-256 under the one-time launch-presenter key.

One launch may commit at most one binding. Registration request and launch grant
are durable idempotency identities: exact duplicates return that binding; conflicting
reuse fails. Pre-commit uncertainty retains the pending key, binding and registration
identities. After any prior challenge is consumed or expired, explicit pairing may
bind a fresh launch grant to that unchanged intent, never a replacement key.
After commit, renewal recognizes the binding even when the registration response
was lost.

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
Its `supervisor_lifetime_id` is a second non-secret currentness value minted by the outer installed supervisor: stable across automatic Core/Shell child-pair replacements, changed on a new outer launch or confirmed operator restart, and never a credential, durable installation or binding identity, or proof that an earlier lifecycle command succeeded. Under ADR-164's 2026-09-25 amendment, fixed-origin `serve --shell-url` retains its Core listener and this lifetime across controlled Core replacement; Vite remains externally owned. A new complete `serve` invocation or confirmed operator restart creates a new lifetime. Plain unsupervised `serve` has no managed replacement claim.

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

Additional trusted launches, binding inventory and revocation require the current
bearer, exact Origin and Host, and fresh ECDSA binding proof. Bearer possession alone
never authorizes pairing. Native `shell.pair` primarily uses a same-user protected
local control socket: permission-restricted Unix-domain IPC on macOS/Linux, with
the Windows equivalent deferred to its platform slice.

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

Each binding has one brane; its SQLite projection changes atomically with brane
and event facts. Event envelopes supply lifecycle timestamps. Observational,
non-authorizing `last_used_at` may rebuild as null. Challenges, signatures,
private keys, bearers, presenter keys, HMAC material and path-derived scope
are never persisted.

Projection rebuild runs under exclusive maintenance and coordinator fencing:
it validates the event stream, clears the derived rows inside one transaction,
replays registered and revoked facts, verifies the rebuilt projection, and
publishes only on commit. The schema therefore has no unconditional trigger
that makes its required controlled delete impossible.

The installation bootstrap file holds only installation id, loopback host/port,
schema version and an optional non-authorizing initial-pairing marker; binding
truth stays in Core SQLite. Stopped-node whole-home snapshots copy configuration
and data together for disaster recovery, not selective export. Same-machine restore
may preserve identity/bindings; portable import needs a new identity and pairing.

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

- Persisting bearer/presenter authority or rotating HMAC material undermines binding-specific provenance/revocation and still needs a stable origin.
- One binding per origin/installation loses independent browser-profile keys, provenance, quotas and revocation.
- Minting authority on ordinary open conflates duplicate invocation with an explicit trust decision.
- Rebuilding composition on authority changes mistakes ephemeral credential identity for durable view ownership.

## Consequences

Installed homes retain stable origins, recover authority without an old bearer, preserve views through transient loss and pair/revoke profiles independently while meaningful data remains Core-owned.
This requires per-home supervision, public-key projections/events, strict challenges/coordinators, IndexedDB/WebCrypto custody and origin-conflict recovery.
Windows IPC, portable selective export, hostile-native-process defense and immediate revocation of already bearer-admitted commands remain later work.
